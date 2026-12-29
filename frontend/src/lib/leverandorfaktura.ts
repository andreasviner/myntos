/**
 * Pure presentation helpers for supplier invoices and accounts payable (leverandørreskontro).
 *
 * Kept free of DOM and network calls so the status labels, category filters and
 * action eligibility rules can be unit-tested directly with Vitest.
 */

import { formatOreBigInt, parseDecimalToOreBigInt, parseOreBigInt } from './amount';
import type {
  CashFlowType,
  SupplierCreditNoteApplication,
  SupplierInvoice,
  SupplierPaymentState,
  SupplierPrepayment,
  SupplierPrepaymentStatus,
} from './api';
import type { FxRevaluationKind } from './api_valuta_oppgjor';
import { kroner } from './format';
import { isEnglish } from './i18n';
import { parseNorwegianAmount } from './number_parse';

function parseScaledBigInt(raw: string, scale: number, allowThousandsDot: boolean): bigint | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: scale,
    allowThousandsDot,
    emptyAsZero: false,
  });
  if (parsed === null) return null;
  const negative = parsed.startsWith('-');
  const unsigned = negative ? parsed.slice(1) : parsed;
  const [whole = '0', frac = ''] = unsigned.split('.');
  const padded = (frac + '0'.repeat(scale)).slice(0, scale);
  const magnitude = BigInt(`${whole || '0'}${padded}`);
  return negative && magnitude !== 0n ? -magnitude : magnitude;
}

/**
 * Parse a strictly positive decimal amount (`> 0`) for supplier invoice,
 * payment, prepayment, offset, or FX rate payloads. Rejects blank, malformed,
 * zero, negative-zero, and negative strings without float conversion.
 */
export function parsePositiveDecimalAmount(
  raw: string | null | undefined,
  options: { decimals?: number; allowThousandsDot?: boolean } = {},
): string | null {
  const decimals = options.decimals ?? 2;
  const allowThousandsDot = options.allowThousandsDot ?? true;
  const parsed = parseNorwegianAmount(raw, {
    decimals,
    allowThousandsDot,
    emptyAsZero: false,
  });
  if (parsed === null || parsed.startsWith('-')) return null;
  const scaled = parseScaledBigInt(parsed, decimals, false);
  if (scaled === null || scaled <= 0n) return null;
  return parsed;
}

export function formatCurrencyAmount(amount: string, currency: string): string {
  const code = currency.trim().toUpperCase() || 'NOK';
  if (code === 'NOK') return kroner(amount);
  const ore = parseDecimalToOreBigInt(amount, { emptyAsZero: false });
  if (ore === null) return `${code} ${amount}`;
  const en = isEnglish();
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = (abs / 100n).toString();
  const frac = (abs % 100n).toString().padStart(2, '0');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, en ? ',' : '\u00a0');
  const sign = negative ? (en ? '-' : '−') : '';
  return `${code} ${sign}${grouped}${en ? '.' : ','}${frac}`;
}

export function formatExchangeRate(rate: string): string {
  const trimmed = rate.trim();
  if (!trimmed) return '';
  const withoutTrailingZeros = trimmed.includes('.')
    ? trimmed.replace(/(\.\d{4,}?)0+$/, '$1').replace(/\.0+$/, '')
    : trimmed;
  return isEnglish()
    ? withoutTrailingZeros.replace(',', '.')
    : withoutTrailingZeros.replace('.', ',');
}

export function estimateNokFromForeign(foreignAmount: string, exchangeRate: string): string | null {
  const fScaled = parseScaledBigInt(foreignAmount, 4, true);
  const rScaled = parseScaledBigInt(exchangeRate, 8, false);
  if (fScaled === null || rScaled === null || fScaled <= 0n || rScaled <= 0n) return null;
  // Product has 4 + 8 = 12 decimal places; round half-up to 2 decimal places (10^10 divisor).
  const product = fScaled * rScaled;
  const divisor = 10_000_000_000n;
  const ore = (product + divisor / 2n) / divisor;
  return formatOreBigInt(ore);
}

export interface PaymentFxPreview {
  kind: 'gain' | 'loss' | 'none';
  amount: string;
  account: '8060' | '8160' | null;
}

/**
 * Preview realized FX gain (8060) or loss (8160) when settling a foreign-currency
 * supplier invoice or supplier credit note using exact integer øre arithmetic.
 */
export function estimateSupplierPaymentFxDiff(
  settledNok: string,
  actualPaidNok: string,
  isCreditNote: boolean,
): PaymentFxPreview {
  const sOre = parseDecimalToOreBigInt(settledNok);
  const pOre = parseDecimalToOreBigInt(actualPaidNok);
  if (sOre === null || pOre === null || sOre <= 0n || pOre <= 0n) {
    return { kind: 'none', amount: '0.00', account: null };
  }
  const diffOre = isCreditNote ? pOre - sOre : sOre - pOre;
  if (diffOre > 0n) {
    return { kind: 'gain', amount: formatOreBigInt(diffOre), account: '8060' };
  }
  if (diffOre < 0n) {
    return { kind: 'loss', amount: formatOreBigInt(-diffOre), account: '8160' };
  }
  return { kind: 'none', amount: '0.00', account: null };
}

export function revaluationKindLabel(kind: FxRevaluationKind): string {
  return kind === 'kundefordring' ? 'Kundefordring (1500)' : 'Leverandørgjeld (2400)';
}

export function supplierStateLabel(state: SupplierPaymentState): string {
  switch (state) {
    case 'ubetalt':
      return 'Ubetalt';
    case 'delvis_betalt':
      return 'Delvis betalt';
    case 'betalt':
      return 'Betalt';
    case 'forfalt':
      return 'Forfalt';
    case 'reversert':
      return 'Reversert';
  }
}

export function supplierStateTone(
  state: SupplierPaymentState,
): 'ok' | 'warn' | 'danger' | 'muted' {
  switch (state) {
    case 'betalt':
      return 'ok';
    case 'forfalt':
      return 'danger';
    case 'delvis_betalt':
    case 'ubetalt':
      return 'warn';
    case 'reversert':
      return 'muted';
  }
}

export function isOpenSupplierState(state: SupplierPaymentState): boolean {
  return state === 'ubetalt' || state === 'delvis_betalt' || state === 'forfalt';
}

/**
 * Filter the company's cash-flow catalogue to purchase-side categories eligible
 * for a supplier invoice (outgoing purchase categories) or supplier credit note
 * (purchase categories or their refunds).
 */
export function purchaseCategories(types: CashFlowType[], isCreditNote: boolean): CashFlowType[] {
  if (isCreditNote) {
    // Prefer standard cost categories first so the user picks the same category
    // they originally bought under, then refunds if needed.
    const primary = types.filter((t) => t.direction === 'ut' && t.books_as === 'ut');
    const refunds = types.filter((t) => t.direction === 'inn' && t.books_as === 'ut');
    return [...primary, ...refunds];
  }
  return types.filter((t) => t.direction === 'ut' && t.books_as === 'ut');
}

export function canPaySupplierInvoice(
  invoice: Pick<SupplierInvoice, 'payment_state'>,
): boolean {
  return isOpenSupplierState(invoice.payment_state);
}

export function canReverseSupplierInvoice(
  invoice: Pick<SupplierInvoice, 'payment_state' | 'payments'> & {
    credit_note_applications?: readonly Pick<
      SupplierCreditNoteApplication,
      'reversed_by_voucher_id'
    >[];
  },
): boolean {
  if (invoice.payment_state === 'reversert' || invoice.payments.length > 0) return false;
  if (invoice.credit_note_applications?.some((app) => app.reversed_by_voucher_id === null)) {
    return false;
  }
  return true;
}

export function prepaymentStatusLabel(status: SupplierPrepaymentStatus): string {
  switch (status) {
    case 'apen':
      return 'Åpen';
    case 'delvis_avregnet':
      return 'Delvis avregnet';
    case 'avregnet':
      return 'Avregnet';
    case 'reversert':
      return 'Reversert';
  }
}

export function prepaymentStatusTone(
  status: SupplierPrepaymentStatus,
): 'ok' | 'warn' | 'danger' | 'muted' {
  switch (status) {
    case 'avregnet':
      return 'ok';
    case 'apen':
    case 'delvis_avregnet':
      return 'warn';
    case 'reversert':
      return 'muted';
  }
}

export function canApplyPrepayment(
  prepayment: Pick<SupplierPrepayment, 'status' | 'remaining_amount'>,
): boolean {
  if (prepayment.status !== 'apen' && prepayment.status !== 'delvis_avregnet') return false;
  return parseOreBigInt(prepayment.remaining_amount) > 0n;
}

export function canReversePrepayment(
  prepayment: Pick<SupplierPrepayment, 'status' | 'applications'>,
): boolean {
  if (prepayment.status === 'reversert') return false;
  return prepayment.applications.every((app) => app.reversed_by_voucher_id !== null);
}

/**
 * Open NOK supplier invoices from the same supplier eligible for applying a NOK
 * supplier prepayment. Non-NOK invoices are excluded because the backend refuses
 * direct NOK prepayment offsets against foreign-currency bills.
 */
export function matchingOpenInvoicesForPrepayment<
  T extends Pick<SupplierInvoice, 'party_id' | 'is_credit_note' | 'payment_state' | 'outstanding'> & {
    currency?: string;
  },
>(prepayment: Pick<SupplierPrepayment, 'party_id'>, invoices: ReadonlyArray<T>): T[] {
  return invoices.filter(
    (inv) =>
      inv.party_id === prepayment.party_id &&
      !inv.is_credit_note &&
      (inv.currency ?? 'NOK').trim().toUpperCase() === 'NOK' &&
      isOpenSupplierState(inv.payment_state) &&
      parseOreBigInt(inv.outstanding) > 0n,
  );
}

/** Whether a supplier credit note still has an open unreversed balance eligible for offset. */
export function canOffsetCreditNote(
  invoice: Pick<
    SupplierInvoice,
    'is_credit_note' | 'reversed_by_voucher_id' | 'payment_state' | 'outstanding'
  >,
): boolean {
  if (!invoice.is_credit_note || invoice.reversed_by_voucher_id !== null) return false;
  return isOpenSupplierState(invoice.payment_state) && parseOreBigInt(invoice.outstanding) > 0n;
}

/** Open unpaid supplier invoices from the same supplier and currency eligible for offset. */
export function matchingOpenInvoicesForCreditNote<
  T extends Pick<
    SupplierInvoice,
    'id' | 'party_id' | 'currency' | 'is_credit_note' | 'reversed_by_voucher_id' | 'payment_state' | 'outstanding'
  >,
>(
  creditNote: Pick<SupplierInvoice, 'id' | 'party_id' | 'currency'>,
  invoices: ReadonlyArray<T>,
): T[] {
  const ccy = creditNote.currency.toUpperCase();
  return invoices.filter(
    (inv) =>
      inv.id !== creditNote.id &&
      inv.party_id === creditNote.party_id &&
      inv.currency.toUpperCase() === ccy &&
      !inv.is_credit_note &&
      inv.reversed_by_voucher_id === null &&
      isOpenSupplierState(inv.payment_state) &&
      parseOreBigInt(inv.outstanding) > 0n,
  );
}

/** Return the smaller of two non-negative decimal strings without float drift (2 decimals). */
export function minDecimalAmount(a: string, b: string): string {
  const toNonNegativeOre = (raw: string): bigint => {
    const ore = parseOreBigInt(raw);
    return ore > 0n ? ore : 0n;
  };
  const aOre = toNonNegativeOre(a);
  const bOre = toNonNegativeOre(b);
  return formatOreBigInt(aOre <= bOre ? aOre : bOre);
}

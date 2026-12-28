/**
 * Pure presentation helpers for supplier invoices and accounts payable (leverandørreskontro).
 *
 * Kept free of DOM and network calls so the status labels, category filters and
 * action eligibility rules can be unit-tested directly with Vitest.
 */

import type {
  CashFlowType,
  SupplierInvoice,
  SupplierPaymentState,
  SupplierPrepayment,
  SupplierPrepaymentStatus,
} from './api';
import type { FxRevaluationKind } from './api_valuta_oppgjor';
import { kroner } from './format';
import { parseNorwegianNumber } from './number_parse';

const NB_NUMBER = new Intl.NumberFormat('nb-NO', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export function formatCurrencyAmount(amount: string, currency: string): string {
  const code = currency.trim().toUpperCase() || 'NOK';
  if (code === 'NOK') return kroner(amount);
  const parsed = Number(amount);
  return Number.isFinite(parsed) ? `${code} ${NB_NUMBER.format(parsed)}` : `${code} ${amount}`;
}

export function formatExchangeRate(rate: string): string {
  const trimmed = rate.trim();
  if (!trimmed) return '';
  const withoutTrailingZeros = trimmed.includes('.')
    ? trimmed.replace(/(\.\d{4,}?)0+$/, '$1').replace(/\.0+$/, '')
    : trimmed;
  return withoutTrailingZeros.replace('.', ',');
}

export function estimateNokFromForeign(foreignAmount: string, exchangeRate: string): string | null {
  const f = parseNorwegianNumber(foreignAmount, { decimals: 4 });
  const r = parseNorwegianNumber(exchangeRate, { decimals: 8, allowThousandsDot: false });
  if (f === null || r === null || f <= 0 || r <= 0) return null;
  return (Math.round(f * r * 100) / 100).toFixed(2);
}

export interface PaymentFxPreview {
  kind: 'gain' | 'loss' | 'none';
  amount: string;
  account: '8060' | '8160' | null;
}

/**
 * Preview realized FX gain (8060) or loss (8160) when settling a foreign-currency
 * supplier invoice or supplier credit note.
 */
export function estimateSupplierPaymentFxDiff(
  settledNok: string,
  actualPaidNok: string,
  isCreditNote: boolean,
): PaymentFxPreview {
  const s = parseNorwegianNumber(settledNok, { decimals: 2 });
  const p = parseNorwegianNumber(actualPaidNok, { decimals: 2 });
  if (s === null || p === null || s <= 0 || p <= 0) {
    return { kind: 'none', amount: '0.00', account: null };
  }
  const sOre = Math.round(s * 100);
  const pOre = Math.round(p * 100);
  const diffOre = isCreditNote ? pOre - sOre : sOre - pOre;
  if (diffOre > 0) {
    return { kind: 'gain', amount: (diffOre / 100).toFixed(2), account: '8060' };
  }
  if (diffOre < 0) {
    return { kind: 'loss', amount: (Math.abs(diffOre) / 100).toFixed(2), account: '8160' };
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
  invoice: Pick<SupplierInvoice, 'payment_state' | 'payments'>,
): boolean {
  return invoice.payment_state !== 'reversert' && invoice.payments.length === 0;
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
  return Number(prepayment.remaining_amount) > 0;
}

export function canReversePrepayment(
  prepayment: Pick<SupplierPrepayment, 'status' | 'applications'>,
): boolean {
  if (prepayment.status === 'reversert') return false;
  return prepayment.applications.every((app) => app.reversed_by_voucher_id !== null);
}

export function matchingOpenInvoicesForPrepayment<
  T extends Pick<SupplierInvoice, 'party_id' | 'is_credit_note' | 'payment_state' | 'outstanding'>,
>(prepayment: Pick<SupplierPrepayment, 'party_id'>, invoices: ReadonlyArray<T>): T[] {
  return invoices.filter(
    (inv) =>
      inv.party_id === prepayment.party_id &&
      !inv.is_credit_note &&
      isOpenSupplierState(inv.payment_state) &&
      Number(inv.outstanding) > 0,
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
  return isOpenSupplierState(invoice.payment_state) && Number(invoice.outstanding) > 0;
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
      Number(inv.outstanding) > 0,
  );
}

/** Return the smaller of two non-negative decimal strings without float drift (2 decimals). */
export function minDecimalAmount(a: string, b: string): string {
  const toOre = (raw: string): bigint => {
    const cleaned = raw.trim().replace(',', '.');
    const [wholePart = '0', fracPart = ''] = cleaned.split('.');
    const whole = BigInt(wholePart.replace(/[^0-9]/g, '') || '0');
    const frac = BigInt((fracPart.replace(/[^0-9]/g, '') + '00').slice(0, 2));
    return whole * 100n + frac;
  };
  const smaller = toOre(a) <= toOre(b) ? toOre(a) : toOre(b);
  const whole = smaller / 100n;
  const frac = String(smaller % 100n).padStart(2, '0');
  return `${whole}.${frac}`;
}

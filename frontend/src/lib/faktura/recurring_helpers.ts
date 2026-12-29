/**
 * Pure formatting, placeholder insertion, and totals estimation helpers for recurring invoices.
 */
import { normaliseAmount } from '../amount';
import type {
  LinePayload,
  RecurringAutomationMode,
  RecurringDeliveryChannel,
  RecurringInvoice,
  RecurringRunStatus,
  RecurringRunTrigger,
} from '../api';
import { t } from '../i18n';
import { computeInvoiceTotalsExact, type ExactInvoiceTotalsResult } from './decimal_math';
import { decimalSign, formatMoney } from './labels';

export interface RecurringTotalsEstimate {
  lineTotal: number;
  discount: number;
  net: number;
  vat: number;
  gross: number;
}

/** Concise label for the «Utsending» column in the recurring templates table. */
export function recurringDeliveryPillLabel(
  mode: RecurringAutomationMode,
  channel: RecurringDeliveryChannel,
): string {
  if (mode === 'manuell' || mode === 'auto_utkast') return t('Godkjenn først', 'Approve first');
  switch (channel) {
    case 'auto':
      return t('Auto EHF/e-post', 'Auto EHF/email');
    case 'ehf':
      return t('Auto EHF', 'Auto EHF');
    case 'epost':
      return t('Auto e-post', 'Auto email');
    case 'ehf_og_epost':
      return t('Auto EHF + e-post', 'Auto EHF + email');
    case 'ingen':
      return t('Auto utsted', 'Auto issue');
  }
}

/** Localized human label for a recurring execution run status. */
export function recurringRunStatusLabel(status: RecurringRunStatus): string {
  switch (status) {
    case 'utkast':
      return t('Utkast laget', 'Draft created');
    case 'utstedt':
      return t('Utstedt', 'Issued');
    case 'sendt':
      return t('Utstedt og sendt', 'Issued and sent');
    case 'delvis_sendt':
      return t('Delvis sendt', 'Partially sent');
    case 'feilet':
      return t('Feilet', 'Failed');
  }
}

/** Localized label for how a recurring run was triggered. */
export function recurringRunTriggerLabel(trigger: RecurringRunTrigger): string {
  return trigger === 'automatisk' ? t('Automatisk', 'Automatic') : t('Manuell', 'Manual');
}

/** True when a delivery channel can send an email (so recipient_email & email customization apply). */
export function channelUsesEmail(channel: RecurringDeliveryChannel): boolean {
  return channel === 'auto' || channel === 'epost' || channel === 'ehf_og_epost';
}

/**
 * Insert a dynamic placeholder token (like `{periode}`) into a text field at
 * the current selection range, adding clean spacing when adjacent to text.
 */
export function insertPlaceholderToken(
  current: string,
  selectionStart: number | null,
  selectionEnd: number | null,
  token: string,
): { value: string; cursor: number } {
  const start = selectionStart === null ? current.length : Math.max(0, Math.min(selectionStart, current.length));
  const end = selectionEnd === null ? start : Math.max(start, Math.min(selectionEnd, current.length));
  const before = current.slice(0, start);
  const after = current.slice(end);
  const padLeft = before.length > 0 && !/[\s(\[{/]$/.test(before) ? ' ' : '';
  const padRight = after.length > 0 && !/^[\s.,;:!?)\]}]/.test(after) ? ' ' : '';
  const inserted = `${padLeft}${token}${padRight}`;
  return {
    value: `${before}${inserted}${after}`,
    cursor: before.length + inserted.length,
  };
}

/**
 * Exact BigInt totals calculation for the recurring invoice line editor.
 * Zero IEEE-754 float drift and zero `-0.00`.
 */
export function computeRecurringTotalsExact(
  lines: ReadonlyArray<{
    quantity: string;
    unit_price: string;
    discount_percent?: string;
    tax_code: string;
  }>,
  discountMode: 'none' | 'percent' | 'amount',
  discountValueRaw: string,
  reverseCharge: boolean,
  rateFor: (taxCode: string) => number | string,
): ExactInvoiceTotalsResult {
  return computeInvoiceTotalsExact({
    lines: lines.map((line) => {
      const rate = rateFor(line.tax_code);
      return {
        quantity: line.quantity,
        unitPrice: line.unit_price,
        discountPercent: line.discount_percent,
        ratePercent: typeof rate === 'string' ? rate : String(rate),
      };
    }),
    discountMode,
    discountValueRaw,
    reverseCharge,
    clampNegativeQuantity: true,
    clampDiscountPercent: true,
  });
}

function oreToSafeNumber(ore: bigint): number {
  return ore === 0n ? 0 : Number(ore) / 100;
}

/**
 * Live totals preview for the recurring invoice line editor.
 * Matches the backend document-discount allocation rules closely enough for
 * immediate feedback while typing; authoritative figures always come from the backend preview.
 */
export function computeRecurringTotals(
  lines: ReadonlyArray<{
    quantity: string;
    unit_price: string;
    discount_percent?: string;
    tax_code: string;
  }>,
  discountMode: 'none' | 'percent' | 'amount',
  discountValueRaw: string,
  reverseCharge: boolean,
  rateFor: (taxCode: string) => number,
): RecurringTotalsEstimate {
  const exact = computeRecurringTotalsExact(
    lines,
    discountMode,
    discountValueRaw,
    reverseCharge,
    rateFor,
  );
  return {
    lineTotal: oreToSafeNumber(exact.lineTotalOre),
    discount: oreToSafeNumber(exact.allowanceOre),
    net: oreToSafeNumber(exact.netOre),
    vat: oreToSafeNumber(exact.vatOre),
    gross: oreToSafeNumber(exact.grossOre),
  };
}

/** Compact gross estimate string for the templates overview table. */
export function formatTemplateEstimate(
  tpl: RecurringInvoice,
  rateFor: (taxCode: string) => number,
): string {
  const hasPct = decimalSign(tpl.document_discount_percent) > 0;
  const hasAmt = decimalSign(tpl.document_discount_amount) > 0;
  const mode: 'none' | 'percent' | 'amount' = hasPct ? 'percent' : hasAmt ? 'amount' : 'none';
  const value = mode === 'percent' ? tpl.document_discount_percent : tpl.document_discount_amount;
  const totals = computeRecurringTotalsExact(
    tpl.lines as LinePayload[],
    mode,
    value,
    Boolean(tpl.reverse_charge),
    rateFor,
  );
  return formatMoney(totals.gross, tpl.currency_code ?? 'NOK');
}

/** Validate and normalize recurring document-level discount input without silently swallowing bad text. */
export function parseRecurringDocumentDiscount(
  mode: string,
  rawValue: string,
):
  | { ok: true; discountPercent: string; discountAmount: string }
  | { ok: false; message: string } {
  const trimmed = rawValue.trim();
  if (mode === 'percent' && trimmed !== '') {
    const normalised = normaliseAmount(trimmed, 4);
    if (normalised === null || normalised.startsWith('-')) {
      return {
        ok: false,
        message: t('Fakturarabatt må være et gyldig tall.', 'Invoice discount must be a valid number.'),
      };
    }
    return { ok: true, discountPercent: normalised, discountAmount: '0.00' };
  }
  if (mode === 'amount' && trimmed !== '') {
    const normalised = normaliseAmount(trimmed, 2);
    if (normalised === null || normalised.startsWith('-')) {
      return {
        ok: false,
        message: t('Fakturarabatt må være et gyldig tall.', 'Invoice discount must be a valid number.'),
      };
    }
    return { ok: true, discountPercent: '0', discountAmount: normalised };
  }
  return { ok: true, discountPercent: '0', discountAmount: '0.00' };
}

/** Parse recurring payment term days (0..365), defaulting blank to 14. */
export function parseRecurringPaymentTerms(
  raw: string,
): { ok: true; days: number } | { ok: false; message: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, days: 14 };
  if (!/^\d+$/.test(trimmed)) {
    return {
      ok: false,
      message: t(
        'Betalingsfrist må være et helt antall dager (0–365).',
        'Payment terms must be a whole number of days (0–365).',
      ),
    };
  }
  const days = Number(trimmed);
  if (!Number.isSafeInteger(days) || days < 0 || days > 365) {
    return {
      ok: false,
      message: t(
        'Betalingsfrist må være et helt antall dager (0–365).',
        'Payment terms must be a whole number of days (0–365).',
      ),
    };
  }
  return { ok: true, days };
}

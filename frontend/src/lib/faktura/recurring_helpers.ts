/**
 * Pure formatting, placeholder insertion, and totals estimation helpers for recurring invoices.
 */
import type {
  LinePayload,
  RecurringAutomationMode,
  RecurringDeliveryChannel,
  RecurringInvoice,
  RecurringRunStatus,
  RecurringRunTrigger,
} from '../api';
import { t } from '../i18n';
import { parseNorwegianNumber } from '../number_parse';
import { formatMoney } from './labels';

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

function parseLocaleNumber(raw: string | undefined, allowThousandsDot = true): number {
  const parsed = parseNorwegianNumber(raw, { decimals: 6, allowThousandsDot });
  return parsed ?? 0;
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
  const computed = lines.map((line) => {
    const qty = Math.max(0, parseLocaleNumber(line.quantity));
    const unitPrice = parseLocaleNumber(line.unit_price);
    const discPct = Math.max(0, Math.min(100, parseLocaleNumber(line.discount_percent)));
    const net = qty * unitPrice * (1 - discPct / 100);
    const rate = reverseCharge ? 0 : rateFor(line.tax_code);
    return { net, rate };
  });

  const lineTotal = computed.reduce((sum, item) => sum + item.net, 0);
  const rawDisc = Math.max(0, parseLocaleNumber(discountValueRaw));
  let discount = 0;
  if (discountMode === 'percent' && lineTotal > 0) {
    discount = lineTotal * (Math.min(100, rawDisc) / 100);
  } else if (discountMode === 'amount' && lineTotal > 0) {
    discount = Math.min(lineTotal, rawDisc);
  }

  const ratio = lineTotal > 0 ? (lineTotal - discount) / lineTotal : 1;
  let vat = 0;
  for (const item of computed) {
    vat += item.net * ratio * (item.rate / 100);
  }
  const net = lineTotal - discount;
  return {
    lineTotal,
    discount,
    net,
    vat,
    gross: net + vat,
  };
}

/** Compact gross estimate string for the templates overview table. */
export function formatTemplateEstimate(
  tpl: RecurringInvoice,
  rateFor: (taxCode: string) => number,
): string {
  const discPct = parseLocaleNumber(tpl.document_discount_percent);
  const discAmt = parseLocaleNumber(tpl.document_discount_amount);
  const mode: 'none' | 'percent' | 'amount' =
    discPct > 0 ? 'percent' : discAmt > 0 ? 'amount' : 'none';
  const value = mode === 'percent' ? tpl.document_discount_percent : tpl.document_discount_amount;
  const totals = computeRecurringTotals(
    tpl.lines as LinePayload[],
    mode,
    value,
    Boolean(tpl.reverse_charge),
    rateFor,
  );
  return formatMoney(totals.gross.toFixed(2), tpl.currency_code ?? 'NOK');
}

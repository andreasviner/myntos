/**
 * Pure presentation and decision helpers for invoice reminders (purring,
 * inkassovarsel), statutory default interest, and bad-debt write-offs.
 *
 * Kept free of DOM and network calls so the UI state rules are verified
 * directly by Vitest. Money values stay exact strings and never pass through
 * floating-point arithmetic.
 */

import type {
  Faktura,
  ReminderEligibility,
  ReminderKind,
  ReminderPreviewResponse,
} from './api';

export const REMINDER_KIND_LABELS: Record<ReminderKind, string> = {
  betalingspaminnelse: 'Betalingspåminnelse',
  purring: 'Purring',
  inkassovarsel: 'Inkassovarsel',
};

export function reminderKindLabel(kind: ReminderKind): string {
  return Object.hasOwn(REMINDER_KIND_LABELS, kind) ? REMINDER_KIND_LABELS[kind] : kind;
}

export function reminderKindHint(kind: ReminderKind): string {
  switch (kind) {
    case 'betalingspaminnelse':
      return 'Kan sendes når som helst etter forfallsdato. Ingen purregebyr, valgfri forsinkelsesrente.';
    case 'purring':
      return 'Purregebyr krever minst 14 dager etter forfallsdato og minst 14 dagers ny betalingsfrist (inkassoforskriften § 1-2).';
    case 'inkassovarsel':
      return 'Kan sendes tidligst 14 dager etter forfallsdato, med minst 14 dagers betalingsfrist og lovpålagt varseltekst (inkassoloven § 9).';
  }
}

export function reminderSubmitLabel(kind: ReminderKind): string {
  switch (kind) {
    case 'betalingspaminnelse':
      return 'Opprett betalingspåminnelse og lag PDF';
    case 'purring':
      return 'Opprett purring og lag PDF';
    case 'inkassovarsel':
      return 'Opprett inkassovarsel og lag PDF';
  }
}

/**
 * Whether an invoice row should offer the reminder panel, and which label to show.
 *
 * Overdue unpaid invoices get the primary "Purring / inkassovarsel" action;
 * settled or written-off invoices still expose "Purringer" so archived reminder
 * PDFs remain downloadable after payment or write-off.
 */
export function reminderRowActionLabel(
  item: Pick<Faktura, 'status' | 'document_type' | 'payment_state' | 'overdue'>,
): string | null {
  if (item.status !== 'utstedt' || item.document_type !== 'faktura') return null;
  if (item.overdue && (item.payment_state === 'ubetalt' || item.payment_state === 'delvis_betalt')) {
    return 'Purring / inkassovarsel';
  }
  if (item.payment_state === 'betalt' || item.payment_state === 'tapsfort') {
    return 'Purringer';
  }
  return null;
}

/** Whether an invoice can be written off as bad debt (tap på fordring). */
export function canOfferWriteOff(
  item: Pick<Faktura, 'status' | 'document_type' | 'payment_state'>,
): boolean {
  return (
    item.status === 'utstedt' &&
    item.document_type === 'faktura' &&
    (item.payment_state === 'ubetalt' || item.payment_state === 'delvis_betalt')
  );
}

/**
 * Pick the most natural starting reminder type from the server's eligibility snapshot.
 *
 * Before 14 days overdue, only betalingspåminnelse is allowed. Once a first
 * fee-bearing purring has been sent and inkassovarsel is eligible, suggest
 * inkassovarsel next.
 */
export function defaultReminderKind(
  eligibility: Pick<
    ReminderEligibility,
    'fee_allowed' | 'inkassovarsel_allowed' | 'fee_bearing_notices_sent'
  >,
): ReminderKind {
  if (!eligibility.fee_allowed && !eligibility.inkassovarsel_allowed) {
    return 'betalingspaminnelse';
  }
  if (eligibility.fee_bearing_notices_sent >= 1 && eligibility.inkassovarsel_allowed) {
    return 'inkassovarsel';
  }
  if (eligibility.fee_allowed) {
    return 'purring';
  }
  return 'betalingspaminnelse';
}

/**
 * Format an annual decimal rate fraction (e.g. "0.122500") as Norwegian percent
 * text ("12,25 %") using exact string manipulation rather than float math.
 */
export function formatRatePercent(rateFraction: string): string {
  const trimmed = rateFraction.trim();
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (match === null) return `${trimmed} %`;
  const whole = match[2] ?? '0';
  const frac = (match[3] ?? '').padEnd(2, '0');
  const pctWhole = String(BigInt(`${whole}${frac.slice(0, 2)}`));
  const pctFrac = frac.slice(2).replace(/0+$/, '');
  const sign = match[1] === '-' && (pctWhole !== '0' || pctFrac !== '') ? '-' : '';
  return pctFrac === '' ? `${sign}${pctWhole} %` : `${sign}${pctWhole},${pctFrac} %`;
}

/** Concise Norwegian summary of what ledger effect a previewed reminder has. */
export function summarizeReminderPosting(
  preview: Pick<ReminderPreviewResponse, 'will_post_voucher' | 'fee_amount' | 'interest_amount'>,
): string {
  if (!preview.will_post_voucher) {
    return 'Lagrer arkivert PDF uten nytt bilag i regnskapet (gebyr og rente er 0,00 kr).';
  }
  const hasFee = /[1-9]/.test(preview.fee_amount);
  const hasInterest = /[1-9]/.test(preview.interest_amount);
  if (hasFee && hasInterest) {
    return 'Bokfører bilag (D 1500 Kundefordringer, K 3900 purregebyr og K 8050 forsinkelsesrente, mva-fritt) og legger PDF-en ved bilaget.';
  }
  if (hasFee) {
    return 'Bokfører bilag (D 1500 Kundefordringer, K 3900 purregebyr, mva-fritt) og legger PDF-en ved bilaget.';
  }
  return 'Bokfører bilag (D 1500 Kundefordringer, K 8050 forsinkelsesrente, mva-fritt) og legger PDF-en ved bilaget.';
}

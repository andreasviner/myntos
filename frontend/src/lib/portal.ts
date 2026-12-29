/**
 * Pure presentation and validation helpers for the customer document portal
 * (/vis-dokument/) and mass invoicing / auto-purring workspace (/massefakturering/).
 *
 * Kept DOM-free so every business rule is covered directly by Vitest.
 */

import type { InkassoCase, ReminderKind, ShareLink } from './api_portal';
import { currentLocale, t } from './i18n';

export type BadgeTone = 'ok' | 'warn' | 'danger' | 'neutral';

export interface StatusMeta {
  label: string;
  tone: BadgeTone;
}

/** Human-readable status for an issued invoice's payment state on /vis-dokument/. */
export function paymentStatusMeta(status: string | null): StatusMeta {
  switch (status) {
    case 'betalt':
      return { label: 'Betalt', tone: 'ok' };
    case 'delvis_betalt':
      return { label: 'Delvis betalt', tone: 'warn' };
    case 'ubetalt':
      return { label: 'Ubetalt', tone: 'warn' };
    case 'kreditert':
      return { label: 'Kreditert', tone: 'neutral' };
    case 'tapsfort':
      return { label: 'Tapsført', tone: 'neutral' };
    default:
      return { label: 'Utstedt', tone: 'neutral' };
  }
}

/** Human-readable status for a quote or order confirmation on /vis-dokument/. */
export function quoteStatusMeta(status: string, isExpired: boolean): StatusMeta {
  if (isExpired && (status === 'utkast' || status === 'sendt')) {
    return { label: 'Utløpt', tone: 'danger' };
  }
  switch (status) {
    case 'akseptert':
      return { label: 'Akseptert', tone: 'ok' };
    case 'avslatt':
      return { label: 'Avslått', tone: 'danger' };
    case 'fakturert':
      return { label: 'Fakturert', tone: 'ok' };
    case 'utlopt':
      return { label: 'Utløpt', tone: 'danger' };
    case 'sendt':
      return { label: 'Venter på svar', tone: 'warn' };
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

/** Status badge for a share link row on /massefakturering/. */
export function shareLinkStatusMeta(link: Pick<ShareLink, 'is_active' | 'revoked_at'>): StatusMeta {
  if (link.revoked_at !== null) return { label: 'Tilbakekalt', tone: 'neutral' };
  if (!link.is_active) return { label: 'Utløpt', tone: 'warn' };
  return { label: 'Aktiv', tone: 'ok' };
}

/** Concise bokmål read-receipt summary for a share link. */
export function readReceiptSummary(
  link: Pick<ShareLink, 'view_count' | 'first_viewed_at'>,
): string {
  if (link.view_count <= 0 || link.first_viewed_at === null) {
    return 'Ikke åpnet ennå';
  }
  if (link.view_count === 1) return 'Åpnet 1 gang';
  return `Åpnet ${link.view_count} ganger`;
}

/** Bokmål label for each Norwegian reminder escalation stage. */
export function reminderKindLabel(kind: ReminderKind): string {
  switch (kind) {
    case 'betalingspaminnelse':
      return 'Betalingspåminnelse';
    case 'purring':
      return 'Purring';
    case 'inkassovarsel':
      return 'Inkassovarsel';
  }
}

/**
 * Validate Norwegian statutory auto-purring thresholds client-side before sending.
 * Mirrors backend checks in `myntos.domain.faktura.mass.upsert_auto_purring_plan`.
 */
export function validateAutoPurringDays(input: {
  reminderDays: number;
  purringDays: number;
  inkassovarselDays: number;
}): string | null {
  const { reminderDays, purringDays, inkassovarselDays } = input;
  if (!Number.isInteger(reminderDays) || reminderDays < 1 || reminderDays > 180) {
    return t(
      'Betalingspåminnelse må ligge mellom 1 og 180 dager etter forfallsdato.',
      'Payment reminder must be between 1 and 180 days after the due date.',
    );
  }
  if (!Number.isInteger(purringDays) || purringDays < 14 || purringDays > 365) {
    return t(
      'Purring med purregebyr kan tidligst planlegges 14 dager etter forfallsdato (inkassoforskriften § 1-2).',
      'Formal reminder with fee can be scheduled no earlier than 14 days after the due date (Debt Collection Regulation § 1-2).',
    );
  }
  if (!Number.isInteger(inkassovarselDays) || inkassovarselDays < 14 || inkassovarselDays > 365) {
    return t(
      'Inkassovarsel kan tidligst planlegges 14 dager etter forfallsdato (inkassoloven § 9).',
      'Debt collection notice can be scheduled no earlier than 14 days after the due date (Debt Collection Act § 9).',
    );
  }
  if (reminderDays >= purringDays) {
    return t(
      'Betalingspåminnelse må komme før formell purring.',
      'Payment reminder must come before formal reminder.',
    );
  }
  if (inkassovarselDays < purringDays + 14) {
    return t(
      'Inkassovarsel må planlegges minst 14 dager etter formell purring (inkassoforskriften § 1-3).',
      'Debt collection notice must be scheduled at least 14 days after the formal reminder (Debt Collection Regulation § 1-3).',
    );
  }
  return null;
}

/** Format an ISO-8601 UTC timestamp cleanly in local display format. */
export function formatTimestampNb(iso: string | null): string {
  if (!iso) return '–';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return new Intl.DateTimeFormat(currentLocale(), {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(parsed);
}

/** Summarise statutory readiness across debt-collection cases. */
export function summarizeInkassoCases(cases: readonly InkassoCase[]): {
  totalCases: number;
  readyCount: number;
  notReadyCount: number;
} {
  let readyCount = 0;
  for (const item of cases) {
    if (item.ready_for_inkasso) readyCount += 1;
  }
  return {
    totalCases: cases.length,
    readyCount,
    notReadyCount: cases.length - readyCount,
  };
}

/** Format a document amount with currency code in active UI locale. */
export function formatCurrencyAmount(amount: string, currencyCode: string): string {
  const trimmed = amount.trim();
  const code = (currencyCode || 'NOK').trim().toUpperCase() || 'NOK';
  if (trimmed === '') return '';
  const num = Number(trimmed);
  if (!Number.isFinite(num)) return `${trimmed} ${code}`;
  const safeNum = num === 0 ? 0 : num;
  const locale = currentLocale();
  if (code === 'NOK') {
    return new Intl.NumberFormat(locale, {
      style: 'currency',
      currency: 'NOK',
      minimumFractionDigits: 2,
    }).format(safeNum);
  }
  const formatted = new Intl.NumberFormat(locale, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(safeNum);
  return `${code} ${formatted}`;
}

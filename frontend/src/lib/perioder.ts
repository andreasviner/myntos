/**
 * Pure presentation and validation helpers for `/perioder/` (period locks and event log).
 *
 * Kept out of the `.astro` page so every formatting rule, month label and client-side
 * check is covered by Vitest without needing a DOM.
 */

import type { AuditCategory, MonthLockStatus } from './api';

export const MONTH_NAMES: readonly string[] = [
  'Januar',
  'Februar',
  'Mars',
  'April',
  'Mai',
  'Juni',
  'Juli',
  'August',
  'September',
  'Oktober',
  'November',
  'Desember',
];

const AUDIT_CATEGORY_LABELS: Record<AuditCategory, string> = {
  bilag: 'Bilag',
  periodelas: 'Periodelås',
  arsavslutning: 'Årsavslutning',
  innsending: 'Innsending',
  tilgang: 'Tilgang',
};

const OSLO_DATE_TIME = new Intl.DateTimeFormat('nb-NO', {
  timeZone: 'Europe/Oslo',
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
});

export function monthName(month: number): string {
  return MONTH_NAMES[month - 1] ?? `Måned ${month}`;
}

export function auditCategoryLabel(category: AuditCategory): string {
  return AUDIT_CATEGORY_LABELS[category] ?? category;
}

export function lockActionLabel(action: string): string {
  if (action === 'laast') return 'Låst';
  if (action === 'laast_opp') return 'Låst opp';
  return action;
}

/** Formats an ISO-8601 UTC timestamp in Norwegian local time (`Europe/Oslo`). */
export function formatOsloDateTime(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return OSLO_DATE_TIME.format(parsed);
}

/** Returns every still-open month from January up to and including `throughMonth`. */
export function openMonthsUpTo(
  months: readonly MonthLockStatus[],
  throughMonth: number,
): MonthLockStatus[] {
  return months.filter((item) => item.month >= 1 && item.month <= throughMonth && !item.locked);
}

/** Validates a written unlock reason before posting to the API. */
export function validateUnlockReason(reason: string): string | null {
  if (reason.trim() === '') {
    return 'Skriv en begrunnelse før du låser opp perioden.';
  }
  return null;
}

const VALID_CATEGORIES: ReadonlySet<string> = new Set<AuditCategory>([
  'bilag',
  'periodelas',
  'arsavslutning',
  'innsending',
  'tilgang',
]);

/** Normalises filter form inputs into API query params, dropping blank fields. */
export function normaliseAuditFilters(raw: {
  fra?: string;
  til?: string;
  type?: string;
}): { fra?: string; til?: string; type?: AuditCategory } {
  const fra = raw.fra?.trim();
  const til = raw.til?.trim();
  const rawType = raw.type?.trim();
  const out: { fra?: string; til?: string; type?: AuditCategory } = {};
  if (fra) out.fra = fra;
  if (til) out.til = til;
  if (rawType && VALID_CATEGORIES.has(rawType)) {
    out.type = rawType as AuditCategory;
  }
  return out;
}

/** Human-readable count label for posted vouchers in a month card. */
export function voucherCountLabel(count: number): string {
  return `${count} bilag`;
}

/**
 * Pure formatting and reconciliation display helpers for A-melding (`/amelding/`).
 */

import type { AmeldingSubmission } from './api';
import {
  BANK_KID_WARNING,
  FORSKUDDSTREKK_2026_INFO,
  MONTH_NAMES,
  formatAccountNumber,
  formatPeriodLabel,
} from './lonn';

export { BANK_KID_WARNING, FORSKUDDSTREKK_2026_INFO, formatAccountNumber };

export function formatA07Period(
  year: number | null | undefined,
  monthFrom: number | null | undefined,
  monthTo: number | null | undefined,
): string {
  if (year === null || year === undefined) return 'Ikke oppgitt i filen';
  const validFrom = monthFrom !== null && monthFrom !== undefined && monthFrom >= 1 && monthFrom <= 12;
  const validTo = monthTo !== null && monthTo !== undefined && monthTo >= 1 && monthTo <= 12;
  if (validFrom && validTo) {
    if (monthFrom === monthTo) return formatPeriodLabel(year, monthFrom);
    const fromName = MONTH_NAMES[monthFrom - 1] ?? String(monthFrom);
    const toName = (MONTH_NAMES[monthTo - 1] ?? String(monthTo)).toLowerCase();
    return `${fromName}\u2013${toName} ${year}`;
  }
  if (validTo) return formatPeriodLabel(year, monthTo);
  return String(year);
}

export type AmeldingTone = 'neutral' | 'positive' | 'warning' | 'negative';

export function ameldingStatusMeta(
  status: string,
  filedElsewhereSource?: string | null,
): { label: string; tone: AmeldingTone } {
  switch (status) {
    case 'godkjent':
      return { label: 'Godkjent (A03)', tone: 'positive' };
    case 'annet_program':
      return filedElsewhereSource === 'a07'
        ? { label: 'Bekreftet i A07', tone: 'positive' }
        : { label: 'Sendt fra et annet program', tone: 'positive' };
    case 'opphevet':
      return { label: 'Merking angret', tone: 'neutral' };
    case 'sendt':
      return { label: 'Sendt (venter på A03)', tone: 'warning' };
    case 'avvist':
      return { label: 'Avvist av Skatteetaten', tone: 'negative' };
    case 'feilet':
      return { label: 'Innsending feilet', tone: 'negative' };
    case 'utkast':
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

/**
 * Default ISO submission date for a past A-melding marked as filed elsewhere:
 * the 5th of the following month, clamped to ``todayIso`` so the field never
 * pre-fills a future date.
 */
export function defaultElsewhereFiledDate(
  year: number,
  month: number,
  todayIso: string,
): string {
  const nextYear = month === 12 ? year + 1 : year;
  const nextMonth = month === 12 ? 1 : month + 1;
  const candidate = `${String(nextYear).padStart(4, '0')}-${String(nextMonth).padStart(2, '0')}-05`;
  return candidate > todayIso ? todayIso : candidate;
}

export function reconciliationSourceLabel(source: string): string {
  if (source === 'a07') return 'Offisiell A07-avstemmingsrapport fra Skatteetaten';
  return 'Godkjente a-meldinger lagret i Myntos (hent A07 for offisiell bekreftelse)';
}

export function hasDiscrepancy(diff: string): boolean {
  const n = Number(diff);
  return Number.isFinite(n) && Math.abs(n) >= 0.005;
}

export function incomeDescriptionLabel(code: string): string {
  switch (code) {
    case 'fastloenn':
      return 'Fastlønn';
    case 'timeloenn':
      return 'Timelønn';
    case 'overtidsgodtgjoerelse':
      return 'Overtidsgodtgjørelse';
    case 'bonus':
      return 'Bonus';
    case 'provisjon':
      return 'Provisjon';
    case 'annet':
      return 'Annen trekkpliktig lønn';
    case 'trekkILoennForFerie':
      return 'Trekk i lønn for ferie';
    case 'feriepenger':
      return 'Feriepenger';
    case 'kilometergodtgjoerelseBil':
      return 'Kilometergodtgjørelse bil';
    case 'reiseKostMedOvernatting':
      return 'Diett med overnatting';
    case 'reiseKostUtenOvernatting':
      return 'Diett uten overnatting';
    case 'reiseNattillegg':
      return 'Ulegitimert nattillegg';
    case 'elektroniskKommunikasjon':
      return 'Elektronisk kommunikasjon (EKOM)';
    case 'bil':
      return 'Firmabil';
    case 'skattepliktigDelForsikringer':
      return 'Skattepliktig del av forsikring';
    case 'bolig':
      return 'Fri bolig';
    case 'styrehonorarOgGodtgjoerelseIVerv':
      return 'Styrehonorar / godtgjørelse i verv';
    case 'honorarAkkordProsentEllerProvisjonsloenn':
      return 'Honorar / frilanser / provisjon';
    default:
      return code;
  }
}

export function incomeFordelLabel(fordel: string | undefined): string {
  if (fordel === 'utgiftsgodtgjoerelse') return 'Utgiftsgodtgjørelse';
  if (fordel === 'naturalytelse') return 'Naturalytelse';
  return 'Kontantytelse';
}

/** Parse `#2026-11` into a year and month for preselecting the A-melding period. */
export function periodFromHash(hash: string): { year: number; month: number } | null {
  const match = /^#(\d{4})-(\d{1,2})$/.exec(hash.trim());
  if (match === null) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  if (year < 2020 || year > 2100 || month < 1 || month > 12) return null;
  return { year, month };
}

/** Parse `?aar=2026` alongside `#sammenstilling` for the annual employee summary section. */
export function sammenstillingYearFromLocation(search: string, hash: string): number | null {
  if (hash.trim() !== '#sammenstilling') return null;
  const raw = new URLSearchParams(search).get('aar');
  if (raw === null || !/^\d{4}$/.test(raw)) return null;
  const year = Number(raw);
  return year >= 2020 && year <= 2100 ? year : null;
}

/**
 * True once an A-melding A03 feedback poll has resolved (accepted, rejected,
 * failed, or payment KID has arrived).
 */
export function isAmeldingA03Resolved(
  sub: Pick<AmeldingSubmission, 'status' | 'forskuddstrekk_kid' | 'aga_kid'>,
): boolean {
  return (
    sub.status === 'godkjent' ||
    sub.status === 'avvist' ||
    sub.status === 'feilet' ||
    sub.forskuddstrekk_kid !== null ||
    sub.aga_kid !== null
  );
}

/**
 * Returns the latest pending A-melding submission for the active period to
 * auto-poll for A03 feedback, or null when polling should not start.
 */
export function ameldingA03ToAutoPoll<
  T extends Pick<
    AmeldingSubmission,
    'id' | 'year' | 'month' | 'status' | 'forsendelses_id' | 'forskuddstrekk_kid' | 'aga_kid'
  >,
>(
  submissions: readonly T[],
  activeYear: number,
  activeMonth: number,
  systembrukerReady: boolean,
  mayWrite: boolean,
): T | null {
  if (!mayWrite || !systembrukerReady) return null;
  const latest = submissions.find((item) => item.year === activeYear && item.month === activeMonth);
  if (latest === undefined || latest.status !== 'sendt' || !latest.forsendelses_id) return null;
  if (isAmeldingA03Resolved(latest)) return null;
  return latest;
}

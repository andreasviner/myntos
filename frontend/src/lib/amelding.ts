/**
 * Pure formatting and reconciliation display helpers for A-melding (`/amelding/`).
 */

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

export function ameldingStatusMeta(status: string): { label: string; tone: AmeldingTone } {
  switch (status) {
    case 'godkjent':
      return { label: 'Godkjent (A03)', tone: 'positive' };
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
    default:
      return code;
  }
}

export function incomeFordelLabel(fordel: string | undefined): string {
  if (fordel === 'utgiftsgodtgjoerelse') return 'Utgiftsgodtgjørelse';
  return 'Kontantytelse';
}

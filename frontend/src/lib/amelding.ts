/**
 * Pure formatting and reconciliation display helpers for A-melding (`/amelding/`).
 */

import { BANK_KID_WARNING, FORSKUDDSTREKK_2026_INFO, formatAccountNumber } from './lonn';

export { BANK_KID_WARNING, FORSKUDDSTREKK_2026_INFO, formatAccountNumber };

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
    case 'bonus':
      return 'Bonus';
    case 'annet':
      return 'Annen trekkpliktig lønn';
    case 'trekkILoennForFerie':
      return 'Trekk i lønn for ferie';
    case 'feriepenger':
      return 'Feriepenger';
    default:
      return code;
  }
}

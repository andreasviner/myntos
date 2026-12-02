/**
 * Pure formatting, badge, rule, and KPI helpers for `/fravaer/` (Ferie og fravær).
 *
 * Kept outside the Astro page so Vitest can assert Norwegian bokmål labels,
 * statutory follow-up tones, eligibility checks, and decimal-string formatting.
 */

import type {
  AbsenceKind,
  AbsenceListResponse,
  AbsenceRecord,
  FollowupMilestoneStatus,
  InntektsmeldingStatus,
  InntektsmeldingYtelse,
  SickLeaveFollowupListResponse,
  VacationBalanceListResponse,
} from './api_fravaer';

export type BadgeTone = 'neutral' | 'positive' | 'warning' | 'danger';

export const ABSENCE_KIND_OPTIONS: ReadonlyArray<{ code: AbsenceKind; label: string }> = [
  { code: 'ferie', label: 'Ferie' },
  { code: 'egenmelding', label: 'Egenmelding' },
  { code: 'sykemelding', label: 'Sykemelding' },
  { code: 'omsorgsdager', label: 'Omsorgsdager (sykt barn)' },
  { code: 'foreldrepermisjon', label: 'Foreldrepermisjon' },
  { code: 'ulonnet_permisjon', label: 'Ulønnet permisjon' },
  { code: 'avspasering', label: 'Avspasering' },
];

export const INNTEKTSMELDING_YTELSE_OPTIONS: ReadonlyArray<{
  code: InntektsmeldingYtelse;
  label: string;
}> = [
  { code: 'sykepenger', label: 'Sykepenger' },
  { code: 'foreldrepenger', label: 'Foreldrepenger' },
  { code: 'svangerskapspenger', label: 'Svangerskapspenger' },
  { code: 'pleiepenger', label: 'Pleiepenger' },
  { code: 'omsorgspenger', label: 'Omsorgspenger' },
];

export const INNTEKTSMELDING_STATUS_OPTIONS: ReadonlyArray<{
  code: InntektsmeldingStatus;
  label: string;
}> = [
  { code: 'utkast', label: 'Utkast' },
  { code: 'klar', label: 'Klar for innsending' },
  { code: 'sendt_manuelt', label: 'Sendt manuelt til NAV' },
];

export function absenceKindLabel(kind: string): string {
  const found = ABSENCE_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export function absenceStatusMeta(status: string): { label: string; tone: BadgeTone } {
  switch (status) {
    case 'godkjent':
      return { label: 'Godkjent', tone: 'positive' };
    case 'sokt':
      return { label: 'Til godkjenning', tone: 'warning' };
    case 'avslatt':
      return { label: 'Avslått', tone: 'danger' };
    case 'kansellert':
      return { label: 'Kansellert', tone: 'neutral' };
    case 'utkast':
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

export function ytelseLabel(ytelse: string): string {
  const found = INNTEKTSMELDING_YTELSE_OPTIONS.find((item) => item.code === ytelse);
  return found ? found.label : ytelse;
}

export function inntektsmeldingStatusMeta(status: string): { label: string; tone: BadgeTone } {
  switch (status) {
    case 'sendt_manuelt':
      return { label: 'Sendt manuelt', tone: 'positive' };
    case 'klar':
      return { label: 'Klar', tone: 'warning' };
    case 'utkast':
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

export function milestoneStatusMeta(status: FollowupMilestoneStatus): {
  label: string;
  tone: BadgeTone;
} {
  switch (status) {
    case 'forfalt':
      return { label: 'Forfalt', tone: 'danger' };
    case 'snart':
      return { label: 'Innen 7 dager', tone: 'warning' };
    case 'kommende':
    default:
      return { label: 'Kommende', tone: 'neutral' };
  }
}

/** Format a decimal string or number of days using Norwegian decimal comma. */
export function formatDays(value: string | number): string {
  const num = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(num)) return `${value} dager`;
  const rounded = Math.round(num * 100) / 100;
  const text = Number.isInteger(rounded)
    ? String(rounded)
    : rounded.toFixed(2).replace(/0$/, '').replace('.', ',');
  return rounded === 1 ? `${text} dag` : `${text} dager`;
}

export function formatDaysUntilDue(days: number): string {
  if (days < 0) {
    const overdue = Math.abs(days);
    return overdue === 1 ? 'Forfalt i går' : `Forfalt for ${overdue} dager siden`;
  }
  if (days === 0) return 'Frist i dag';
  if (days === 1) return 'Om 1 dag';
  return `Om ${days} dager`;
}

export function formatPeriodSplit(
  employerDays: number,
  navDays: number,
  kind: AbsenceKind,
): string {
  if (kind === 'egenmelding' || kind === 'sykemelding') {
    if (navDays > 0) {
      return `${employerDays} d. arbeidsgiver · ${navDays} d. NAV`;
    }
    return `${employerDays} d. arbeidsgiverperiode`;
  }
  if (kind === 'foreldrepermisjon' && navDays > 0) {
    return `${navDays} d. NAV`;
  }
  return '–';
}

export function canApproveOrReject(record: Pick<AbsenceRecord, 'status'>): boolean {
  return record.status === 'sokt' || record.status === 'utkast';
}

export function canCreateNavRefund(
  record: Pick<AbsenceRecord, 'status' | 'kind' | 'nav_period_days' | 'nav_refund_claim_id'>,
): boolean {
  return (
    record.status === 'godkjent' &&
    (record.kind === 'sykemelding' || record.kind === 'foreldrepermisjon') &&
    record.nav_period_days > 0 &&
    record.nav_refund_claim_id === null
  );
}

export function canDeleteAbsence(
  record: Pick<AbsenceRecord, 'status' | 'nav_refund_claim_id'>,
): boolean {
  return record.status !== 'godkjent' && record.nav_refund_claim_id === null;
}

export function canCancelAbsence(
  record: Pick<AbsenceRecord, 'status' | 'nav_refund_claim_id'>,
): boolean {
  return record.status === 'godkjent' && record.nav_refund_claim_id === null;
}

export interface FravaerKpis {
  remainingVacationDays: string;
  pendingApprovalCount: number;
  activeSickCount: number;
  urgentFollowupsCount: number;
}

export function summarizeFravaerKpis(
  balances: VacationBalanceListResponse,
  absences: AbsenceListResponse,
  followups: SickLeaveFollowupListResponse,
): FravaerKpis {
  return {
    remainingVacationDays: formatDays(balances.total_remaining_days),
    pendingApprovalCount: absences.pending_count,
    activeSickCount: absences.active_sick_count,
    urgentFollowupsCount:
      followups.overdue_milestone_count + followups.upcoming_within_7d_count,
  };
}

/** Normalise a user-typed decimal amount/day input ("1 234,50" -> "1234.50"). */
export function normaliseDecimalInput(raw: string): string | null {
  const cleaned = raw.trim().replace(/\s+/g, '').replace(',', '.');
  return cleaned === '' ? null : cleaned;
}

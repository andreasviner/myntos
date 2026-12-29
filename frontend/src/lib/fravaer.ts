/**
 * Pure formatting, badge, rule, and KPI helpers for `/fravaer/` (Ferie og fravær).
 *
 * Kept outside the Astro page so Vitest can assert Norwegian bokmål labels,
 * statutory follow-up tones, eligibility checks, and decimal-string formatting.
 */

import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';
import type {
  AbsenceKind,
  AbsenceListResponse,
  AbsenceRecord,
  FollowupMilestoneStatus,
  InntektsmeldingDraft,
  InntektsmeldingStatus,
  InntektsmeldingYtelse,
  NavApiFamily,
  NavForespoersel,
  NavIntegrationStatus,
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
  { code: 'pleiepenger_livets_sluttfase', label: 'Pleiepenger i livets sluttfase' },
  { code: 'opplaeringspenger', label: 'Opplæringspenger' },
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

const NAV_API_FAMILY_LABELS: Readonly<Record<NavApiFamily, string>> = {
  sykepenger: 'Sykepenger',
  foreldrepenger: 'Foreldrepenger',
  sif: 'Sykdom i familien',
};

export const NAV_ENDRING_AARSAK_OPTIONS: ReadonlyArray<{
  code: string;
  label: string;
}> = [
  { code: 'Bonus', label: 'Bonus' },
  { code: 'VarigLoennsendring', label: 'Varig lønnsendring' },
  { code: 'Nyansatt', label: 'Nyansatt' },
  { code: 'Tariffendring', label: 'Tariffendring' },
  { code: 'Ferie', label: 'Ferie' },
  { code: 'Ferietrekk', label: 'Ferietrekk' },
  { code: 'NyStilling', label: 'Ny stilling' },
  { code: 'NyStillingsprosent', label: 'Ny stillingsprosent' },
  { code: 'Permisjon', label: 'Permisjon' },
  { code: 'Permittering', label: 'Permittering' },
  { code: 'Sykefravaer', label: 'Sykefravær' },
  { code: 'Feilregistrert', label: 'Feilregistrert' },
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
    case 'godkjent_nav':
      return { label: 'Godkjent av NAV', tone: 'positive' };
    case 'sendt_nav':
      return { label: 'Sendt til NAV', tone: 'warning' };
    case 'avvist_nav':
      return { label: 'Avvist av NAV', tone: 'danger' };
    case 'sendt_manuelt':
      return { label: 'Sendt manuelt', tone: 'positive' };
    case 'klar':
      return { label: 'Klar', tone: 'warning' };
    case 'utkast':
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

export function isManualDraftStatus(status: string): boolean {
  return status === 'utkast' || status === 'klar' || status === 'sendt_manuelt';
}

export function navForespoerselStatusMeta(status: string): { label: string; tone: BadgeTone } {
  switch (status.trim().toUpperCase()) {
    case 'BESVART':
      return { label: 'Besvart', tone: 'positive' };
    case 'FORKASTET':
      return { label: 'Forkastet', tone: 'neutral' };
    case 'AKTIV':
    case 'UNDER_BEHANDLING':
    case 'NY':
    case 'OPEN':
      return { label: 'Aktiv', tone: 'warning' };
    default:
      return { label: status, tone: 'neutral' };
  }
}

export function navApiFamilyLabel(family: string): string {
  if (family === 'sykepenger' || family === 'foreldrepenger' || family === 'sif') {
    return NAV_API_FAMILY_LABELS[family];
  }
  return family;
}

export function ytelseToNavApiFamily(ytelse: string): NavApiFamily {
  if (ytelse === 'foreldrepenger' || ytelse === 'svangerskapspenger') return 'foreldrepenger';
  if (
    ytelse === 'pleiepenger' ||
    ytelse === 'pleiepenger_livets_sluttfase' ||
    ytelse === 'opplaeringspenger' ||
    ytelse === 'omsorgspenger'
  ) {
    return 'sif';
  }
  return 'sykepenger';
}

export function navReadyServiceLabels(status: NavIntegrationStatus | null): string[] {
  if (!status || !status.maskinporten_configured) return [];
  const labels: string[] = [];
  if (status.sykepenger_inntektsmelding_ready) labels.push('Sykepenger');
  if (status.sykepenger_sykmelding_ready) labels.push('Sykmeldinger');
  if (status.foreldrepenger_ready) labels.push('Foreldrepenger');
  if (status.sif_ready) labels.push('Sykdom i familien');
  return labels;
}

export function hasAnyNavInntektsmeldingReady(status: NavIntegrationStatus | null): boolean {
  if (!status || !status.maskinporten_configured) return false;
  return (
    status.sykepenger_inntektsmelding_ready || status.foreldrepenger_ready || status.sif_ready
  );
}

export function isNavResourceReadyForYtelse(
  status: NavIntegrationStatus | null,
  ytelse: string,
): boolean {
  if (!status || !status.maskinporten_configured) return false;
  const family = ytelseToNavApiFamily(ytelse);
  if (family === 'sykepenger') return status.sykepenger_inntektsmelding_ready;
  if (family === 'foreldrepenger') return status.foreldrepenger_ready;
  return status.sif_ready;
}

export function canCreateDraftFromForespoersel(
  foresp: Pick<NavForespoersel, 'status' | 'draft_id'>,
  drafts: ReadonlyArray<Pick<InntektsmeldingDraft, 'id' | 'status'>> = [],
): boolean {
  if (foresp.status.trim().toUpperCase() === 'FORKASTET') return false;
  if (foresp.draft_id === null) return true;
  const linked = drafts.find((d) => d.id === foresp.draft_id);
  return linked?.status === 'avvist_nav';
}

/** True when a decimal string represents a non-zero difference without floating-point math. */
export function hasNonZeroDecimalDifference(value: string | null | undefined): boolean {
  if (!value) return false;
  const trimmed = value.trim();
  if (!trimmed) return false;
  return !/^[+-]?0+(?:\.0+)?$/.test(trimmed);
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
  const rawRounded = Math.round(num * 100) / 100;
  const rounded = rawRounded === 0 ? 0 : rawRounded;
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

/**
 * Normalise a user-typed decimal amount/day input via the shared locale-aware
 * parser ("45.000" -> "45000" in NB, "1 234,50" -> "1234.50", "12 500 kr" -> "12500").
 * Returns `null` when empty or malformed so callers can reject invalid text
 * instead of silently saving 0 or 1000x-shrunk figures.
 */
export function normaliseDecimalInput(raw: string, decimals = 2): string | null {
  return parseNorwegianAmount(raw, {
    decimals,
    emptyAsZero: false,
    allowThousandsDot: true,
    stripCurrency: true,
  });
}

export function parseAbsenceNumericFields(input: {
  degreeRaw: string;
  workdaysRaw: string;
}):
  | { ok: true; degree_percent: string; workdays: string | null }
  | { ok: false; error: string } {
  const degreeTrim = input.degreeRaw.trim();
  const degree =
    degreeTrim === ''
      ? '100.00'
      : parseNorwegianAmount(degreeTrim, {
          decimals: 2,
          emptyAsZero: false,
          allowThousandsDot: false,
          stripCurrency: false,
        });
  if (degree === null || Number(degree) <= 0 || Number(degree) > 100) {
    return {
      ok: false,
      error: t(
        'Oppgi en gyldig fraværsgrad mellom 1 og 100 %.',
        'Enter a valid absence percentage between 1 and 100%.',
      ),
    };
  }
  const workdaysTrim = input.workdaysRaw.trim();
  const workdays =
    workdaysTrim === ''
      ? null
      : parseNorwegianAmount(workdaysTrim, {
          decimals: 2,
          emptyAsZero: false,
          allowThousandsDot: false,
          stripCurrency: false,
        });
  if (workdaysTrim !== '' && (workdays === null || Number(workdays) < 0)) {
    return {
      ok: false,
      error: t(
        'Oppgi et gyldig antall virkedager (0 eller høyere), eller la feltet stå tomt.',
        'Enter a valid number of workdays (0 or higher), or leave the field blank.',
      ),
    };
  }
  return { ok: true, degree_percent: degree, workdays };
}

export function parseInntektsmeldingNumericFields(input: {
  overrideIncomeRaw: string;
  refundAmtRaw: string;
  natDroppedRaw: string;
}):
  | {
      ok: true;
      overridden_monthly_income: string | null;
      refund_amount_monthly: string | null;
      naturalytelser_dropped_monthly: string;
    }
  | { ok: false; error: string } {
  const overrideTrim = input.overrideIncomeRaw.trim();
  const overridden = overrideTrim === '' ? null : normaliseDecimalInput(overrideTrim, 2);
  if (overrideTrim !== '' && (overridden === null || Number(overridden) < 0)) {
    return {
      ok: false,
      error: t(
        'Oppgi et gyldig månedlig inntektsbeløp i kroner, eller la feltet stå tomt.',
        'Enter a valid monthly income amount in NOK, or leave the field blank.',
      ),
    };
  }
  const refundTrim = input.refundAmtRaw.trim();
  const refund = refundTrim === '' ? null : normaliseDecimalInput(refundTrim, 2);
  if (refundTrim !== '' && (refund === null || Number(refund) < 0)) {
    return {
      ok: false,
      error: t(
        'Oppgi et gyldig månedlig refusjonsbeløp i kroner, eller la feltet stå tomt.',
        'Enter a valid monthly refund amount in NOK, or leave the field blank.',
      ),
    };
  }
  const natTrim = input.natDroppedRaw.trim();
  const natDropped = natTrim === '' ? '0.00' : normaliseDecimalInput(natTrim, 2);
  if (natDropped === null || Number(natDropped) < 0) {
    return {
      ok: false,
      error: t(
        'Oppgi et gyldig beløp for bortfalte naturalytelser (0 eller høyere).',
        'Enter a valid amount for discontinued benefits in kind (0 or higher).',
      ),
    };
  }
  return {
    ok: true,
    overridden_monthly_income: overridden,
    refund_amount_monthly: refund,
    naturalytelser_dropped_monthly: natDropped,
  };
}

/** Validate integer day fields for vacation quota updates so blanks never silently become 0. */
export function parseVacationEntitlementFields(input: {
  statutoryRaw: string;
  transferredRaw: string;
  extraRaw: string;
}):
  | { ok: true; statutory_days: number; transferred_days: number; extra_days: number }
  | { ok: false; error: string } {
  const parseIntRange = (raw: string, min: number, max: number): number | null => {
    const trimmed = raw.trim();
    if (!/^\d+$/.test(trimmed)) return null;
    const n = Number(trimmed);
    return Number.isInteger(n) && n >= min && n <= max ? n : null;
  };
  const statutory = parseIntRange(input.statutoryRaw, 0, 60);
  if (statutory === null) {
    return {
      ok: false,
      error: t(
        'Oppgi et heltall mellom 0 og 60 for lovfestede feriedager.',
        'Enter a whole number between 0 and 60 for statutory holiday days.',
      ),
    };
  }
  const transferred = parseIntRange(input.transferredRaw, 0, 12);
  if (transferred === null) {
    return {
      ok: false,
      error: t(
        'Overførte feriedager må være et heltall mellom 0 og 12.',
        'Carried-over holiday days must be a whole number between 0 and 12.',
      ),
    };
  }
  const extra = parseIntRange(input.extraRaw, 0, 60);
  if (extra === null) {
    return {
      ok: false,
      error: t(
        'Ekstra avtalte feriedager må være et heltall mellom 0 og 60.',
        'Extra agreed holiday days must be a whole number between 0 and 60.',
      ),
    };
  }
  return {
    ok: true,
    statutory_days: statutory,
    transferred_days: transferred,
    extra_days: extra,
  };
}

/**
 * Pure display, validation, and 2026 Norwegian statutory calculation helpers
 * for HR (`/hr/`), Ansattportal (`/min-lonn/`), and payroll depth (`/lonn/`).
 *
 * Kept out of `.astro` pages so Vitest unit tests lock statutory formulas,
 * expiry statuses, and bokmål labels.
 */

import type {
  BenefitKind,
  DeductionKind,
  HrChecklistItem,
  HrContractStatus,
  HrContractType,
  PayCodeCategory,
} from './api_hr';

export const EKOM_ANNUAL_CAP_2026 = 4392;
export const EKOM_MONTHLY_CAP_2026 = 366;
export const FIRMABIL_BRACKET_2026 = 362300;

export const BENEFIT_KIND_OPTIONS: ReadonlyArray<{ code: BenefitKind; label: string; account: string }> = [
  { code: 'ekom', label: 'EKOM (telefon / bredbånd — 366 kr/mnd)', account: '5210' },
  { code: 'firmabil', label: 'Firmabil (standardregel 30 % / 20 %)', account: '5200' },
  { code: 'forsikring', label: 'Skattepliktig forsikring', account: '5220' },
  { code: 'fri_bolig', label: 'Fri bolig / losji', account: '5230' },
  { code: 'annet', label: 'Annen naturalytelse', account: '5280' },
];

export const DEDUCTION_KIND_OPTIONS: ReadonlyArray<{
  code: DeductionKind;
  label: string;
  account: string;
}> = [
  { code: 'utleggstrekk', label: 'Utleggstrekk (namsmann / skatt)', account: '2620' },
  { code: 'bidragstrekk', label: 'Bidragstrekk (NAV Innkreving)', account: '2620' },
  { code: 'fagforening', label: 'Fagforeningskontingent', account: '2690' },
  { code: 'annet_trekk', label: 'Annet fast lønnstrekk', account: '2690' },
];

export const PAY_CODE_CATEGORY_OPTIONS: ReadonlyArray<{
  code: PayCodeCategory;
  label: string;
  defaultAccount: string;
  defaultAga: boolean;
  defaultFeriepenger: boolean;
  defaultAmelding: string;
}> = [
  {
    code: 'lonn',
    label: 'Lønn',
    defaultAccount: '5000',
    defaultAga: true,
    defaultFeriepenger: true,
    defaultAmelding: 'fastloenn',
  },
  {
    code: 'tillegg',
    label: 'Tillegg / godtgjørelse',
    defaultAccount: '5090',
    defaultAga: true,
    defaultFeriepenger: true,
    defaultAmelding: 'annet',
  },
  {
    code: 'styrehonorar',
    label: 'Styrehonorar (konto 5330, uten feriepenger)',
    defaultAccount: '5330',
    defaultAga: true,
    defaultFeriepenger: false,
    defaultAmelding: 'styrehonorarOgGodtgjoerelseIVerv',
  },
  {
    code: 'frilanser',
    label: 'Frilanser / oppdragstaker (konto 5300, uten feriepenger)',
    defaultAccount: '5300',
    defaultAga: true,
    defaultFeriepenger: false,
    defaultAmelding: 'honorarAkkordProsentEllerProvisjonsloenn',
  },
  {
    code: 'kaar',
    label: 'Kår / føderåd (uten AGA og feriepenger)',
    defaultAccount: '5300',
    defaultAga: false,
    defaultFeriepenger: false,
    defaultAmelding: 'annet',
  },
  {
    code: 'trekk',
    label: 'Trekk i bruttolønn',
    defaultAccount: '5000',
    defaultAga: true,
    defaultFeriepenger: true,
    defaultAmelding: 'annet',
  },
];

export const CONTRACT_TYPE_OPTIONS: ReadonlyArray<{ code: HrContractType; label: string }> = [
  { code: 'fast', label: 'Fast ansettelse' },
  { code: 'midlertidig', label: 'Midlertidig ansettelse' },
  { code: 'ekstrahjelp', label: 'Ekstrahjelp / deltid' },
  { code: 'tilkalling', label: 'Tilkallingsvikar' },
  { code: 'styreverv', label: 'Styreverv' },
];

export const CONTRACT_STATUS_OPTIONS: ReadonlyArray<{ code: HrContractStatus; label: string }> = [
  { code: 'utkast', label: 'Utkast' },
  { code: 'sendt', label: 'Sendt til signering' },
  { code: 'signert', label: 'Signert' },
  { code: 'avsluttet', label: 'Avsluttet' },
];

export type StatusTone = 'neutral' | 'positive' | 'warning' | 'danger';

export function benefitKindLabel(kind: string): string {
  const found = BENEFIT_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export function deductionKindLabel(kind: string): string {
  const found = DEDUCTION_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export function payCodeCategoryLabel(category: string): string {
  const found = PAY_CODE_CATEGORY_OPTIONS.find((item) => item.code === category);
  return found ? found.label : category;
}

export function contractTypeLabel(type: string): string {
  const found = CONTRACT_TYPE_OPTIONS.find((item) => item.code === type);
  return found ? found.label : type;
}

export function contractStatusMeta(status: string): { label: string; tone: StatusTone } {
  switch (status) {
    case 'signert':
      return { label: 'Signert', tone: 'positive' };
    case 'sendt':
      return { label: 'Sendt til signering', tone: 'warning' };
    case 'avsluttet':
      return { label: 'Avsluttet', tone: 'neutral' };
    case 'utkast':
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

/**
 * Estimate 2026 monthly taxable company-car benefit (firmabil) for live form preview.
 * Mirrors backend `myntos.domain.lonn.benefits.compute_firmabil_monthly_value`:
 * 30 % up to 362 300 kr + 20 % above, with 75 % basis when car is older than 3 years on Jan 1.
 */
export function estimateFirmabilMonthly2026(
  listPriceNok: number,
  firstRegYear?: number | null,
  incomeYear = 2026,
): string | null {
  if (!Number.isFinite(listPriceNok) || listPriceNok <= 0) return null;
  const isOlderThan3Years =
    typeof firstRegYear === 'number' &&
    Number.isFinite(firstRegYear) &&
    incomeYear - firstRegYear > 3;
  const basis = isOlderThan3Years ? listPriceNok * 0.75 : listPriceNok;
  const low = Math.min(basis, FIRMABIL_BRACKET_2026);
  const high = Math.max(0, basis - FIRMABIL_BRACKET_2026);
  const annual = low * 0.3 + high * 0.2;
  const monthly = Math.round((annual / 12) * 100) / 100;
  return monthly.toFixed(2);
}

/** Classify a certificate's expiry date relative to `todayIso` (YYYY-MM-DD). */
export function certificateExpiryMeta(
  expiresAt: string | null,
  todayIso: string,
): { label: string; tone: StatusTone; daysLeft: number | null } {
  if (!expiresAt) {
    return { label: 'Ingen utløpsdato', tone: 'neutral', daysLeft: null };
  }
  const expMs = Date.parse(`${expiresAt}T00:00:00Z`);
  const todayMs = Date.parse(`${todayIso}T00:00:00Z`);
  if (!Number.isFinite(expMs) || !Number.isFinite(todayMs)) {
    return { label: expiresAt, tone: 'neutral', daysLeft: null };
  }
  const daysLeft = Math.round((expMs - todayMs) / 86_400_000);
  if (daysLeft < 0) {
    return {
      label: `Utløpt for ${Math.abs(daysLeft)} dager siden`,
      tone: 'danger',
      daysLeft,
    };
  }
  if (daysLeft === 0) {
    return { label: 'Utløper i dag', tone: 'danger', daysLeft: 0 };
  }
  if (daysLeft <= 60) {
    return { label: `Utløper om ${daysLeft} dager`, tone: 'warning', daysLeft };
  }
  return { label: `Gyldig (${daysLeft} dager igjen)`, tone: 'positive', daysLeft };
}

/** Compute completion progress over an onboarding/offboarding checklist slice. */
export function checklistProgress(items: ReadonlyArray<Pick<HrChecklistItem, 'completed'>>): {
  done: number;
  total: number;
  percent: number;
} {
  const total = items.length;
  if (total === 0) return { done: 0, total: 0, percent: 0 };
  const done = items.filter((item) => item.completed).length;
  return { done, total, percent: Math.round((done / total) * 100) };
}

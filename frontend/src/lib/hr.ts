/**
 * Pure display, validation, and 2026 Norwegian statutory calculation helpers
 * for HR (`/hr/`), Ansattportal (`/min-lonn/`), and payroll depth (`/lonn/`).
 *
 * Kept out of `.astro` pages so Vitest unit tests lock statutory formulas,
 * expiry statuses, and bokmål labels.
 */

import type {
  BenefitKind,
  CarFuelType,
  DeductionKind,
  HrChecklistItem,
  HrContractType,
  PayCodeCategory,
} from './api_hr';

export const EKOM_MONTHLY_CAP_2026 = 366;
export const FIRMABIL_BRACKET_2025 = 362300;
export const FIRMABIL_BRACKET_2026 = 370300;
export const FIRMABIL_2027_LIST_PRICE_RATE = 0.2;
export const FIRMABIL_2027_DRIVETRAIN_SURCHARGES: Readonly<Record<CarFuelType, number>> = {
  elbil: 16200,
  ladbar_hybrid: 22400,
  diesel: 28100,
  bensin: 39700,
};

export const CAR_FUEL_TYPE_OPTIONS: ReadonlyArray<{
  code: CarFuelType;
  label: string;
  surcharge2027: number;
  surchargeText: string;
}> = [
  { code: 'elbil', label: 'Elbil / hydrogen', surcharge2027: 16200, surchargeText: '16 200 kr' },
  {
    code: 'ladbar_hybrid',
    label: 'Ladbar hybrid (PHEV)',
    surcharge2027: 22400,
    surchargeText: '22 400 kr',
  },
  { code: 'diesel', label: 'Diesel', surcharge2027: 28100, surchargeText: '28 100 kr' },
  { code: 'bensin', label: 'Bensin', surcharge2027: 39700, surchargeText: '39 700 kr' },
];

export const BENEFIT_KIND_OPTIONS: ReadonlyArray<{ code: BenefitKind; label: string; account: string }> = [
  { code: 'ekom', label: 'EKOM (telefon / bredbånd, 366 kr/mnd)', account: '5210' },
  { code: 'firmabil', label: 'Firmabil (standardregel)', account: '5200' },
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

export type StatusTone = 'neutral' | 'positive' | 'warning' | 'danger';

export function benefitKindLabel(kind: string): string {
  const found = BENEFIT_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export function carFuelTypeLabel(fuelType: string): string {
  const found = CAR_FUEL_TYPE_OPTIONS.find((item) => item.code === fuelType);
  return found ? found.label : fuelType;
}

export function carFuelTypeSurchargeText(fuelType: CarFuelType): string {
  const found = CAR_FUEL_TYPE_OPTIONS.find((item) => item.code === fuelType);
  return found ? found.surchargeText : '';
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

function divRoundHalfUpBigInt(numerator: bigint, denominator: bigint): bigint {
  return (numerator + denominator / 2n) / denominator;
}

/**
 * Estimate monthly taxable company-car benefit (firmabil) for live form preview.
 * Mirrors backend `myntos.domain.lonn.benefits.compute_firmabil_monthly_value`
 * using exact BigInt øre arithmetic (zero IEEE-754 float drift):
 * - `incomeYear <= 2026`: 30 % up to 370 300 kr (2026; 362 300 kr in 2025) +
 *   20 % above, with 75 % basis when car is older than 3 years on Jan 1.
 * - `incomeYear >= 2027`: flat 20 % of list price (75 %-reduced only on this
 *   component when older than 3 years on Jan 1) plus the fixed annual
 *   drivetrain surcharge (`elbil` 16 200 kr, `ladbar_hybrid` 22 400 kr,
 *   `diesel` 28 100 kr, `bensin` 39 700 kr). Returns `null` when drivetrain is
 *   missing for `incomeYear >= 2027` (never guesses a default drivetrain).
 */
export function estimateFirmabilMonthly(
  listPriceNok: number,
  firstRegYear?: number | null,
  incomeYear = 2026,
  carFuelType?: CarFuelType | null,
): string | null {
  if (!Number.isFinite(listPriceNok) || listPriceNok <= 0) return null;
  const scaledPriceOre = Math.round(listPriceNok * 100);
  if (!Number.isSafeInteger(scaledPriceOre) || scaledPriceOre <= 0) return null;
  const priceOre = BigInt(scaledPriceOre);

  const isOlderThan3Years =
    typeof firstRegYear === 'number' &&
    Number.isFinite(firstRegYear) &&
    incomeYear - firstRegYear > 3;
  // Exact 75 % reduction with ROUND_HALF_UP to integer øre.
  const basisOre = isOlderThan3Years ? divRoundHalfUpBigInt(priceOre * 3n, 4n) : priceOre;

  let annualOre: bigint;
  if (incomeYear >= 2027) {
    if (!carFuelType || !(carFuelType in FIRMABIL_2027_DRIVETRAIN_SURCHARGES)) {
      return null;
    }
    const surchargeOre = BigInt(FIRMABIL_2027_DRIVETRAIN_SURCHARGES[carFuelType]) * 100n;
    // 20 % = 1/5 of basisOre + fixed annual drivetrain surcharge.
    annualOre = divRoundHalfUpBigInt(basisOre, 5n) + surchargeOre;
  } else {
    const bracketOre =
      BigInt(incomeYear <= 2025 ? FIRMABIL_BRACKET_2025 : FIRMABIL_BRACKET_2026) * 100n;
    const lowOre = basisOre < bracketOre ? basisOre : bracketOre;
    const highOre = basisOre > bracketOre ? basisOre - bracketOre : 0n;
    // 30 % of lowOre + 20 % of highOre = (3 * lowOre + 2 * highOre) / 10.
    annualOre = divRoundHalfUpBigInt(lowOre * 3n + highOre * 2n, 10n);
  }

  const monthlyOre = divRoundHalfUpBigInt(annualOre, 12n);
  const whole = monthlyOre / 100n;
  const cents = (monthlyOre % 100n).toString().padStart(2, '0');
  return `${whole.toString()}.${cents}`;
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

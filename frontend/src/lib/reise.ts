/**
 * Pure presentation, live preview calculation, and workflow eligibility helpers
 * for travel claims (reiseregning), employee outlays (utlegg), and ENK kjørebok.
 *
 * Kept free of DOM and network calls so rate previews, ENK 6 000 km progress
 * thresholds, voucher links, and action guards are unit-tested directly in Vitest.
 * All preview arithmetic uses integer øre (1 NOK = 100 øre) so the client-side
 * estimate matches the backend's exact Decimal rounding without IEEE-754 drift.
 * The server remains the authoritative source of truth on save and booking.
 */

import { formatOreNumber } from './amount';
import { currentLocale, isEnglish, t } from './i18n';
import type {
  TravelClaim,
  TravelClaimStatus,
  TravelClaimType,
  TravelDiettType,
  TravelItemKind,
  TravelRateScheme,
  TravelRatesResponse,
} from './api';

export interface SplitEstimate {
  gross: string;
  taxFree: string;
  taxable: string;
  grossOre: number;
  taxFreeOre: number;
  taxableOre: number;
}

/** Fallback 2026 Norwegian statutory rates used before the server response arrives. */
export const DEFAULT_RATES_2026: Omit<TravelRatesResponse, 'company_id' | 'is_enk'> = {
  year: 2026,
  provisional: false,
  km_tax_free: '3.50',
  km_statens: '5.30',
  km_excess: '1.80',
  km_passenger_supplement: '1.00',
  km_trailer_supplement: '1.00',
  km_off_road_supplement: '1.00',
  enk_km_cap: '6000',
  nattillegg_ulegitimert: '452.00',
  meal_deduction_breakfast: '0.20',
  meal_deduction_lunch: '0.30',
  meal_deduction_dinner: '0.50',
  diett: [
    {
      code: 'dag_6_12',
      label: 'Dagsreise 6 til 12 timer',
      tax_free: '200.00',
      statens: '397.00',
      excess: '197.00',
    },
    {
      code: 'dag_over_12',
      label: 'Dagsreise over 12 timer',
      tax_free: '400.00',
      statens: '736.00',
      excess: '336.00',
    },
    {
      code: 'over_hotell',
      label: 'Overnatting på hotell (uten måltider)',
      tax_free: '693.00',
      statens: '1012.00',
      excess: '319.00',
    },
    {
      code: 'over_hybel_uten_kok',
      label: 'Overnatting på hybel uten kokemulighet / pensjonat / brakke',
      tax_free: '400.00',
      statens: '400.00',
      excess: '0.00',
    },
    {
      code: 'over_hybel_med_kok',
      label: 'Overnatting på hybel med kokemulighet eller privat',
      tax_free: '107.00',
      statens: '107.00',
      excess: '0.00',
    },
    {
      code: 'langtransport',
      label: 'Langtransportsjåfør (døgn)',
      tax_free: '400.00',
      statens: '400.00',
      excess: '0.00',
    },
  ],
};

/** Fallback 2027 Norwegian statutory rates (PM-2026-11, from 1 January 2027). */
export const DEFAULT_RATES_2027: Omit<TravelRatesResponse, 'company_id' | 'is_enk'> = {
  ...DEFAULT_RATES_2026,
  year: 2027,
  provisional: false,
  km_statens: '5.71',
  km_excess: '2.21',
  diett: [
    {
      code: 'dag_6_12',
      label: 'Dagsreise 6 til 12 timer',
      tax_free: '200.00',
      statens: '422.00',
      excess: '222.00',
    },
    {
      code: 'dag_over_12',
      label: 'Dagsreise over 12 timer',
      tax_free: '400.00',
      statens: '782.00',
      excess: '382.00',
    },
    {
      code: 'over_hotell',
      label: 'Overnatting på hotell (uten måltider)',
      tax_free: '712.00',
      statens: '1080.00',
      excess: '368.00',
    },
    {
      code: 'over_hybel_uten_kok',
      label: 'Overnatting på hybel uten kokemulighet / pensjonat / brakke',
      tax_free: '400.00',
      statens: '400.00',
      excess: '0.00',
    },
    {
      code: 'over_hybel_med_kok',
      label: 'Overnatting på hybel med kokemulighet eller privat',
      tax_free: '110.00',
      statens: '110.00',
      excess: '0.00',
    },
    {
      code: 'langtransport',
      label: 'Langtransportsjåfør (døgn)',
      tax_free: '400.00',
      statens: '400.00',
      excess: '0.00',
    },
  ],
};

/** Select the appropriate fallback statutory rate table for `year` before API data arrives. */
export function defaultRatesForYear(
  year: number,
): Omit<TravelRatesResponse, 'company_id' | 'is_enk'> {
  if (year <= 2026) return DEFAULT_RATES_2026;
  if (year === 2027) return DEFAULT_RATES_2027;
  return { ...DEFAULT_RATES_2027, year, provisional: true };
}

/** Label for the Statens reiseregulativ option reflecting the selected year's km rate. */
export function statensSchemeOptionLabel(kmStatens: string): string {
  const formatted = isEnglish() ? kmStatens.replace(',', '.') : kmStatens.replace('.', ',');
  return t(
    `Statens reiseregulativ (${formatted} kr/km)`,
    `Government travel rates (NOK ${formatted}/km)`,
  );
}

/** Banner copy when foreign per-diem rates for `year` fall back to an earlier confirmed table. */
export function foreignRatesProvisionalMessage(year: number): string {
  return t(
    `Merk: Statens utenlandsdietter for ${year} er foreløpige og bruker 2026-tabellen inntil nye satser for utlandet (PM-2026-10) er lagt inn. Innenlandske satser for ${year} er oppdatert.`,
    `Note: Government foreign per-diem rates for ${year} are provisional and currently fall back to the 2026 foreign table until updated rates (PM-2026-10) are loaded. Domestic ${year} rates are up to date.`,
  );
}

export const ENK_KM_CAP = 6000;
export const ENK_APPROACHING_KM = 5000;

export const OUTLAY_ACCOUNTS = [
  { number: '7140', description: 'Reisekostnad, ikke opplysningspliktig (billetter, hotell, bom)' },
  { number: '7160', description: 'Diettkostnad, ikke opplysningspliktig (faktisk mat på reise)' },
  { number: '7130', description: 'Reisekostnad, opplysningspliktig' },
  { number: '7100', description: 'Bilgodtgjørelse, opplysningspliktig' },
] as const;

export const OUTLAY_TAX_CODES = [
  { code: '0', label: '0 - Ingen mva (mat/servering, bompenger, utland, ikke mva-reg.)' },
  { code: '13', label: '13 - Inngående mva 12 % (persontransport, hotell, kino)' },
  { code: '1', label: '1 - Inngående mva 25 % (ordinære kjøp)' },
  { code: '11', label: '11 - Inngående mva 15 % (næringsmidler)' },
  { code: '12', label: '12 - Inngående mva 11,11 % (råfisk)' },
] as const;

/** Allowed outlay VAT codes for the given VAT registration state and currency. */
export function allowedOutlayTaxCodes(
  vatActive: boolean,
  isForeignCurrency: boolean,
): readonly (typeof OUTLAY_TAX_CODES)[number][] {
  if (!vatActive || isForeignCurrency) {
    return OUTLAY_TAX_CODES.filter((tc) => tc.code === '0');
  }
  return OUTLAY_TAX_CODES;
}

/** Parse a canonical decimal string (e.g. "3.50" or "1234.56") into safe integer øre. */
export function decimalToOre(value: string): number {
  const scaled = decimalToScaledBigInt(value, 2);
  if (scaled === null) return 0;
  const ore = Number(scaled);
  if (!Number.isSafeInteger(ore)) return 0;
  return ore === 0 ? 0 : ore;
}

/** Format integer øre back to a canonical 2-decimal string ("1234.50"). */
export function oreToDecimal(ore: number): string {
  return Number.isSafeInteger(ore) ? formatOreNumber(ore) : '0.00';
}

/** Exact half-up division for non-negative integer ratios using BigInt, null on unsafe overflow. */
function roundHalfUpSafe(numerator: bigint, denominator: bigint): number | null {
  const rounded = (numerator + denominator / 2n) / denominator;
  const num = Number(rounded);
  return Number.isSafeInteger(num) ? num : null;
}

/** Parse a canonical decimal string to scaled BigInt integer units (`10^scale`), rounding half-up. */
function decimalToScaledBigInt(value: string, scale: number): bigint | null {
  const clean = value.trim().replace(',', '.');
  if (!/^-?\d+(\.\d+)?$/.test(clean)) return null;
  const negative = clean.startsWith('-');
  const unsigned = negative ? clean.slice(1) : clean;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const padded = fracPart.padEnd(scale + 1, '0');
  const mainFrac = scale > 0 ? padded.slice(0, scale) : '';
  const roundDigit = Number(padded[scale] ?? '0');
  const factor = 10n ** BigInt(scale);
  let scaled = BigInt(wholePart) * factor + (mainFrac ? BigInt(mainFrac) : 0n);
  if (roundDigit >= 5) scaled += 1n;
  return negative && scaled !== 0n ? -scaled : scaled;
}

/**
 * Preview mileage allowance (kilometergodtgjørelse) using exact BigInt arithmetic.
 * Mirrors backend `domain/reise/rates.py::calculate_kjoring`.
 */
export function estimateKjoring(
  input: {
    km: string;
    scheme: TravelRateScheme;
    passengers?: number;
    trailer?: boolean;
    offRoad?: boolean;
  },
  rates: Pick<
    TravelRatesResponse,
    | 'km_tax_free'
    | 'km_statens'
    | 'km_passenger_supplement'
    | 'km_trailer_supplement'
    | 'km_off_road_supplement'
  > = DEFAULT_RATES_2026,
): SplitEstimate {
  const kmScaled = decimalToScaledBigInt(input.km, 2); // km * 100
  if (kmScaled === null || kmScaled <= 0n) {
    return zeroSplit();
  }
  const baseTaxFreeOre = BigInt(decimalToOre(rates.km_tax_free));
  const baseAppliedOre =
    input.scheme === 'statens_sats' ? BigInt(decimalToOre(rates.km_statens)) : baseTaxFreeOre;
  const passengers = BigInt(Math.max(0, Math.floor(input.passengers ?? 0)));
  const supplementOre =
    passengers * BigInt(decimalToOre(rates.km_passenger_supplement)) +
    (input.trailer ? BigInt(decimalToOre(rates.km_trailer_supplement)) : 0n) +
    (input.offRoad ? BigInt(decimalToOre(rates.km_off_road_supplement)) : 0n);

  const grossOre = roundHalfUpSafe(kmScaled * (baseAppliedOre + supplementOre), 100n);
  const taxFreeOre = roundHalfUpSafe(kmScaled * (baseTaxFreeOre + supplementOre), 100n);
  if (grossOre === null || taxFreeOre === null) return zeroSplit();
  const taxableOre = Math.max(0, grossOre - taxFreeOre);
  return toSplit(grossOre, taxFreeOre, taxableOre);
}

/**
 * Preview per-diem allowance (diett) with statutory meal deductions (20% / 30% / 50%).
 * Mirrors backend `domain/reise/rates.py::calculate_diett`.
 */
export function estimateDiett(
  input: {
    diettType: TravelDiettType;
    scheme: TravelRateScheme;
    quantity?: number;
    breakfastCovered?: boolean;
    lunchCovered?: boolean;
    dinnerCovered?: boolean;
  },
  rates: Pick<
    TravelRatesResponse,
    'diett' | 'meal_deduction_breakfast' | 'meal_deduction_lunch' | 'meal_deduction_dinner'
  > = DEFAULT_RATES_2026,
): SplitEstimate {
  const qty = Math.max(1, Math.floor(input.quantity ?? 1));
  const row = rates.diett.find((r) => r.code === input.diettType);
  if (!row) return zeroSplit();

  const bPct = input.breakfastCovered ? decimalToOre(rates.meal_deduction_breakfast) : 0; // 20 = 20%
  const lPct = input.lunchCovered ? decimalToOre(rates.meal_deduction_lunch) : 0; // 30 = 30%
  const dPct = input.dinnerCovered ? decimalToOre(rates.meal_deduction_dinner) : 0; // 50 = 50%
  const remainingPct = BigInt(Math.max(0, 100 - bPct - lPct - dPct));

  const baseTaxFreeOre = BigInt(decimalToOre(row.tax_free));
  const baseAppliedOre =
    input.scheme === 'statens_sats' ? BigInt(decimalToOre(row.statens)) : baseTaxFreeOre;

  const perDayGross = roundHalfUpSafe(baseAppliedOre * remainingPct, 100n);
  const perDayTaxFree = roundHalfUpSafe(baseTaxFreeOre * remainingPct, 100n);
  if (perDayGross === null || perDayTaxFree === null) return zeroSplit();
  const grossOre = perDayGross * qty;
  const taxFreeRaw = perDayTaxFree * qty;
  if (!Number.isSafeInteger(grossOre) || !Number.isSafeInteger(taxFreeRaw)) return zeroSplit();
  const taxFreeOre = Math.min(grossOre, taxFreeRaw);
  const taxableOre = Math.max(0, grossOre - taxFreeOre);
  return toSplit(grossOre, taxFreeOre, taxableOre);
}

/**
 * Preview unsubstantiated overnight allowance (ulegitimert nattillegg, 452 kr/night).
 * Mirrors backend `domain/reise/rates.py::calculate_nattillegg`.
 */
export function estimateNattillegg(
  quantity = 1,
  rates: Pick<TravelRatesResponse, 'nattillegg_ulegitimert'> = DEFAULT_RATES_2026,
): SplitEstimate {
  const qty = Math.max(1, Math.floor(quantity));
  const grossOre = decimalToOre(rates.nattillegg_ulegitimert) * qty;
  if (!Number.isSafeInteger(grossOre)) return zeroSplit();
  return toSplit(grossOre, grossOre, 0);
}

/** Preview a documented receipt outlay (always tax-free reimbursement). */
export function estimateUtlegg(grossAmount: string): SplitEstimate {
  const grossOre = Math.max(0, decimalToOre(grossAmount));
  return toSplit(grossOre, grossOre, 0);
}

/**
 * Convert a foreign-currency outlay amount (`2 dp`) at `exchangeRate` (`<= 6 dp`)
 * into exact integer NOK øre using BigInt arithmetic (zero IEEE-754 float drift).
 */
export function estimateForeignOutlayNok(
  foreignAmount: string,
  exchangeRate: string,
): SplitEstimate {
  const amtOre = decimalToScaledBigInt(foreignAmount, 2);
  const rateMicro = decimalToScaledBigInt(exchangeRate, 6);
  if (amtOre === null || rateMicro === null || amtOre <= 0n || rateMicro <= 0n) {
    return zeroSplit();
  }
  const grossOre = roundHalfUpSafe(amtOre * rateMicro, 1_000_000n);
  if (grossOre === null) return zeroSplit();
  return toSplit(grossOre, grossOre, 0);
}

export function sumSplits(splits: SplitEstimate[]): SplitEstimate {
  let grossOre = 0n;
  let taxFreeOre = 0n;
  let taxableOre = 0n;
  for (const s of splits) {
    if (
      !Number.isSafeInteger(s.grossOre) ||
      !Number.isSafeInteger(s.taxFreeOre) ||
      !Number.isSafeInteger(s.taxableOre)
    ) {
      return zeroSplit();
    }
    grossOre += BigInt(s.grossOre);
    taxFreeOre += BigInt(s.taxFreeOre);
    taxableOre += BigInt(s.taxableOre);
  }
  const g = Number(grossOre);
  const tf = Number(taxFreeOre);
  const tx = Number(taxableOre);
  if (!Number.isSafeInteger(g) || !Number.isSafeInteger(tf) || !Number.isSafeInteger(tx)) {
    return zeroSplit();
  }
  return toSplit(g, tf, tx);
}

function zeroSplit(): SplitEstimate {
  return toSplit(0, 0, 0);
}

function toSplit(grossOre: number, taxFreeOre: number, taxableOre: number): SplitEstimate {
  return {
    gross: oreToDecimal(grossOre),
    taxFree: oreToDecimal(taxFreeOre),
    taxable: oreToDecimal(taxableOre),
    grossOre,
    taxFreeOre,
    taxableOre,
  };
}

// --- Labels and tones ------------------------------------------------------------

export function claimTypeLabel(claimType: TravelClaimType): string {
  switch (claimType) {
    case 'reiseregning':
      return 'Reiseregning';
    case 'utlegg':
      return 'Utleggsrapport';
    case 'kjorebok':
      return 'Kjørebok (ENK)';
  }
}

export function claimStatusLabel(status: TravelClaimStatus): string {
  switch (status) {
    case 'utkast':
      return 'Utkast';
    case 'godkjent':
      return 'Godkjent';
    case 'bokfort':
      return 'Bokført';
    case 'utbetalt':
      return 'Utbetalt';
    case 'reversert':
      return 'Reversert';
  }
}

export function claimStatusTone(
  status: TravelClaimStatus,
): 'ok' | 'warn' | 'muted' | 'danger' {
  switch (status) {
    case 'utbetalt':
      return 'ok';
    case 'bokfort':
      return 'ok';
    case 'godkjent':
      return 'warn';
    case 'utkast':
      return 'muted';
    case 'reversert':
      return 'danger';
  }
}

export function rateSchemeLabel(scheme: TravelRateScheme): string {
  return scheme === 'statens_sats'
    ? 'Statens reiseregulativ'
    : 'Skatteetatens trekkfrie sats';
}

export function itemKindLabel(kind: TravelItemKind): string {
  switch (kind) {
    case 'kjoring':
      return 'Kjøring';
    case 'diett':
      return 'Diett';
    case 'nattillegg':
      return 'Nattillegg';
    case 'utlegg':
      return 'Utlegg';
  }
}

export function diettTypeLabel(code: TravelDiettType | null): string {
  if (!code) return '';
  const found = DEFAULT_RATES_2026.diett.find((d) => d.code === code);
  return found ? found.label : code;
}

// --- ENK 6 000 km progress helpers -----------------------------------------------

export function kjorebokProgressPercent(bookedKm: string, capKm = ENK_KM_CAP): number {
  const km = Number(bookedKm);
  if (!Number.isFinite(km) || km <= 0 || capKm <= 0) return 0;
  return Math.min(100, Math.round((km / capKm) * 1000) / 10);
}

export function kjorebokCapTone(
  bookedKm: string,
  capKm = ENK_KM_CAP,
  approachingKm = ENK_APPROACHING_KM,
): 'ok' | 'warn' | 'danger' {
  const km = Number(bookedKm);
  if (!Number.isFinite(km) || km < approachingKm) return 'ok';
  if (km >= capKm) return 'danger';
  return 'warn';
}

/** True when adding `additionalKm` to `bookedKm` would reach or exceed 6 000 km. */
export function wouldExceedEnkCap(
  bookedKm: string,
  additionalKm: string,
  capKm = ENK_KM_CAP,
): boolean {
  const totalOre = decimalToOre(bookedKm) + decimalToOre(additionalKm);
  return totalOre >= capKm * 100;
}

// --- Action eligibility and links ------------------------------------------------

export function canEditClaim(claim: Pick<TravelClaim, 'status'>): boolean {
  return claim.status === 'utkast';
}

export function canDeleteClaim(
  claim: Pick<TravelClaim, 'status'> & { payroll_run_id?: number | null },
): boolean {
  if (claim.payroll_run_id != null) return false;
  return claim.status === 'utkast' || claim.status === 'godkjent';
}

export function canApproveClaim(claim: Pick<TravelClaim, 'status'>): boolean {
  return claim.status === 'utkast';
}

export function canBookClaim(
  claim: Pick<TravelClaim, 'status' | 'claim_type'> & { payroll_run_id?: number | null },
): boolean {
  if (claim.payroll_run_id != null) return false;
  if (claim.claim_type === 'kjorebok') {
    return claim.status === 'utkast' || claim.status === 'godkjent';
  }
  return claim.status === 'godkjent';
}

export function canPayoutClaim(
  claim: Pick<TravelClaim, 'status' | 'claim_type'> & { payroll_run_id?: number | null },
): boolean {
  if (claim.payroll_run_id != null) return false;
  return claim.status === 'bokfort' && claim.claim_type !== 'kjorebok';
}

export function canReverseClaim(
  claim: Pick<TravelClaim, 'status'> & { payroll_run_id?: number | null },
): boolean {
  if (claim.payroll_run_id != null) return false;
  return claim.status === 'bokfort' || claim.status === 'utbetalt';
}

export function canAttachReceipt(
  claim: Pick<TravelClaim, 'status' | 'transaction_id'>,
): boolean {
  return (
    claim.transaction_id !== null &&
    (claim.status === 'bokfort' || claim.status === 'utbetalt')
  );
}

/** Link to a posted REISE voucher on the /bilag/ ledger page. */
export function reiseVoucherUrl(voucherNo: string): string {
  const yearMatch = /^(\d{4})-/.exec(voucherNo);
  const params = new URLSearchParams({ journal: 'REISE', sok: voucherNo });
  if (yearMatch?.[1]) {
    params.set('aar', yearMatch[1]);
  }
  return `/bilag/?${params.toString()}`;
}

export function formatKm(km: string | null): string {
  if (!km) return '0 km';
  const value = Number(km);
  if (!Number.isFinite(value)) return `${km} km`;
  const normalized = value === 0 ? 0 : value;
  const formatted = new Intl.NumberFormat(currentLocale(), {
    minimumFractionDigits: Number.isInteger(normalized) ? 0 : 1,
    maximumFractionDigits: 2,
  }).format(normalized);
  return `${formatted} km`;
}

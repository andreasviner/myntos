/**
 * Pure formatting and display helpers for payroll (`/lonn/`).
 *
 * Kept out of the Astro page so unit tests can lock Norwegian legal rules,
 * 2026 forskuddstrekk reform copy, AGA zone descriptions, and status badges.
 */

import { normaliseAmount } from './amount';
import type { PayrollRunPaymentItemStatus, PayrollRunPaymentStatus } from './api';
import { formatDecimalDisplay, formatDecimalInput } from './format';
import {
  activeEmploymentsForPeriod,
  defaultBaseSalaryForPeriod,
  type DefaultBaseSalaryResult,
  type ProrationEmploymentLike,
} from './lonn_proration';
import {
  nextNorwegianBusinessDay,
  previousNorwegianBusinessDay,
} from './norwegian_holidays';

export {
  activeEmploymentsForPeriod,
  defaultBaseSalaryForPeriod,
  type DefaultBaseSalaryResult,
  type ProrationEmploymentLike,
};

export const BANK_KID_WARNING =
  'Viktig ved betaling til Skatteetaten (7694 05 24802): Merk aldri bankoverføringen med ' +
  '«Lønn» eller «SALARY» i nettbanken, ellers kan banken fjerne KID-nummeret slik at betalingen ' +
  'ikke blir registrert riktig hos Skatteetaten.';

export const FORSKUDDSTREKK_2026_INFO =
  'Fra 1. januar 2026 er obligatorisk skattetrekkskonto (konto 1950) avviklet. Forskuddstrekk ' +
  'skal betales direkte til Skatteetaten (konto 7694 05 24802) senest første virkedag etter ' +
  'lønnsutbetalingen.';

export const AGA_ZONE_OPTIONS: ReadonlyArray<{ code: string; label: string }> = [
  { code: '1', label: 'Sone 1 (14,1 %)' },
  { code: '1a', label: 'Sone 1a (10,6 % inntil 850 000 kr fribeløp, deretter 14,1 %)' },
  { code: '2', label: 'Sone 2 (10,6 %)' },
  { code: '3', label: 'Sone 3 (6,4 %)' },
  { code: '4', label: 'Sone 4 (5,1 %)' },
  { code: '4a', label: 'Sone 4a (7,9 %, primærnæring 5,1 %)' },
  { code: '5', label: 'Sone 5 (0,0 %, Nord-Troms og Finnmark)' },
];

export const FERIEPENGER_RATE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: '0.1020', label: '10,2 % (4 uker + 1 dag, lovens minimum)' },
  { value: '0.1200', label: '12,0 % (5 uker ferie, standard i AS)' },
  { value: '0.1250', label: '12,5 % (over 60 år med 4 uker + 1 dag)' },
  { value: '0.1430', label: '14,3 % (over 60 år med 5 uker ferie)' },
  // Last, and never a default: only for someone ferieloven does not cover.
  { value: '0.0000', label: '0 % (ingen feriepenger, utenfor ferieloven)' },
];

export const MONTH_NAMES: ReadonlyArray<string> = [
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

export function formatAgaZone(zone: string): string {
  const found = AGA_ZONE_OPTIONS.find((item) => item.code === zone);
  return found ? found.label : `Sone ${zone}`;
}

export function formatPercent(rate: string | number): string {
  const numeric = typeof rate === 'number' ? rate : Number(rate);
  if (!Number.isFinite(numeric)) return '0,0 %';
  return `${(numeric * 100).toFixed(1).replace('.', ',')} %`;
}

export function formatAccountNumber(raw: string | null | undefined): string {
  if (!raw) return 'Ikke registrert';
  const digits = raw.replace(/\D/g, '');
  if (digits.length !== 11) return raw;
  return `${digits.slice(0, 4)} ${digits.slice(4, 6)} ${digits.slice(6)}`;
}

export function formatSkattekort(card: {
  skattekort_type: string;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  skattekort_frikort_belop: string | null;
  skattekort_year: number | null;
}): string {
  const yr = card.skattekort_year ? ` (${card.skattekort_year})` : '';
  switch (card.skattekort_type) {
    case 'tabellkort': {
      const pct = card.skattekort_prosent ? ` / ${formatDecimalInput(card.skattekort_prosent)} %` : '';
      return `Tabell ${card.skattekort_tabell ?? '8000'}${pct}${yr}`;
    }
    case 'prosentkort':
      return `Prosentkort ${formatDecimalInput(card.skattekort_prosent ?? '0')} %${yr}`;
    case 'frikort':
      return `Frikort (${formatDecimalDisplay(card.skattekort_frikort_belop ?? '0')} kr)${yr}`;
    case 'kildeskatt':
      return `Kildeskatt ${formatDecimalInput(card.skattekort_prosent ?? '25')} %${yr}`;
    case 'mangler':
    default:
      return 'Mangler skattekort (50 % trekk)';
  }
}

export type RunStatusTone = 'neutral' | 'positive' | 'warning';

export function payrollRunStatusMeta(status: string): { label: string; tone: RunStatusTone } {
  switch (status) {
    case 'bokfort':
      return { label: 'Bokført', tone: 'positive' };
    case 'reversert':
      return { label: 'Reversert', tone: 'warning' };
    case 'utkast':
    default:
      return { label: 'Utkast', tone: 'neutral' };
  }
}

export function monthLabel(month: number): string {
  return MONTH_NAMES[month - 1] ?? String(month);
}

export function formatPeriodLabel(year: number, month: number): string {
  return `${monthLabel(month)} ${year}`;
}

export const VARIABLE_LINE_KIND_OPTIONS: ReadonlyArray<{
  code:
    | 'timelonn'
    | 'overtid'
    | 'bonus'
    | 'provisjon'
    | 'tillegg'
    | 'trekk'
    | 'styrehonorar'
    | 'frilanser'
    | 'kaar';
  label: string;
  usesHoursRate: boolean;
  defaultFeriepenger: boolean;
}> = [
  { code: 'timelonn', label: 'Timelønn', usesHoursRate: true, defaultFeriepenger: true },
  { code: 'overtid', label: 'Overtid', usesHoursRate: true, defaultFeriepenger: true },
  { code: 'bonus', label: 'Bonus / gratiale', usesHoursRate: false, defaultFeriepenger: true },
  { code: 'provisjon', label: 'Provisjon', usesHoursRate: false, defaultFeriepenger: true },
  { code: 'tillegg', label: 'Tillegg (f.eks. ulempetillegg)', usesHoursRate: false, defaultFeriepenger: true },
  { code: 'styrehonorar', label: 'Styrehonorar (konto 5330, uten feriepenger)', usesHoursRate: false, defaultFeriepenger: false },
  { code: 'frilanser', label: 'Frilanser / oppdragstaker (konto 5300, uten feriepenger)', usesHoursRate: false, defaultFeriepenger: false },
  { code: 'kaar', label: 'Kår / føderåd (uten AGA og feriepenger)', usesHoursRate: false, defaultFeriepenger: false },
  { code: 'trekk', label: 'Trekk i lønn', usesHoursRate: false, defaultFeriepenger: true },
];

export function variableLineKindLabel(kind: string): string {
  const found = VARIABLE_LINE_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export const NAV_REFUND_KIND_OPTIONS: ReadonlyArray<{
  code: 'sykepenger' | 'foreldrepenger' | 'pleiepenger';
  label: string;
  account: string;
}> = [
  { code: 'sykepenger', label: 'Sykepenger', account: '5800' },
  { code: 'foreldrepenger', label: 'Foreldrepenger', account: '5820' },
  { code: 'pleiepenger', label: 'Pleiepenger', account: '5820' },
];

export function navRefundKindLabel(kind: string): string {
  const found = NAV_REFUND_KIND_OPTIONS.find((item) => item.code === kind);
  return found ? found.label : kind;
}

export function navRefundStatusMeta(status: string): { label: string; tone: RunStatusTone } {
  switch (status) {
    case 'utbetalt':
      return { label: 'Utbetalt fra NAV', tone: 'positive' };
    case 'bokfort':
      return { label: 'Bokført krav (1579)', tone: 'neutral' };
    case 'reversert':
      return { label: 'Reversert', tone: 'warning' };
    default:
      return { label: status, tone: 'neutral' };
  }
}

export type EmploymentSalaryType = 'fastloenn' | 'timeloenn' | 'provisjon';

export const SALARY_TYPE_OPTIONS: ReadonlyArray<{
  code: EmploymentSalaryType;
  labelNb: string;
  labelEn: string;
}> = [
  { code: 'fastloenn', labelNb: 'Fastlønn', labelEn: 'Fixed salary' },
  { code: 'timeloenn', labelNb: 'Timelønn', labelEn: 'Hourly wage' },
  { code: 'provisjon', labelNb: 'Provisjon', labelEn: 'Commission' },
];

export const VALID_SALARY_TYPES = new Set<string>(SALARY_TYPE_OPTIONS.map((o) => o.code));

export function salaryTypeLabel(code: string | null | undefined, isEn = false): string {
  const hit = SALARY_TYPE_OPTIONS.find((o) => o.code === code);
  if (!hit) return code || (isEn ? 'Fixed salary' : 'Fastlønn');
  return isEn ? hit.labelEn : hit.labelNb;
}

export interface EmploymentDraftInput {
  startDate: string;
  monthlySalary: string;
  ftePercent: string;
  hoursPerWeek: string;
  occupationCode: string;
  arbeidsforholdId: string;
  salaryType?: string;
  endDate?: string;
  endReason?: string;
}

export type EmploymentDraftValidation =
  | {
      ok: true;
      payload: {
        start_date: string;
        monthly_salary: string;
        fte_percent: string;
        hours_per_week: string;
        occupation_code: string | null;
        arbeidsforhold_id: string | null;
        salary_type: EmploymentSalaryType;
        remuneration_type: EmploymentSalaryType;
        end_date: string | null;
        end_reason: string | null;
      };
    }
  | {
      ok: false;
      error: string;
    };

/**
 * Validate and normalize the "Nytt arbeidsforhold" / "Endre arbeidsforhold" form
 * before calling the API.
 *
 * Normalizes Norwegian spaces and comma decimals (e.g. "55 000,50" -> "55000.50")
 * while refusing empty or ambiguous inputs locally with clear Norwegian copy.
 */
export function validateEmploymentDraft(input: EmploymentDraftInput): EmploymentDraftValidation {
  const startDate = input.startDate.trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(startDate)) {
    return { ok: false, error: 'Oppgi en gyldig startdato.' };
  }

  const salaryTypeRaw = (input.salaryType ?? 'fastloenn').trim() || 'fastloenn';
  if (!VALID_SALARY_TYPES.has(salaryTypeRaw)) {
    return { ok: false, error: 'Velg en gyldig lønnstype (fastlønn, timelønn eller provisjon).' };
  }
  const salaryType = salaryTypeRaw as EmploymentSalaryType;

  const endDateRaw = (input.endDate ?? '').trim();
  let endDate: string | null = null;
  if (endDateRaw !== '') {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(endDateRaw)) {
      return { ok: false, error: 'Oppgi en gyldig sluttdato.' };
    }
    if (endDateRaw < startDate) {
      return { ok: false, error: 'Sluttdato kan ikke være før startdato.' };
    }
    endDate = endDateRaw;
  }
  const endReason = endDate !== null ? (input.endReason ?? '').trim() || null : null;

  const rawSalary = input.monthlySalary.trim();
  if (rawSalary === '' && salaryType === 'fastloenn') {
    return {
      ok: false,
      error: 'Oppgi fast månedslønn i kroner (skriv 0 ved ren timelønn).',
    };
  }
  const monthlySalary = rawSalary === '' ? '0.00' : normaliseAmount(rawSalary, 2);
  if (monthlySalary === null || monthlySalary.startsWith('-')) {
    return {
      ok: false,
      error: 'Oppgi en gyldig fast månedslønn i kroner, for eksempel 55 000 eller 55000,00.',
    };
  }

  if (input.ftePercent.trim() === '') {
    return { ok: false, error: 'Oppgi stillingsprosent mellom 0 og 100.' };
  }
  const ftePercent = normaliseAmount(input.ftePercent, 2);
  if (ftePercent === null || ftePercent.startsWith('-') || Number(ftePercent) > 100) {
    return { ok: false, error: 'Stillingsprosent må være et tall mellom 0 og 100.' };
  }

  if (input.hoursPerWeek.trim() === '') {
    return { ok: false, error: 'Oppgi antall timer per uke for 100 % stilling.' };
  }
  const hoursPerWeek = normaliseAmount(input.hoursPerWeek, 2);
  if (
    hoursPerWeek === null ||
    hoursPerWeek.startsWith('-') ||
    Number(hoursPerWeek) <= 0 ||
    Number(hoursPerWeek) > 168
  ) {
    return {
      ok: false,
      error: 'Timer per uke for 100 % stilling må være større enn 0 og høyst 168.',
    };
  }

  const rawOcc = input.occupationCode.trim();
  let occupationCode: string | null = null;
  if (rawOcc !== '') {
    if (!/^\d{7}$/.test(rawOcc)) {
      return {
        ok: false,
        error:
          'Yrkeskode (STYRK-98) må være 7 siffer. Søk etter stillingstittel og velg fra listen, eller la feltet stå tomt til senere.',
      };
    }
    occupationCode = rawOcc;
  }

  return {
    ok: true,
    payload: {
      start_date: startDate,
      monthly_salary: monthlySalary,
      fte_percent: ftePercent,
      hours_per_week: hoursPerWeek,
      occupation_code: occupationCode,
      arbeidsforhold_id: input.arbeidsforholdId.trim() || null,
      salary_type: salaryType,
      remuneration_type: salaryType,
      end_date: endDate,
      end_reason: endReason,
    },
  };
}

/**
 * Compute the ISO payday (`YYYY-MM-DD`) for `(year, month)` clamped to the month's
 * last calendar day and shifted backward onto the last preceding Norwegian bank day
 * when it falls on a weekend or Norwegian public holiday (mirrors backend
 * `_default_payday`). Falls forward within the same month only if stepping backward
 * would leave `(year, month)` (for example preferred day 1 on 1 January or 1 May).
 */
export function defaultPaydayForPeriod(year: number, month: number, preferredDay: number): string {
  if (!Number.isInteger(year) || year < 2020 || year > 2100) return '';
  if (!Number.isInteger(month) || month < 1 || month > 12) return '';
  const clampedPref = Number.isInteger(preferredDay)
    ? Math.min(31, Math.max(1, preferredDay))
    : 25;
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const day = Math.min(clampedPref, lastDay);
  const ymPrefix = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}`;
  const raw = `${ymPrefix}-${String(day).padStart(2, '0')}`;
  const candidate = previousNorwegianBusinessDay(raw);
  if (!candidate.startsWith(ymPrefix)) {
    return nextNorwegianBusinessDay(raw);
  }
  return candidate;
}

/**
 * Convert a backend decimal OTP rate (e.g. `"0.0200"`) into a human percentage
 * input string (e.g. `"2.0"` or `"0"`).
 */
export function otpDecimalToPercent(rate: string | number): string {
  const numeric = typeof rate === 'number' ? rate : Number(rate);
  if (!Number.isFinite(numeric) || numeric <= 0) return '0';
  const pct = numeric * 100;
  // Preserve up to two decimals (backend stores 4 decimals on the fraction), dropping trailing zeros beyond 1 decimal.
  const fixed2 = pct.toFixed(2);
  if (fixed2.endsWith('0')) return pct.toFixed(1);
  return fixed2;
}

/**
 * Parse a user-typed OTP percentage (e.g. `"2"`, `"2,0"`, `"5,5"`) into a 4-decimal
 * fraction string accepted by the backend (`"0.0200"`, `"0.0550"`).
 */
export function parseOtpPercentInput(
  raw: string,
): { ok: true; decimal: string } | { ok: false; error: string } {
  if (raw.trim() === '') {
    return { ok: false, error: 'Oppgi en gyldig OTP-sats i prosent mellom 0 og 25.' };
  }
  const cleaned = normaliseAmount(raw, 2);
  if (cleaned === null || cleaned === '' || cleaned.startsWith('-')) {
    return { ok: false, error: 'Oppgi en gyldig OTP-sats i prosent mellom 0 og 25.' };
  }
  const pct = Number(cleaned);
  if (!Number.isFinite(pct) || pct < 0 || pct > 25) {
    return { ok: false, error: 'OTP-sats må være mellom 0 % og 25 %.' };
  }
  return { ok: true, decimal: (pct / 100).toFixed(4) };
}

/**
 * Resolve the active employment covering `(year, month)` using the same rule as
 * backend `_active_employment_for_period`.
 */
export function activeEmploymentForPeriod<
  T extends { start_date: string; end_date: string | null; is_primary: boolean },
>(employments: readonly T[], year: number, month: number): T | null {
  if (!Number.isInteger(year) || !Number.isInteger(month) || month < 1 || month > 12) {
    return null;
  }
  const periodStart = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-01`;
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const periodEnd = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`;
  const active = employments.filter(
    (e) => e.start_date <= periodEnd && (e.end_date === null || e.end_date >= periodStart),
  );
  if (active.length === 0) return null;
  return active.find((e) => e.is_primary) ?? active[0] ?? null;
}

/**
 * Find the earliest employment `start_date` across a list of employees (or null if none).
 */
export function earliestEmploymentStartDate(
  employees: readonly { employments: readonly { start_date: string }[] }[],
): string | null {
  let earliest: string | null = null;
  for (const emp of employees) {
    for (const af of emp.employments) {
      if (af.start_date && (earliest === null || af.start_date < earliest)) {
        earliest = af.start_date;
      }
    }
  }
  return earliest;
}

/**
 * Parse a non-negative NOK amount input (blank defaults to `"0.00"`).
 */
export function parseNonNegativeAmount(
  raw: string,
  fieldLabel: string,
): { ok: true; value: string } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, value: '0.00' };
  const norm = normaliseAmount(trimmed, 2);
  if (norm === null || norm.startsWith('-')) {
    return {
      ok: false,
      error: `Oppgi et gyldig beløp i kroner for ${fieldLabel}, for eksempel 45 000 eller 45000,00.`,
    };
  }
  return { ok: true, value: norm };
}

function padTwoDecimals(canonical: string): string {
  const [intRaw = '0', decRaw = ''] = canonical.split('.');
  const cleanInt = intRaw.replace(/^0+(?=\d)/, '') || '0';
  const cleanDec = `${decRaw}00`.slice(0, 2);
  return `${cleanInt}.${cleanDec}`;
}

function isCanonicalZero(canonical: string): boolean {
  return /^0+(?:\.0+)?$/.test(canonical);
}

/**
 * Format a canonical decimal string (e.g. `"1500.00"` or `"42.50"`) for compact
 * Norwegian display without trailing `.00` noise.
 */
function formatCompactNorwegianDecimal(raw: string, groupThousands = false): string {
  const trimmed = raw.trim();
  if (!/^\d+(?:\.\d+)?$/.test(trimmed)) return raw;
  const padded = padTwoDecimals(trimmed);
  const [intRaw = '0', decRaw = '00'] = padded.split('.');
  const intPart = groupThousands ? intRaw.replace(/\B(?=(\d{3})+(?!\d))/g, ' ') : intRaw;
  if (decRaw === '00') return intPart;
  const trimmedDec = decRaw.endsWith('0') ? decRaw.slice(0, 1) : decRaw;
  return `${intPart},${trimmedDec}`;
}

/**
 * Format an optional standing extra-tax percentage for display/input (`"40.00"` -> `"40"`).
 */
export function formatExtraTaxPercentDisplay(raw: string | null | undefined): string {
  if (!raw) return '';
  const trimmed = raw.trim();
  if (!/^\d+(?:\.\d+)?$/.test(trimmed) || isCanonicalZero(trimmed)) return '';
  return formatCompactNorwegianDecimal(trimmed, false);
}

/**
 * Format an optional standing extra-tax NOK amount for display (`"1500.00"` -> `"1 500"`).
 */
export function formatExtraTaxAmountDisplay(raw: string | null | undefined): string {
  if (!raw) return '';
  const trimmed = raw.trim();
  if (!/^\d+(?:\.\d+)?$/.test(trimmed) || isCanonicalZero(trimmed)) return '';
  return formatCompactNorwegianDecimal(trimmed, true);
}

/**
 * Format a persisted per-run extra-tax override value for an input field.
 * `null`/`undefined` -> `""` (inherit); `"0.00"` -> `"0"` (explicit disable); positive -> compact decimal.
 */
export function formatExtraTaxOverrideInput(raw: string | null | undefined): string {
  if (raw === null || raw === undefined) return '';
  const trimmed = raw.trim();
  if (!/^\d+(?:\.\d+)?$/.test(trimmed)) return '';
  if (isCanonicalZero(trimmed)) return '0';
  return formatCompactNorwegianDecimal(trimmed, false);
}

/**
 * Whether an employee has an active standing voluntary extra tax setting.
 */
export function hasStandingExtraTax(emp: {
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
}): boolean {
  return (
    formatExtraTaxAmountDisplay(emp.extra_tax_amount) !== '' ||
    formatExtraTaxPercentDisplay(emp.extra_tax_min_percent) !== ''
  );
}

/**
 * Compact Norwegian summary of an employee's standing voluntary extra tax withholding,
 * or `null` when none is configured.
 */
export function formatExtraTaxSummary(emp: {
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
}): string | null {
  const amtDisp = formatExtraTaxAmountDisplay(emp.extra_tax_amount);
  const pctDisp = formatExtraTaxPercentDisplay(emp.extra_tax_min_percent);
  if (!amtDisp && !pctDisp) return null;
  if (amtDisp && pctDisp) return `+${amtDisp} kr/mnd · Min. ${pctDisp} %`;
  if (amtDisp) return `+${amtDisp} kr/mnd`;
  return `Min. ${pctDisp} % skatt`;
}

/**
 * Parse standing employee voluntary extra withholding amount in NOK.
 * Blank or `0` resolves to `null` (disabled); negative or malformed inputs fail.
 */
export function parseStandingExtraTaxAmount(
  raw: string,
): { ok: true; value: string | null } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, value: null };
  const norm = normaliseAmount(trimmed, 2);
  if (norm === null || norm.startsWith('-')) {
    return { ok: false, error: 'Ekstra skattetrekk i kroner må være 0 eller høyere.' };
  }
  if (isCanonicalZero(norm)) return { ok: true, value: null };
  return { ok: true, value: padTwoDecimals(norm) };
}

/**
 * Parse standing employee voluntary minimum tax rate in percent (`> 0` and `<= 100`).
 * Blank resolves to `null` (disabled); `0`, negative, or `> 100` fail.
 */
export function parseStandingExtraTaxMinPercent(
  raw: string,
): { ok: true; value: string | null } | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, value: null };
  const norm = normaliseAmount(trimmed, 2);
  if (norm === null || norm.startsWith('-')) {
    return { ok: false, error: 'Minimum skatteprosent må være større enn 0 og høyst 100 %.' };
  }
  const num = Number(norm);
  if (!Number.isFinite(num) || num <= 0 || num > 100) {
    return { ok: false, error: 'Minimum skatteprosent må være større enn 0 og høyst 100 %.' };
  }
  return { ok: true, value: padTwoDecimals(norm) };
}

/**
 * Parse an optional per-run extra-tax NOK override input.
 * Blank -> not provided (inherit standing); `0` -> provided `"0.00"` (explicit disable);
 * positive -> provided amount.
 */
export function parseOverrideExtraTaxAmount(
  raw: string,
  empName: string,
):
  | { ok: true; provided: false; value: null }
  | { ok: true; provided: true; value: string }
  | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, provided: false, value: null };
  const norm = normaliseAmount(trimmed, 2);
  if (norm === null || norm.startsWith('-')) {
    return {
      ok: false,
      error: `Ekstra skattetrekk i kroner for ${empName} må være 0 eller høyere.`,
    };
  }
  return { ok: true, provided: true, value: padTwoDecimals(norm) };
}

/**
 * Parse an optional per-run minimum tax rate override input (`0..100`).
 * Blank -> not provided (inherit standing); `0` -> provided `"0.00"` (explicit disable);
 * `> 0..100` -> provided minimum percent.
 */
export function parseOverrideExtraTaxMinPercent(
  raw: string,
  empName: string,
):
  | { ok: true; provided: false; value: null }
  | { ok: true; provided: true; value: string }
  | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, provided: false, value: null };
  const norm = normaliseAmount(trimmed, 2);
  if (norm === null || norm.startsWith('-')) {
    return {
      ok: false,
      error: `Minimum skatteprosent for ${empName} må være mellom 0 og 100 %.`,
    };
  }
  const num = Number(norm);
  if (!Number.isFinite(num) || num < 0 || num > 100) {
    return {
      ok: false,
      error: `Minimum skatteprosent for ${empName} må være mellom 0 og 100 %.`,
    };
  }
  return { ok: true, provided: true, value: padTwoDecimals(norm) };
}

/**
 * Parse an optional per-run target total withholding tax input in NOK.
 * Blank -> not provided (use automatic tax card calculation); non-negative -> provided amount.
 */
export function parseOverrideTargetTax(
  raw: string,
  empName: string,
):
  | { ok: true; provided: false; value: null }
  | { ok: true; provided: true; value: string }
  | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, provided: false, value: null };
  const norm = normaliseAmount(trimmed, 2);
  if (norm === null || norm.startsWith('-')) {
    return {
      ok: false,
      error: `Skattetrekk i kroner for ${empName} må være 0 eller høyere.`,
    };
  }
  return { ok: true, provided: true, value: padTwoDecimals(norm) };
}

export type PayrollPayoutKey = 'net_salary' | 'forskuddstrekk' | 'aga';

export interface PayrollPayoutItemPlan {
  key: PayrollPayoutKey;
  typeCode: 'lonn_utbetaling' | 'forskuddstrekk' | 'arbeidsgiveravgift_oppgjor';
  accountNumber: '2930' | '2600' | '2770';
  defaultDate: string;
  dueDate: string | null;
  runAmount: string;
  remainingAmount: string;
  accountBalance: string;
  status: 'open' | 'partial' | 'paid';
  defaultDescriptionNb: string;
  defaultDescriptionEn: string;
}

const EN_MONTH_NAMES: ReadonlyArray<string> = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

export function formatPeriodLabelEn(year: number, month: number): string {
  const name = EN_MONTH_NAMES[month - 1] ?? `Month ${month}`;
  return `${name} ${year}`;
}

/**
 * Build the ordered list of bank payouts (net salary 2930, withholding tax 2600,
 * and employer's NIC / AGA 2770) for one posted payroll run, skipping zero-krone
 * items and attaching live ledger settlement state when returned by the backend.
 */
export function buildPayrollPayoutPlan(run: {
  year: number;
  month: number;
  payday: string;
  forskuddstrekk_due_date: string;
  aga_due_date: string;
  total_net: string;
  total_forskuddstrekk: string;
  total_aga: string;
  payment_status?: PayrollRunPaymentStatus | null;
}): PayrollPayoutItemPlan[] {
  const periodNb = formatPeriodLabel(run.year, run.month);
  const periodEn = formatPeriodLabelEn(run.year, run.month);
  const items: PayrollPayoutItemPlan[] = [];

  const pushIfPositive = (
    key: PayrollPayoutKey,
    typeCode: PayrollPayoutItemPlan['typeCode'],
    accountNumber: PayrollPayoutItemPlan['accountNumber'],
    runAmount: string,
    defaultDate: string,
    dueDate: string | null,
    defaultDescriptionNb: string,
    defaultDescriptionEn: string,
    statusItem: PayrollRunPaymentItemStatus | undefined,
  ): void => {
    if (Number(runAmount) <= 0) return;
    const status: 'open' | 'partial' | 'paid' =
      statusItem &&
      (statusItem.status === 'paid' ||
        statusItem.status === 'partial' ||
        statusItem.status === 'open')
        ? statusItem.status
        : 'open';
    items.push({
      key,
      typeCode,
      accountNumber,
      defaultDate,
      dueDate,
      runAmount,
      remainingAmount: statusItem ? statusItem.remaining_amount : runAmount,
      accountBalance: statusItem ? statusItem.account_balance : runAmount,
      status,
      defaultDescriptionNb,
      defaultDescriptionEn,
    });
  };

  pushIfPositive(
    'net_salary',
    'lonn_utbetaling',
    '2930',
    run.total_net,
    run.payday,
    null,
    `Lønnsutbetaling ${periodNb}`,
    `Salary payout ${periodEn}`,
    run.payment_status?.net_salary,
  );
  pushIfPositive(
    'forskuddstrekk',
    'forskuddstrekk',
    '2600',
    run.total_forskuddstrekk,
    run.forskuddstrekk_due_date,
    run.forskuddstrekk_due_date,
    `Forskuddstrekk ${periodNb}`,
    `Withholding tax ${periodEn}`,
    run.payment_status?.forskuddstrekk,
  );
  pushIfPositive(
    'aga',
    'arbeidsgiveravgift_oppgjor',
    '2770',
    run.total_aga,
    run.aga_due_date,
    run.aga_due_date,
    `Arbeidsgiveravgift ${periodNb}`,
    `Employer's NIC (AGA) ${periodEn}`,
    run.payment_status?.aga,
  );
  return items;
}

/** Count how many payroll payout items in `plan` still have an open or partial balance. */
export function openPayrollPayoutCount(plan: readonly PayrollPayoutItemPlan[]): number {
  return plan.filter((item) => item.status !== 'paid').length;
}

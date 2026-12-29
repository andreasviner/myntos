/**
 * Formatting and exact-decimal validation helpers for standing and per-run
 * voluntary extra tax withholding and target withholding tax overrides.
 */

import { normaliseAmount, parseDecimalToOreBigInt } from '../amount';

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
  const hundredths = norm === null ? null : parseDecimalToOreBigInt(norm);
  if (
    norm === null ||
    norm.startsWith('-') ||
    hundredths === null ||
    hundredths <= 0n ||
    hundredths > 10000n
  ) {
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
  const hundredths = norm === null ? null : parseDecimalToOreBigInt(norm);
  if (
    norm === null ||
    norm.startsWith('-') ||
    hundredths === null ||
    hundredths < 0n ||
    hundredths > 10000n
  ) {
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

/**
 * Pure formatting, exact-øre calculation, and validation helpers for the
 * securities register (/verdipapirer/) and annual tax-wealth (formuesverdi)
 * valuations wired into skattemeldingen.
 *
 * All monetary math runs in integer øre via BigInt (zero binary floats).
 */

import type { FormueAssetKind, FormueValuation, OwnedSecurity, SecurityType } from './api';

export const SECURITY_TYPE_LABELS: Record<SecurityType, string> = {
  aksje_norsk: 'Norsk aksje',
  aksje_utenlandsk: 'Utenlandsk aksje',
  aksjefond: 'Aksjefond',
  rentefond: 'Rentefond',
  obligasjon: 'Obligasjon',
  annet: 'Annet verdipapir',
};

export const ASSET_KIND_LABELS: Record<FormueAssetKind, string> = {
  eiendom: 'Fast eiendom',
  verdipapir: 'Verdipapir / aksje',
  annet: 'Annen eiendel',
};

export const SECURITY_TYPES: SecurityType[] = [
  'aksje_norsk',
  'aksje_utenlandsk',
  'aksjefond',
  'rentefond',
  'obligasjon',
  'annet',
];

export const FORMUE_ASSET_KINDS: FormueAssetKind[] = ['eiendom', 'verdipapir', 'annet'];

/**
 * Parse a decimal string ("12 345,67", "-500.5", "0") into integer øre,
 * or null if malformed. Supports arbitrary precision without floats.
 */
export function parseDecimalToOre(raw: string): bigint | null {
  const cleaned = raw.trim().replace(/[\s\u00a0\u202f]/g, '').replace(',', '.');
  if (cleaned === '') return 0n;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (match === null) return null;
  const sign = match[1] === '-' ? -1n : 1n;
  const whole = BigInt(match[2] ?? '0');
  const fracRaw = match[3] ?? '';
  if (fracRaw.length > 6) return null;
  const padded = (fracRaw + '00').slice(0, 2);
  let ore = whole * 100n + BigInt(padded);
  if (fracRaw.length > 2) {
    const nextDigit = Number(fracRaw.charAt(2));
    if (nextDigit >= 5) ore += 1n;
  }
  return sign * ore;
}

/** Format integer øre as a canonical decimal string with 2 decimals ("1234.50"). */
export function oreToDecimalString(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const cents = String(abs % 100n).padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${cents}`;
}

/** Multiply integer øre by 3 / 100 using round-half-up (AS 3 %-regel). */
export function threePercentOfOre(ore: bigint): bigint {
  if (ore <= 0n) return 0n;
  return (ore * 3n + 50n) / 100n;
}

export interface FritaksmetodenPreview {
  exemptDividends: string;
  taxableThreePercent: string;
  exemptRealizedGain: string;
  nonDeductibleRealizedLoss: string;
  eligibleCount: number;
}

/**
 * Compute an AS company's expected fritaksmetoden permanent differences from
 * its registered owned securities (skatteloven § 2-38).
 */
export function computeFritaksmetodenPreview(
  securities: Pick<
    OwnedSecurity,
    'fritaksmetoden_eligible' | 'dividends_received' | 'realized_gain_loss'
  >[],
): FritaksmetodenPreview {
  let dividendsOre = 0n;
  let gainOre = 0n;
  let lossOre = 0n;
  let eligibleCount = 0;

  for (const sec of securities) {
    if (!sec.fritaksmetoden_eligible) continue;
    eligibleCount += 1;
    const div = parseDecimalToOre(sec.dividends_received) ?? 0n;
    if (div > 0n) dividendsOre += div;
    const gl = parseDecimalToOre(sec.realized_gain_loss) ?? 0n;
    if (gl > 0n) gainOre += gl;
    else if (gl < 0n) lossOre += -gl;
  }

  return {
    exemptDividends: oreToDecimalString(dividendsOre),
    taxableThreePercent: oreToDecimalString(threePercentOfOre(dividendsOre)),
    exemptRealizedGain: oreToDecimalString(gainOre),
    nonDeductibleRealizedLoss: oreToDecimalString(lossOre),
    eligibleCount,
  };
}

export interface FormueTotalsPreview {
  totalBookValue: string;
  totalFormueValue: string;
  difference: string;
  count: number;
}

/** Aggregate registered book vs tax-wealth (formue) values without floats. */
export function computeFormueSummary(
  valuations: Pick<FormueValuation, 'book_value' | 'formue_value'>[],
): FormueTotalsPreview {
  let bookOre = 0n;
  let formueOre = 0n;
  for (const row of valuations) {
    bookOre += parseDecimalToOre(row.book_value) ?? 0n;
    formueOre += parseDecimalToOre(row.formue_value) ?? 0n;
  }
  return {
    totalBookValue: oreToDecimalString(bookOre),
    totalFormueValue: oreToDecimalString(formueOre),
    difference: oreToDecimalString(formueOre - bookOre),
    count: valuations.length,
  };
}

/** Validate a 4-digit Norwegian kommunenummer (optional). */
export function validateKommuneNr(raw: string): string | null {
  const cleaned = raw.trim();
  if (cleaned === '') return null;
  if (!/^\d{4}$/.test(cleaned)) {
    return 'Kommunenummer må være 4 sifre (for eksempel 0301).';
  }
  return null;
}

/** Validate an optional 9-digit Norwegian organisasjonsnummer. */
export function validateOptionalOrgnr(raw: string): string | null {
  const cleaned = raw.replace(/\s+/g, '');
  if (cleaned === '') return null;
  if (!/^\d{9}$/.test(cleaned)) {
    return 'Organisasjonsnummer må være 9 sifre.';
  }
  return null;
}

/** Format byte size for attachments (kB / MB) using Norwegian decimal comma. */
export function formatByteSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1).replace('.', ',')} kB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2).replace('.', ',')} MB`;
}

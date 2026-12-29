/**
 * Pure formatting, exact-øre calculation, and validation helpers for the
 * securities register (/verdipapirer/) and annual tax-wealth (formuesverdi)
 * valuations wired into skattemeldingen.
 *
 * All monetary math runs in integer øre via BigInt (zero binary floats).
 */

import type {
  BrokerAccountBalance,
  BrokerCsvPreviewRow,
  FormueAssetKind,
  FormueValuation,
  OwnedSecurity,
  PreviewNewSecurity,
  SecurityEventType,
  SecurityType,
} from './api';
import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

export function securityTypeLabel(kind: SecurityType): string {
  switch (kind) {
    case 'aksje_norsk':
      return t('Norsk aksje', 'Norwegian share');
    case 'aksje_utenlandsk':
      return t('Utenlandsk aksje', 'Foreign share');
    case 'aksjefond':
      return t('Aksjefond', 'Equity fund');
    case 'rentefond':
      return t('Rentefond', 'Bond fund');
    case 'obligasjon':
      return t('Obligasjon', 'Bond');
    case 'annet':
      return t('Annet verdipapir', 'Other security');
  }
}

export function securityEventTypeLabel(kind: SecurityEventType): string {
  switch (kind) {
    case 'kjop':
      return t('Kjøp', 'Purchase');
    case 'salg':
      return t('Salg', 'Sale');
    case 'utbytte':
      return t('Utbytte', 'Dividend');
    case 'verdiendring':
      return t('Verdiendring', 'Valuation');
  }
}

export const ASSET_KIND_LABELS: Record<FormueAssetKind, string> = {
  eiendom: 'Fast eiendom',
  verdipapir: 'Verdipapir / aksje',
  annet: 'Annen eiendel',
};

export function assetKindLabel(kind: FormueAssetKind): string {
  switch (kind) {
    case 'eiendom':
      return t('Fast eiendom', 'Real estate');
    case 'verdipapir':
      return t('Verdipapir / aksje', 'Security / share');
    case 'annet':
      return t('Annen eiendel', 'Other asset');
  }
}

/**
 * Rule 12 safe statutory default matching backend `SecurityCreatePayload`:
 * never silently grant skatteloven § 2-38 fritaksmetoden tax exemption on
 * security creation (depends on AS/ASA entity form, EEA domicile, low-tax
 * country rules, and >= 80 % equity share for funds). Users opt in explicitly.
 */
export function defaultFritaksmetodenForType(_kind: SecurityType): boolean {
  return false;
}

/** True for debt security types that are statutorily ineligible under skatteloven § 2-38. */
export function isFritaksmetodenIneligibleType(kind: string): boolean {
  return kind === 'rentefond' || kind === 'obligasjon';
}

const CSV_LEGAL_SUFFIX_RE =
  /\b(?:asa|as|ab|oyj|a\/s|inc\.?|corp\.?|plc|ltd\.?|limited|nv|se|ag|sa)\b\.?$/i;

function normalizeCsvCoreName(name: string): string {
  const base = name.trim().replace(/\s+/g, ' ').toLowerCase();
  return base.replace(CSV_LEGAL_SUFFIX_RE, '').replace(/^[\s,.-]+|[\s,.-]+$/g, '') || base;
}

/**
 * Resolve the matching `PreviewNewSecurity.key` for a brokerage CSV preview row
 * (mirrors backend `csv_import.py`: normalized ISIN first, then core company name).
 */
export function newSecurityKeyForCsvRow(
  row: Pick<BrokerCsvPreviewRow, 'isin' | 'security_name'>,
  newSecurities: readonly Pick<PreviewNewSecurity, 'key' | 'isin' | 'name'>[],
): string | null {
  const cleanIsin = (row.isin ?? '').replace(/\s+/g, '').toUpperCase();
  if (cleanIsin !== '') {
    const byIsin = newSecurities.find(
      (sec) => sec.key.toUpperCase() === cleanIsin || (sec.isin ?? '').toUpperCase() === cleanIsin,
    );
    if (byIsin) return byIsin.key;
  }
  const core = normalizeCsvCoreName(row.security_name);
  if (core !== '') {
    const byName = newSecurities.find(
      (sec) => sec.key.toLowerCase() === core || normalizeCsvCoreName(sec.name) === core,
    );
    if (byName) return byName.key;
  }
  return cleanIsin || core || null;
}

/**
 * Rule 12 safe default for brokerage CSV import rows:
 * - Existing matched securities send `null` (server keeps their stored setting).
 * - Newly created securities ALWAYS default to `false` unless the user explicitly
 *   opted that specific security in (and never `true` for statutorily ineligible
 *   debt types such as `rentefond` or `obligasjon`).
 */
export function resolveCsvRowFritaksmetoden(
  row: Pick<
    BrokerCsvPreviewRow,
    'matched_security_id' | 'isin' | 'security_name' | 'suggested_security_type'
  >,
  newSecurities: readonly Pick<
    PreviewNewSecurity,
    'key' | 'isin' | 'name' | 'suggested_security_type'
  >[],
  optInKeys: ReadonlySet<string>,
): boolean | null {
  if (row.matched_security_id !== null) return null;
  const key = newSecurityKeyForCsvRow(row, newSecurities);
  if (key === null || !optInKeys.has(key)) return false;
  const matchedNew = newSecurities.find((sec) => sec.key === key);
  const secType = matchedNew?.suggested_security_type ?? row.suggested_security_type ?? '';
  if (isFritaksmetodenIneligibleType(secType)) return false;
  return true;
}

/** Parse a decimal quantity with up to 6 decimals into integer micro-units (1e-6), or null. */
export function parseDecimalToMicros(
  raw: string,
  options?: { allowThousandsDot?: boolean; stripCurrency?: boolean },
): bigint | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: true,
    allowThousandsDot: options?.allowThousandsDot ?? true,
    stripCurrency: options?.stripCurrency ?? true,
  });
  if (parsed === null) return null;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(parsed);
  if (match === null) return null;
  const sign = match[1] === '-' ? -1n : 1n;
  const whole = BigInt(match[2] ?? '0');
  const fracRaw = match[3] ?? '';
  if (fracRaw.length > 6) return null;
  const padded = (fracRaw + '000000').slice(0, 6);
  return sign * (whole * 1_000_000n + BigInt(padded));
}

/** Parse a canonical API decimal quantity string (e.g. "1.500") without Norwegian dot-thousands reinterpretation. */
export function parseApiDecimalToMicros(raw: string): bigint | null {
  return parseDecimalToMicros(raw, { allowThousandsDot: false, stripCurrency: false });
}

/** Normalize a non-negative decimal quantity (up to 6 decimals) for API payloads, or null if invalid / < 0. */
export function normalizeNonNegativeQuantity(raw: string): string | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: true,
    allowThousandsDot: true,
    stripCurrency: true,
  });
  if (parsed === null) return null;
  const micros = parseApiDecimalToMicros(parsed);
  if (micros === null || micros < 0n) return null;
  if (micros === 0n) return '0';
  return parsed.startsWith('+') ? parsed.slice(1) : parsed;
}

/** Normalize a positive decimal quantity string for API payloads, or null if invalid / <= 0. */
export function normalizePositiveQuantity(raw: string): string | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: false,
    allowThousandsDot: true,
    stripCurrency: true,
  });
  if (parsed === null) return null;
  const micros = parseApiDecimalToMicros(parsed);
  if (micros === null || micros <= 0n) return null;
  return parsed.startsWith('+') ? parsed.slice(1) : parsed;
}

/** Format a decimal quantity cleanly without trailing zeroes (e.g. "100.000000" -> "100"). */
export function formatQuantity(raw: string): string {
  const cleaned = raw.trim().replace(',', '.');
  if (!/^-?\d+(?:\.\d+)?$/.test(cleaned)) return raw;
  const trimmed = cleaned.includes('.') ? cleaned.replace(/\.?0+$/, '') : cleaned;
  return (trimmed === '' || trimmed === '-0' ? '0' : trimmed).replace('.', ',');
}

/**
 * Parse a decimal string ("12 345,67", "45.000", "12 500 kr", "-500.5", "0") into integer øre,
 * or null if malformed. Supports arbitrary precision without floats.
 */
export function parseDecimalToOre(
  raw: string,
  options?: { allowThousandsDot?: boolean; stripCurrency?: boolean },
): bigint | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: true,
    allowThousandsDot: options?.allowThousandsDot ?? true,
    stripCurrency: options?.stripCurrency ?? true,
  });
  if (parsed === null) return null;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(parsed);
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

/** Parse a canonical API decimal amount string (e.g. "1.500") without dot-thousands multiplication. */
export function parseApiDecimalToOre(raw: string): bigint | null {
  return parseDecimalToOre(raw, { allowThousandsDot: false, stripCurrency: false });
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
    const div = parseApiDecimalToOre(sec.dividends_received) ?? 0n;
    if (div > 0n) dividendsOre += div;
    const gl = parseApiDecimalToOre(sec.realized_gain_loss) ?? 0n;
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
    bookOre += parseApiDecimalToOre(row.book_value) ?? 0n;
    formueOre += parseApiDecimalToOre(row.formue_value) ?? 0n;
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
    return t(
      'Kommunenummer må være 4 sifre (for eksempel 0301).',
      'Municipality code must be 4 digits (for example 0301).',
    );
  }
  return null;
}

/** Validate an optional 9-digit Norwegian organisasjonsnummer. */
export function validateOptionalOrgnr(raw: string): string | null {
  const cleaned = raw.replace(/\s+/g, '');
  if (cleaned === '') return null;
  if (!/^\d{9}$/.test(cleaned)) {
    return t(
      'Organisasjonsnummer må være 9 sifre.',
      'Organisation number must be 9 digits.',
    );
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

export interface SecuritiesBookSummary {
  totalCost: string;
  totalBookValue: string;
  totalAdjustment: string;
  activeCount: number;
}

/** Sum cost basis, book value, and valuation adjustments across owned securities. */
export function computeSecuritiesBookSummary(
  securities: Pick<OwnedSecurity, 'acquisition_cost' | 'book_value' | 'book_value_adjustment' | 'quantity'>[],
): SecuritiesBookSummary {
  let costOre = 0n;
  let bookOre = 0n;
  let adjOre = 0n;
  let activeCount = 0;

  for (const sec of securities) {
    const cost = parseApiDecimalToOre(sec.acquisition_cost) ?? 0n;
    const adj = parseApiDecimalToOre(sec.book_value_adjustment ?? '0') ?? 0n;
    const book =
      sec.book_value !== undefined
        ? (parseApiDecimalToOre(sec.book_value) ?? cost + adj)
        : cost + adj;
    costOre += cost;
    bookOre += book;
    adjOre += adj;
    const qty = parseApiDecimalToMicros(sec.quantity) ?? 0n;
    if (qty > 0n || book > 0n) activeCount += 1;
  }

  return {
    totalCost: oreToDecimalString(costOre),
    totalBookValue: oreToDecimalString(bookOre),
    totalAdjustment: oreToDecimalString(adjOre),
    activeCount,
  };
}

/** Sum GL balances across non-Norwegian / brokerage deposit accounts (1960+ sub-accounts). */
export function sumBrokerBalancesOre(
  accounts: Pick<BrokerAccountBalance, 'account_kind' | 'gl_balance'>[],
): { totalOre: bigint; count: number } {
  let totalOre = 0n;
  let count = 0;
  for (const acc of accounts) {
    if (acc.account_kind === 'norsk_bank') continue;
    count += 1;
    totalOre += parseApiDecimalToOre(acc.gl_balance) ?? 0n;
  }
  return { totalOre, count };
}

/** Exact integer-øre preview for a securities purchase (gross + brokerage fee). */
export function previewPurchaseTotalOre(
  grossRaw: string,
  feeRaw: string,
): { grossOre: bigint; feeOre: bigint; totalOre: bigint } | null {
  const grossOre = parseDecimalToOre(grossRaw);
  const feeOre = parseDecimalToOre(feeRaw);
  if (grossOre === null || feeOre === null || grossOre <= 0n || feeOre < 0n) return null;
  return { grossOre, feeOre, totalOre: grossOre + feeOre };
}

export interface SalePreviewEstimate {
  netProceedsOre: bigint;
  estimatedCostBasisOre: bigint;
  estimatedGainLossOre: bigint;
}

/** Exact BigInt preview of net proceeds, proportional average cost basis, and gain/loss. */
export function previewSaleEstimate(opts: {
  ownedQty: string;
  ownedCost: string;
  sellQtyRaw: string;
  grossRaw: string;
  feeRaw: string;
}): SalePreviewEstimate | null {
  const ownedMicros = parseApiDecimalToMicros(opts.ownedQty);
  const sellMicros = parseDecimalToMicros(opts.sellQtyRaw);
  const ownedCostOre = parseApiDecimalToOre(opts.ownedCost);
  const grossOre = parseDecimalToOre(opts.grossRaw);
  const feeOre = parseDecimalToOre(opts.feeRaw);
  if (
    ownedMicros === null ||
    sellMicros === null ||
    ownedCostOre === null ||
    grossOre === null ||
    feeOre === null ||
    ownedMicros <= 0n ||
    sellMicros <= 0n ||
    sellMicros > ownedMicros ||
    ownedCostOre < 0n ||
    grossOre <= 0n ||
    feeOre < 0n
  ) {
    return null;
  }
  const netProceedsOre = grossOre - feeOre;
  const estimatedCostBasisOre =
    sellMicros === ownedMicros
      ? ownedCostOre
      : (ownedCostOre * sellMicros + ownedMicros / 2n) / ownedMicros;
  return {
    netProceedsOre,
    estimatedCostBasisOre,
    estimatedGainLossOre: netProceedsOre - estimatedCostBasisOre,
  };
}

/** Exact integer-øre preview for a received dividend (gross minus foreign withholding tax). */
export function previewDividendNetOre(
  grossRaw: string,
  taxRaw: string,
): { grossOre: bigint; taxOre: bigint; netOre: bigint } | null {
  const grossOre = parseDecimalToOre(grossRaw);
  const taxOre = parseDecimalToOre(taxRaw);
  if (grossOre === null || taxOre === null || grossOre <= 0n || taxOre < 0n || taxOre > grossOre) {
    return null;
  }
  return { grossOre, taxOre, netOre: grossOre - taxOre };
}

/** Exact integer-øre preview for a year-end valuation adjustment (new book minus current book). */
export function previewValuationDeltaOre(
  currentBook: string,
  newBookRaw: string,
): { currentOre: bigint; nextOre: bigint; deltaOre: bigint } | null {
  const currentOre = parseApiDecimalToOre(currentBook);
  const nextOre = parseDecimalToOre(newBookRaw);
  if (currentOre === null || nextOre === null || nextOre < 0n) return null;
  return { currentOre, nextOre, deltaOre: nextOre - currentOre };
}

/**
 * Pure formatting, exact-øre calculation, and validation helpers for the
 * securities register (/verdipapirer/) and annual tax-wealth (formuesverdi)
 * valuations wired into skattemeldingen.
 *
 * All monetary math runs in integer øre via BigInt (zero binary floats).
 */

import type {
  BrokerAccountBalance,
  FormueAssetKind,
  FormueValuation,
  OwnedSecurity,
  SecurityEventType,
  SecurityType,
} from './api';
import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

export const SECURITY_TYPE_LABELS: Record<SecurityType, string> = {
  aksje_norsk: 'Norsk aksje',
  aksje_utenlandsk: 'Utenlandsk aksje',
  aksjefond: 'Aksjefond',
  rentefond: 'Rentefond',
  obligasjon: 'Obligasjon',
  annet: 'Annet verdipapir',
};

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

export const SECURITY_EVENT_TYPE_LABELS: Record<SecurityEventType, string> = {
  kjop: 'Kjøp',
  salg: 'Salg',
  utbytte: 'Utbytte',
  verdiendring: 'Verdiendring',
};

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

/** Suggested default fritaksmetoden flag when creating a new security (never forces edits). */
export function defaultFritaksmetodenForType(kind: SecurityType): boolean {
  return kind === 'aksje_norsk' || kind === 'aksje_utenlandsk' || kind === 'aksjefond';
}

/** Parse a decimal quantity with up to 6 decimals into integer micro-units (1e-6), or null. */
export function parseDecimalToMicros(raw: string): bigint | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: true,
    allowThousandsDot: true,
    stripCurrency: true,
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

/** Normalize a positive decimal quantity string for API payloads, or null if invalid / <= 0. */
export function normalizePositiveQuantity(raw: string): string | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: false,
    allowThousandsDot: true,
    stripCurrency: true,
  });
  if (parsed === null) return null;
  const micros = parseDecimalToMicros(parsed);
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
export function parseDecimalToOre(raw: string): bigint | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: true,
    allowThousandsDot: true,
    stripCurrency: true,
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
    const cost = parseDecimalToOre(sec.acquisition_cost) ?? 0n;
    const adj = parseDecimalToOre(sec.book_value_adjustment ?? '0') ?? 0n;
    const book =
      sec.book_value !== undefined
        ? (parseDecimalToOre(sec.book_value) ?? cost + adj)
        : cost + adj;
    costOre += cost;
    bookOre += book;
    adjOre += adj;
    const qty = parseDecimalToMicros(sec.quantity) ?? 0n;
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
    totalOre += parseDecimalToOre(acc.gl_balance) ?? 0n;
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
  const ownedMicros = parseDecimalToMicros(opts.ownedQty);
  const sellMicros = parseDecimalToMicros(opts.sellQtyRaw);
  const ownedCostOre = parseDecimalToOre(opts.ownedCost);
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
  const currentOre = parseDecimalToOre(currentBook);
  const nextOre = parseDecimalToOre(newBookRaw);
  if (currentOre === null || nextOre === null || nextOre < 0n) return null;
  return { currentOre, nextOre, deltaOre: nextOre - currentOre };
}

/**
 * Exact BigInt fixed-point decimal arithmetic for invoice, credit note,
 * recurring template, and FX settlement previews in `/faktura/`.
 *
 * Guarantees zero IEEE-754 floating-point drift, deterministic `ROUND_HALF_UP`
 * rounding (matching Python `Decimal` in Norwegian bookkeeping), and zero `-0.00`.
 */
import { parseNorwegianAmount } from '../number_parse';

const POW10: readonly bigint[] = [
  1n,
  10n,
  100n,
  1_000n,
  10_000n,
  100_000n,
  1_000_000n,
  10_000_000n,
  100_000_000n,
  1_000_000_000n,
  10_000_000_000n,
];

function pow10(n: number): bigint {
  return n >= 0 && n < POW10.length ? POW10[n]! : 10n ** BigInt(n);
}

/**
 * Parse a Norwegian or canonical decimal string into an exact integer scaled by
 * `10^scale`, returning `null` if blank, unparseable, or exceeding `scale` decimals.
 */
export function parseScaledBigInt(
  raw: string | null | undefined,
  scale: number,
  options: { allowThousandsDot?: boolean } = {},
): bigint | null {
  if (raw === undefined || raw === null || raw.trim() === '') return null;
  const normalised = parseNorwegianAmount(raw, {
    decimals: scale,
    emptyAsZero: false,
    allowThousandsDot: options.allowThousandsDot ?? true,
    stripCurrency: true,
  });
  if (normalised === null) return null;
  const negative = normalised.startsWith('-');
  const unsigned = negative ? normalised.slice(1) : normalised;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const fracPadded = fracPart.padEnd(scale, '0').slice(0, scale);
  const magnitude = BigInt(wholePart || '0') * pow10(scale) + (scale > 0 ? BigInt(fracPadded || '0') : 0n);
  return negative && magnitude !== 0n ? -magnitude : magnitude;
}

/** Exact integer division rounded half-away-from-zero (`ROUND_HALF_UP`). */
export function divRoundHalfUp(numerator: bigint, denominator: bigint): bigint {
  if (denominator === 0n) return 0n;
  const negative = (numerator < 0n) !== (denominator < 0n);
  const absNum = numerator < 0n ? -numerator : numerator;
  const absDen = denominator < 0n ? -denominator : denominator;
  const q = (absNum * 2n + absDen) / (2n * absDen);
  if (q === 0n) return 0n;
  return negative ? -q : q;
}

/** Format an exact scaled `bigint` as a canonical fixed-decimal string (never `"-0.00"`). */
export function formatScaledBigInt(value: bigint, scale: number): string {
  if (value === 0n) return scale === 0 ? '0' : `0.${'0'.repeat(scale)}`;
  const negative = value < 0n;
  const abs = negative ? -value : value;
  const factor = pow10(scale);
  const whole = abs / factor;
  if (scale === 0) return `${negative ? '-' : ''}${whole.toString()}`;
  const frac = (abs % factor).toString().padStart(scale, '0');
  return `${negative ? '-' : ''}${whole.toString()}.${frac}`;
}

/**
 * Round a decimal string to `maxDecimals` using exact `ROUND_HALF_UP` and trim
 * trailing fractional zeros (never emitting `"-0"`). Returns `null` if invalid.
 */
export function roundDecimalString(
  raw: string | null | undefined,
  maxDecimals: number,
  options: { allowThousandsDot?: boolean } = {},
): string | null {
  const parseScale = Math.max(maxDecimals + 4, 8);
  const scaled = parseScaledBigInt(raw, parseScale, options);
  if (scaled === null) return null;
  const shift = parseScale - maxDecimals;
  const rounded = shift > 0 ? divRoundHalfUp(scaled, pow10(shift)) : scaled;
  if (rounded === 0n) return '0';
  const formatted = formatScaledBigInt(rounded, maxDecimals);
  if (maxDecimals === 0) return formatted;
  const trimmed = formatted.replace(/\.?0+$/, '');
  return trimmed === '' || trimmed === '-0' ? '0' : trimmed;
}

export interface FxSettlementPreviewInput {
  paidNokRaw: string;
  settledForeignRaw: string;
  remainingForeign: string;
  remainingNok: string;
  exchangeRate: string;
  direction: 'payment' | 'refund';
}

export interface FxSettlementPreviewResult {
  carryingNok: string;
  diffAbs: string;
  sign: -1 | 0 | 1;
}

/**
 * Compute exact FX settlement agio/disagio preview in integer øre without any
 * floating-point arithmetic.
 */
export function computeFxSettlementPreview(
  input: FxSettlementPreviewInput,
): FxSettlementPreviewResult | null {
  const paidNokOre = parseScaledBigInt(input.paidNokRaw, 2);
  if (paidNokOre === null || paidNokOre <= 0n) return null;

  const remForeignOre = parseScaledBigInt(input.remainingForeign, 2) ?? 0n;
  const remNokOre = parseScaledBigInt(input.remainingNok, 2) ?? 0n;
  const settledForeignOre =
    input.settledForeignRaw.trim() === ''
      ? remForeignOre
      : parseScaledBigInt(input.settledForeignRaw, 2);
  if (settledForeignOre === null || settledForeignOre <= 0n) return null;

  const rateScaled =
    parseScaledBigInt(input.exchangeRate, 8, { allowThousandsDot: false }) ?? 0n;

  // On full settlement, clear the exact remaining NOK balance on account 1500.
  let carryingOre: bigint;
  if (settledForeignOre >= remForeignOre) {
    carryingOre = remNokOre;
  } else {
    const proRataOre = divRoundHalfUp(settledForeignOre * rateScaled, pow10(8));
    carryingOre = proRataOre < remNokOre ? proRataOre : remNokOre;
  }

  const diffOre =
    input.direction === 'payment' ? paidNokOre - carryingOre : carryingOre - paidNokOre;
  const absDiff = diffOre < 0n ? -diffOre : diffOre;
  return {
    carryingNok: formatScaledBigInt(carryingOre, 2),
    diffAbs: formatScaledBigInt(absDiff, 2),
    sign: diffOre > 0n ? 1 : diffOre < 0n ? -1 : 0,
  };
}

export interface ExactInvoiceLineInput {
  quantity: string;
  unitPrice: string;
  discountPercent?: string;
  /** VAT rate in percent as a decimal string (e.g. `"25"`, `"15"`, `"0"`). */
  ratePercent: string;
}

export interface ExactInvoiceTotalsInput {
  lines: readonly ExactInvoiceLineInput[];
  discountMode: 'none' | 'percent' | 'amount';
  discountValueRaw: string;
  reverseCharge: boolean;
  exchangeRateRaw?: string;
  clampNegativeQuantity?: boolean;
  clampDiscountPercent?: boolean;
}

export interface ExactInvoiceTotalsResult {
  lineNets: string[];
  lineTotalOre: bigint;
  allowanceOre: bigint;
  netOre: bigint;
  vatOre: bigint;
  grossOre: bigint;
  lineTotal: string;
  allowance: string;
  net: string;
  vat: string;
  gross: string;
  vatNok: string | null;
  grossNok: string | null;
}

const HUNDRED_PCT_SCALE4 = 1_000_000n; // 100.0000 %
const LINE_SUB_SCALE = 10_000n; // 10^6 / 10^2 = 10^4 sub-øre precision

/**
 * Exact BigInt preview calculation for invoice, credit note, and recurring
 * totals with § 5-1-5 VAT rate bucketing and optional NOK FX conversion.
 */
export function computeInvoiceTotalsExact(
  input: ExactInvoiceTotalsInput,
): ExactInvoiceTotalsResult {
  const lineNets: string[] = [];
  let lineSum6 = 0n;
  const buckets = new Map<bigint, bigint>();

  for (const line of input.lines) {
    let qty6 = parseScaledBigInt(line.quantity, 6) ?? 0n;
    if (input.clampNegativeQuantity && qty6 < 0n) qty6 = 0n;
    const price4 = parseScaledBigInt(line.unitPrice, 4) ?? 0n;
    let disc4 = parseScaledBigInt(line.discountPercent ?? '0', 4) ?? 0n;
    if (input.clampDiscountPercent) {
      if (disc4 < 0n) disc4 = 0n;
      if (disc4 > HUNDRED_PCT_SCALE4) disc4 = HUNDRED_PCT_SCALE4;
    }
    const rate4 = input.reverseCharge
      ? 0n
      : (parseScaledBigInt(line.ratePercent, 4, { allowThousandsDot: false }) ?? 0n);

    // qty(6) * price(4) * (100% - disc)(4) / 10^10 => scale 6 (1/10000 øre).
    const lineNet6 = divRoundHalfUp(qty6 * price4 * (HUNDRED_PCT_SCALE4 - disc4), pow10(10));
    lineSum6 += lineNet6;
    buckets.set(rate4, (buckets.get(rate4) ?? 0n) + lineNet6);
    lineNets.push(formatScaledBigInt(divRoundHalfUp(lineNet6, LINE_SUB_SCALE), 2));
  }

  let allowance6 = 0n;
  let vat6 = 0n;

  if (input.discountMode === 'percent' && lineSum6 > 0n) {
    const rawPct4 = parseScaledBigInt(input.discountValueRaw, 4) ?? 0n;
    if (rawPct4 > 0n) {
      const clampedPct4 = rawPct4 > HUNDRED_PCT_SCALE4 ? HUNDRED_PCT_SCALE4 : rawPct4;
      for (const [rate4, basis6] of buckets) {
        const share6 = basis6 > 0n ? divRoundHalfUp(basis6 * clampedPct4, HUNDRED_PCT_SCALE4) : 0n;
        allowance6 += share6;
        vat6 += divRoundHalfUp((basis6 - share6) * rate4, HUNDRED_PCT_SCALE4);
      }
    } else {
      for (const [rate4, basis6] of buckets) {
        vat6 += divRoundHalfUp(basis6 * rate4, HUNDRED_PCT_SCALE4);
      }
    }
  } else if (input.discountMode === 'amount' && lineSum6 > 0n) {
    const rawAmt2 = parseScaledBigInt(input.discountValueRaw, 2) ?? 0n;
    if (rawAmt2 > 0n) {
      const rawAmt6 = rawAmt2 * LINE_SUB_SCALE;
      const cap6 = rawAmt6 > lineSum6 ? lineSum6 : rawAmt6;
      allowance6 = cap6;
      let positiveTotal6 = 0n;
      for (const basis6 of buckets.values()) {
        if (basis6 > 0n) positiveTotal6 += basis6;
      }
      const denom6 = positiveTotal6 > 0n ? positiveTotal6 : lineSum6;
      for (const [rate4, basis6] of buckets) {
        const share6 = basis6 > 0n && denom6 > 0n ? divRoundHalfUp(cap6 * basis6, denom6) : 0n;
        vat6 += divRoundHalfUp((basis6 - share6) * rate4, HUNDRED_PCT_SCALE4);
      }
    } else {
      for (const [rate4, basis6] of buckets) {
        vat6 += divRoundHalfUp(basis6 * rate4, HUNDRED_PCT_SCALE4);
      }
    }
  } else {
    for (const [rate4, basis6] of buckets) {
      vat6 += divRoundHalfUp(basis6 * rate4, HUNDRED_PCT_SCALE4);
    }
  }

  const lineTotalOre = divRoundHalfUp(lineSum6, LINE_SUB_SCALE);
  const allowanceOre = divRoundHalfUp(allowance6, LINE_SUB_SCALE);
  const netOre = lineTotalOre - allowanceOre;
  const vatOre = divRoundHalfUp(vat6, LINE_SUB_SCALE);
  const grossOre = netOre + vatOre;

  let vatNok: string | null = null;
  let grossNok: string | null = null;
  if (input.exchangeRateRaw !== undefined && input.exchangeRateRaw.trim() !== '') {
    const fx8 = parseScaledBigInt(input.exchangeRateRaw, 8, { allowThousandsDot: false });
    if (fx8 !== null && fx8 > 0n) {
      vatNok = formatScaledBigInt(divRoundHalfUp(vatOre * fx8, pow10(8)), 2);
      grossNok = formatScaledBigInt(divRoundHalfUp(grossOre * fx8, pow10(8)), 2);
    }
  }

  return {
    lineNets,
    lineTotalOre,
    allowanceOre,
    netOre,
    vatOre,
    grossOre,
    lineTotal: formatScaledBigInt(lineTotalOre, 2),
    allowance: formatScaledBigInt(allowanceOre, 2),
    net: formatScaledBigInt(netOre, 2),
    vat: formatScaledBigInt(vatOre, 2),
    gross: formatScaledBigInt(grossOre, 2),
    vatNok,
    grossNok,
  };
}

/**
 * Pure domain helpers and exact BigInt øre arithmetic for quotes and order confirmations.
 *
 * Kept free of DOM and network calls so live totals, document-discount bucket
 * allocation, product-to-line conversion, status transitions, and filtering are
 * unit-tested directly under Vitest and agree with backend ``domain/tilbud/``
 * and ``domain/faktura/totals.py`` to the exact øre.
 */

import { normaliseAmount } from './amount';
import { formatDecimalInput, formatPriceInput } from './format';
import { isEnglish } from './i18n';
import { parseNorwegianAmount } from './number_parse';
import type {
  Product,
  QuoteKind,
  QuoteLinePayload,
  QuoteResponse,
  QuoteStatus,
  QuoteStatusAction,
  SalesTaxOption,
} from './api';
import { PRODUCT_UNITS } from './produkter';

export const QUOTE_KIND_LABELS: Readonly<Record<QuoteKind, string>> = {
  tilbud: 'Tilbud',
  ordrebekreftelse: 'Ordrebekreftelse',
};

export const QUOTE_STATUS_LABELS: Readonly<Record<QuoteStatus, string>> = {
  utkast: 'Utkast',
  sendt: 'Sendt',
  akseptert: 'Akseptert',
  avslatt: 'Avslått',
  utlopt: 'Utløpt',
  fakturert: 'Fakturert',
};

export interface EditableQuoteLine {
  product_id?: number | null;
  description: string;
  quantity: string;
  unit: string;
  unit_price: string;
  discount_percent: string;
  tax_code: string;
  income_account_number?: string | null;
}

export interface ComputedQuoteSubtotal {
  category: string;
  ratePercent: string;
  taxableAmount: string;
  taxAmount: string;
}

export interface ComputedQuoteTotals {
  lineNets: string[];
  lineTotal: string;
  allowanceTotal: string;
  netTotal: string;
  vatTotal: string;
  grossTotal: string;
  subtotals: ComputedQuoteSubtotal[];
}

export type DocumentDiscountMode = 'none' | 'percent' | 'amount';

const SCALE_4 = 10_000n;
const SCALE_6 = 1_000_000n;
const HUNDRED_PCT_SCALED = 1_000_000n; // 100.0000 % at scale 4
const LINE_DENOMINATOR = 100_000_000_000_000n; // 10^14: (10^6 * 10^4 * 10^4) / 10^2 = 10^12 * 100

/** Half-away-from-zero division matching Python's Decimal ROUND_HALF_UP for money. */
function roundHalfAwayFromZero(numerator: bigint, denominator: bigint): bigint {
  if (numerator === 0n) return 0n;
  const negative = numerator < 0n;
  const absNum = negative ? -numerator : numerator;
  const q = absNum / denominator;
  const r = absNum % denominator;
  const rounded = r * 2n >= denominator ? q + 1n : q;
  return negative ? -rounded : rounded;
}

/**
 * Parse an already-canonical dot-decimal string (from the API or `normaliseAmount`)
 * into a scaled BigInt without re-applying Norwegian thousands-dot grouping
 * (so 3-decimal strings like `"1.500"` or `"25.000"` are never multiplied by 1000).
 */
function parseCanonicalScaled(raw: string, decimals: number): bigint | null {
  const cleaned = parseNorwegianAmount(raw, {
    decimals,
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
    locale: 'en',
  });
  if (cleaned === null) return null;
  const negative = cleaned.startsWith('-');
  const unsigned = negative ? cleaned.slice(1) : cleaned;
  const [whole = '0', frac = ''] = unsigned.split('.');
  const padded = frac.padEnd(decimals, '0').slice(0, decimals);
  const scale = 10n ** BigInt(decimals);
  const value = BigInt(whole) * scale + BigInt(padded || '0');
  return negative ? -value : value;
}

/** Parse a user-typed Norwegian or English decimal string into a scaled BigInt, or null if invalid. */
function parseScaled(raw: string, decimals: number): bigint | null {
  const cleaned = normaliseAmount(raw, decimals);
  if (cleaned === null) return null;
  return parseCanonicalScaled(cleaned, decimals);
}

/** Format whole øre BigInt as a fixed 2-decimal API string (e.g. "1250.00"). */
export function oreToDecimalString(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const rest = abs % 100n;
  const sign = negative ? '-' : '';
  return `${sign}${whole.toString()}.${rest.toString().padStart(2, '0')}`;
}

function vatCategoryForCode(taxCode: string): string {
  if (taxCode === '3' || taxCode === '31' || taxCode === '32' || taxCode === '33') return 'S';
  if (taxCode === '5') return 'Z';
  if (taxCode === '52') return 'G';
  return 'E';
}

function defaultRatePercentForCode(taxCode: string): string {
  if (taxCode === '3') return '25';
  if (taxCode === '31') return '15';
  if (taxCode === '32') return '11.11';
  if (taxCode === '33') return '12';
  return '0';
}

/** Format a scale-4 percentage BigInt cleanly (e.g. 250000n -> "25", 111100n -> "11.11"). */
function formatRatePercent(scaled: bigint): string {
  const whole = scaled / SCALE_4;
  const frac = scaled % SCALE_4;
  if (frac === 0n) return whole.toString();
  const fracStr = frac.toString().padStart(4, '0').replace(/0+$/, '');
  return `${whole.toString()}.${fracStr}`;
}

/**
 * Largest-remainder allocation across positive bucket weights in exact BigInt øre,
 * mirroring ``allocate_amount`` in ``myntos/domain/faktura/totals.py``.
 */
function allocateOre(totalToAllocate: bigint, bases: readonly bigint[]): bigint[] {
  const n = bases.length;
  if (n === 0 || totalToAllocate <= 0n) return Array<bigint>(n).fill(0n);

  let positiveWeight = 0n;
  for (const basis of bases) {
    if (basis > 0n) positiveWeight += basis;
  }
  if (positiveWeight <= 0n) return Array<bigint>(n).fill(0n);

  const target = totalToAllocate < positiveWeight ? totalToAllocate : positiveWeight;
  const floors: bigint[] = [];
  const remainders: { rem: bigint; idx: number }[] = [];
  let allocated = 0n;

  for (let i = 0; i < n; i += 1) {
    const basis = bases[i] ?? 0n;
    if (basis <= 0n) {
      floors.push(0n);
      remainders.push({ rem: -1n, idx: i });
      continue;
    }
    const product = target * basis;
    let floored = product / positiveWeight;
    if (floored > basis) floored = basis;
    floors.push(floored);
    allocated += floored;
    remainders.push({ rem: product % positiveWeight, idx: i });
  }

  let remaining = target - allocated;
  if (remaining > 0n) {
    remainders.sort((a, b) => {
      if (a.rem > b.rem) return -1;
      if (a.rem < b.rem) return 1;
      return a.idx - b.idx;
    });
    for (const entry of remainders) {
      if (remaining <= 0n) break;
      const basis = bases[entry.idx] ?? 0n;
      const current = floors[entry.idx] ?? 0n;
      if (basis > 0n && current + 1n <= basis) {
        floors[entry.idx] = current + 1n;
        remaining -= 1n;
      }
    }
  }
  return floors;
}

/**
 * Compute live quote totals in exact BigInt øre matching backend VAT-bucket rounding.
 */
export function computeQuoteTotals(
  lines: readonly EditableQuoteLine[],
  taxOptions: readonly Pick<SalesTaxOption, 'tax_code' | 'rate_percent'>[],
  discountMode: DocumentDiscountMode = 'none',
  discountValue = '0',
): ComputedQuoteTotals {
  const rateByCode = new Map<string, bigint>();
  for (const opt of taxOptions) {
    const parsed = parseCanonicalScaled(opt.rate_percent, 4);
    if (parsed !== null && parsed >= 0n) {
      rateByCode.set(opt.tax_code, parsed);
    }
  }

  const lineNets: string[] = [];
  let lineTotalOre = 0n;

  const bucketMap = new Map<string, { category: string; rateScaled: bigint; basisOre: bigint }>();

  for (const line of lines) {
    const qty = parseScaled(line.quantity, 6);
    const price = parseScaled(line.unit_price, 4);
    const discPct = parseScaled(line.discount_percent || '0', 4);

    let netOre = 0n;
    if (
      qty !== null &&
      qty > 0n &&
      price !== null &&
      price >= 0n &&
      discPct !== null &&
      discPct >= 0n &&
      discPct <= HUNDRED_PCT_SCALED
    ) {
      const keepFactor = HUNDRED_PCT_SCALED - discPct;
      netOre = roundHalfAwayFromZero(qty * price * keepFactor, LINE_DENOMINATOR);
    }

    lineNets.push(oreToDecimalString(netOre));
    lineTotalOre += netOre;

    const category = vatCategoryForCode(line.tax_code);
    const rawRate =
      rateByCode.get(line.tax_code) ??
      parseCanonicalScaled(defaultRatePercentForCode(line.tax_code), 4) ??
      0n;
    const rateScaled = category === 'S' ? rawRate : 0n;
    const key = `${category}|${rateScaled.toString().padStart(10, '0')}`;
    const existing = bucketMap.get(key);
    if (existing) {
      existing.basisOre += netOre;
    } else {
      bucketMap.set(key, { category, rateScaled, basisOre: netOre });
    }
  }

  const orderedBuckets = Array.from(bucketMap.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([, bucket]) => bucket);

  const bases = orderedBuckets.map((b) => b.basisOre);
  let bucketAllowances: bigint[] = Array<bigint>(orderedBuckets.length).fill(0n);

  if (discountMode === 'percent') {
    const pctScaled = parseScaled(discountValue || '0', 4);
    if (pctScaled !== null && pctScaled > 0n && pctScaled <= HUNDRED_PCT_SCALED) {
      bucketAllowances = bases.map((basis) =>
        basis > 0n ? roundHalfAwayFromZero(basis * pctScaled, SCALE_6) : 0n,
      );
    }
  } else if (discountMode === 'amount') {
    const amtOre = parseScaled(discountValue || '0', 2);
    if (amtOre !== null && amtOre > 0n) {
      bucketAllowances = allocateOre(amtOre, bases);
    }
  }

  let allowanceTotalOre = 0n;
  let vatTotalOre = 0n;
  const subtotals: ComputedQuoteSubtotal[] = [];

  for (let i = 0; i < orderedBuckets.length; i += 1) {
    const bucket = orderedBuckets[i];
    if (!bucket) continue;
    const allowance = bucketAllowances[i] ?? 0n;
    const taxable = bucket.basisOre - allowance;
    const tax = roundHalfAwayFromZero(taxable * bucket.rateScaled, SCALE_6);
    allowanceTotalOre += allowance;
    vatTotalOre += tax;
    subtotals.push({
      category: bucket.category,
      ratePercent: formatRatePercent(bucket.rateScaled),
      taxableAmount: oreToDecimalString(taxable),
      taxAmount: oreToDecimalString(tax),
    });
  }

  const netTotalOre = lineTotalOre - allowanceTotalOre;
  const grossTotalOre = netTotalOre + vatTotalOre;

  return {
    lineNets,
    lineTotal: oreToDecimalString(lineTotalOre),
    allowanceTotal: oreToDecimalString(allowanceTotalOre),
    netTotal: oreToDecimalString(netTotalOre),
    vatTotal: oreToDecimalString(vatTotalOre),
    grossTotal: oreToDecimalString(grossTotalOre),
    subtotals,
  };
}

/** Add ``days`` calendar days to an ISO date string (`yyyy-mm-dd`) without timezone drift. */
export function addDaysIso(isoDateStr: string, days: number): string {
  const parts = isoDateStr.split('-').map(Number);
  const year = parts[0];
  const month = parts[1];
  const day = parts[2];
  if (
    year === undefined ||
    month === undefined ||
    day === undefined ||
    !Number.isFinite(year) ||
    !Number.isFinite(month) ||
    !Number.isFinite(day) ||
    !Number.isFinite(days)
  ) {
    return isoDateStr;
  }
  const dt = new Date(Date.UTC(year, month - 1, day + days));
  const y = dt.getUTCFullYear().toString().padStart(4, '0');
  const m = (dt.getUTCMonth() + 1).toString().padStart(2, '0');
  const d = dt.getUTCDate().toString().padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** Filter quote sales VAT options by whether the company is VAT-registered on the quote date. */
export function allowedQuoteTaxOptions(
  options: readonly SalesTaxOption[],
  vatRegistered: boolean,
): SalesTaxOption[] {
  if (vatRegistered) return [...options];
  const zeroOnly = options.filter((opt) => opt.tax_code === '0');
  return zeroOnly.length > 0 ? zeroOnly : [...options];
}

/** Format a quote VAT dropdown option with localized decimal rate and descriptive label. */
export function formatQuoteTaxOptionLabel(option: SalesTaxOption): string {
  const rateText = formatDecimalInput(option.rate_percent);
  const label = option.label.trim();
  if (!label) return `${option.tax_code}: ${rateText} %`;
  if (label.includes('%')) {
    const localized = isEnglish() ? label.replace(',', '.') : label.replace('.', ',');
    return `${option.tax_code}: ${localized}`;
  }
  return `${option.tax_code}: ${rateText} % – ${label}`;
}

/** Map AI prefill quote lines without silently forcing 25 % VAT when tax_code is unset/conflicting. */
export function mapTilbudPrefillLines(
  prefillLines: readonly {
    description: string;
    quantity: string;
    unit_code: string;
    unit_price: string;
    tax_code: string | null;
  }[],
  taxOptions: readonly SalesTaxOption[],
  vatRegistered: boolean,
): EditableQuoteLine[] {
  const allowed = allowedQuoteTaxOptions(taxOptions, vatRegistered);
  return prefillLines.map((line) => {
    const requested = (line.tax_code ?? '').trim();
    const matchedTax = requested ? allowed.find((opt) => opt.tax_code === requested) : undefined;
    const unit = PRODUCT_UNITS.find((u) => u.ece === line.unit_code)?.value ?? 'stk';
    return {
      product_id: null,
      description: line.description,
      quantity: formatDecimalInput(line.quantity),
      unit,
      unit_price: formatPriceInput(line.unit_price),
      discount_percent: '0',
      tax_code: matchedTax ? matchedTax.tax_code : '',
      income_account_number: matchedTax ? matchedTax.income_account : null,
    };
  });
}

/** Build an editable quote line prefilled from a registered product. */
export function productToQuoteLine(product: Product, vatRegistered = true): EditableQuoteLine {
  const description = product.description
    ? `${product.name} - ${product.description}`
    : product.name;
  return {
    product_id: product.id,
    description,
    quantity: '1',
    unit: product.unit || 'stk',
    unit_price: formatPriceInput(product.unit_price),
    discount_percent: '0',
    tax_code: vatRegistered ? product.tax_code : '0',
    income_account_number: product.sales_account_number,
  };
}

/** Normalise a document percentage discount (0..100 inclusive) in exact scaled BigInt, or null if invalid. */
export function parseDocumentDiscountPercent(raw: string): string | null {
  const cleaned = normaliseAmount(raw.trim() || '0', 4);
  if (cleaned === null || cleaned.startsWith('-')) return null;
  const scaled = parseCanonicalScaled(cleaned, 4);
  if (scaled === null || scaled < 0n || scaled > HUNDRED_PCT_SCALED) return null;
  return cleaned;
}

/** Normalise a non-negative document discount amount in NOK excl. VAT (2 decimals), or null if invalid. */
export function parseDocumentDiscountAmount(raw: string): string | null {
  const cleaned = normaliseAmount(raw.trim() || '0', 2);
  if (cleaned === null || cleaned.startsWith('-')) return null;
  const scaled = parseCanonicalScaled(cleaned, 2);
  if (scaled === null || scaled < 0n) return null;
  return cleaned;
}

/** Build an API line payload from an editable quote line, returning null if invalid. */
export function toQuoteLinePayload(line: EditableQuoteLine): QuoteLinePayload | null {
  const description = line.description.trim();
  const unit = line.unit.trim() || 'stk';
  const taxCode = line.tax_code.trim();
  const qty = normaliseAmount(line.quantity, 6);
  const price = normaliseAmount(line.unit_price, 4);
  const disc = normaliseAmount(line.discount_percent || '0', 4);
  if (!description || !taxCode || qty === null || price === null || disc === null) return null;
  if (qty.startsWith('-') || price.startsWith('-') || disc.startsWith('-')) {
    return null;
  }
  const qtyScaled = parseCanonicalScaled(qty, 6);
  const priceScaled = parseCanonicalScaled(price, 4);
  const discScaled = parseCanonicalScaled(disc, 4);
  if (
    qtyScaled === null ||
    qtyScaled <= 0n ||
    priceScaled === null ||
    priceScaled < 0n ||
    discScaled === null ||
    discScaled < 0n ||
    discScaled > HUNDRED_PCT_SCALED
  ) {
    return null;
  }
  return {
    product_id: line.product_id ?? null,
    description,
    quantity: qty,
    unit,
    unit_price: price,
    discount_percent: disc,
    tax_code: taxCode,
    income_account_number: line.income_account_number ?? null,
  };
}

/** Whether a quote can still be edited (refused by backend once accepted or invoiced). */
export function canEditQuote(quote: Pick<QuoteResponse, 'status'>): boolean {
  return quote.status !== 'fakturert' && quote.status !== 'akseptert';
}

/** Whether a quote can be deleted (drafts only). */
export function canDeleteQuote(quote: Pick<QuoteResponse, 'status'>): boolean {
  return quote.status === 'utkast';
}

/** Whether a quote can be converted to a draft sales invoice. */
export function canConvertQuote(quote: Pick<QuoteResponse, 'status' | 'lines'>): boolean {
  return quote.status !== 'fakturert' && quote.status !== 'avslatt' && quote.lines.length > 0;
}

/** Lifecycle action buttons available for a given quote. */
export function allowedStatusActions(quote: Pick<QuoteResponse, 'kind' | 'status'>): QuoteStatusAction[] {
  if (quote.status === 'fakturert') return [];
  if (quote.status === 'avslatt') return ['utkast'];
  const actions: QuoteStatusAction[] = [];
  if (quote.status === 'utkast') {
    actions.push('sendt');
  }
  if (quote.status === 'utlopt') {
    actions.push('utkast');
  }
  if (quote.status === 'utkast' || quote.status === 'sendt' || quote.status === 'utlopt') {
    actions.push('akseptert', 'avslatt');
  }
  if (quote.kind === 'tilbud') {
    actions.push('ordrebekreftelse');
  }
  return actions;
}

/** Filter quotes client-side by kind, status (treating expired open quotes as utlopt), and query. */
export function filterQuotes(
  quotes: readonly QuoteResponse[],
  filters: { kind?: QuoteKind | ''; status?: QuoteStatus | ''; query?: string },
): QuoteResponse[] {
  const needle = (filters.query ?? '').trim().toLowerCase();
  return quotes.filter((quote) => {
    if (filters.kind && quote.kind !== filters.kind) return false;
    if (filters.status) {
      if (filters.status === 'utlopt') {
        if (quote.status !== 'utlopt' && !quote.is_expired) return false;
      } else if (quote.status !== filters.status) {
        return false;
      }
    }
    if (!needle) return true;
    const haystack = [
      quote.quote_number,
      quote.buyer_name,
      quote.buyer_orgnr ?? '',
      quote.buyer_reference ?? '',
      quote.intro_text ?? '',
    ]
      .join(' ')
      .toLowerCase();
    return haystack.includes(needle);
  });
}

/**
 * Pure helpers for the products register, discounts, and recurring invoices.
 *
 * Kept free of DOM and network calls so formatting, filtering, unit mapping,
 * and invoice-line conversion can be unit-tested directly under Vitest.
 */

import { normaliseAmount } from './amount';
import type { InvoiceLanguage, LinePayload, Product, RecurringInterval } from './api';
import { parseNorwegianAmount } from './number_parse';

export interface ProductUnitOption {
  value: string;
  label: string;
  ece: string;
}

export const PRODUCT_UNITS: readonly ProductUnitOption[] = [
  { value: 'stk', label: 'stk (stykk)', ece: 'EA' },
  { value: 'time', label: 'time', ece: 'HUR' },
  { value: 'mnd', label: 'mnd (måned)', ece: 'MON' },
  { value: 'dag', label: 'dag', ece: 'DAY' },
  { value: 'uke', label: 'uke', ece: 'WEE' },
  { value: 'år', label: 'år', ece: 'ANN' },
  { value: 'km', label: 'km (kilometer)', ece: 'KMT' },
  { value: 'kg', label: 'kg', ece: 'KGM' },
  { value: 'liter', label: 'liter', ece: 'LTR' },
  { value: 'm', label: 'm (meter)', ece: 'MTR' },
  { value: 'm2', label: 'm2 (kvadratmeter)', ece: 'MTK' },
  { value: 'sett', label: 'sett', ece: 'SET' },
];

const UNIT_TO_ECE: Readonly<Record<string, string>> = {
  stk: 'EA',
  time: 'HUR',
  timer: 'HUR',
  dag: 'DAY',
  dager: 'DAY',
  uke: 'WEE',
  uker: 'WEE',
  mnd: 'MON',
  måned: 'MON',
  måneder: 'MON',
  aar: 'ANN',
  år: 'ANN',
  kg: 'KGM',
  tonn: 'TNE',
  l: 'LTR',
  liter: 'LTR',
  m: 'MTR',
  meter: 'MTR',
  m2: 'MTK',
  kvm: 'MTK',
  m3: 'MTQ',
  km: 'KMT',
  kilometer: 'KMT',
  sett: 'SET',
  par: 'PR',
};

export const INTERVAL_LABELS: Readonly<Record<RecurringInterval, string>> = {
  maanedlig: 'Månedlig',
  kvartalsvis: 'Kvartalsvis',
  halvaarlig: 'Halvårlig',
  aarlig: 'Årlig',
};

export const LANGUAGE_LABELS: Readonly<Record<InvoiceLanguage, string>> = {
  nb: 'Norsk (bokmål)',
  en: 'Engelsk (English)',
};

const ECE_TO_UNIT_NB: Readonly<Record<string, string>> = {
  EA: 'stk',
  C62: 'stk',
  H87: 'stk',
  NAR: 'stk',
  PCE: 'stk',
  XPP: 'stk',
  HUR: 'time',
  DAY: 'dag',
  WEE: 'uke',
  MON: 'måned',
  ANN: 'år',
  KGM: 'kg',
  TNE: 'tonn',
  LTR: 'liter',
  MTR: 'meter',
  MTK: 'm²',
  MTQ: 'm³',
  KMT: 'km',
  SET: 'sett',
  PR: 'par',
  MIN: 'min',
  SEC: 'sek',
  GRM: 'g',
  CMT: 'cm',
  MMT: 'mm',
  KWH: 'kWh',
  MWH: 'MWh',
  LS: 'sum',
};

/** Resolve a UN/ECE Rec 20 unit code to a human-readable Norwegian unit label. */
export function unitLabelForCode(code: string): string {
  const cleaned = code.trim();
  if (!cleaned) return '';
  return ECE_TO_UNIT_NB[cleaned.toUpperCase()] ?? cleaned;
}

/** Resolve a human-readable Norwegian product unit to its UN/ECE Rec 20 code. */
export function unitCodeForProductUnit(unit: string): string {
  const cleaned = unit.trim();
  if (!cleaned) return 'EA';
  const upper = cleaned.toUpperCase();
  if (PRODUCT_UNITS.some((u) => u.ece === upper)) return upper;
  return UNIT_TO_ECE[cleaned.toLowerCase()] ?? 'EA';
}

export interface ProductMargin {
  marginNok: number;
  marginPercent: number | null;
}

function parseApiScaledBigInt(raw: string, decimals: number): bigint | null {
  // API prices arrive as canonical dot-decimals (e.g. "1.500", "1250.00");
  // disable thousands-dot grouping so "1.500" is never multiplied by 1000.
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

function roundHalfAwayFromZero(numerator: bigint, denominator: bigint): bigint {
  if (numerator === 0n) return 0n;
  const negative = numerator < 0n;
  const absNum = negative ? -numerator : numerator;
  const q = absNum / denominator;
  const r = absNum % denominator;
  const rounded = r * 2n >= denominator ? q + 1n : q;
  return negative ? -rounded : rounded;
}

/** Compute gross margin (dekningsbidrag / dekningsgrad) in exact BigInt arithmetic without float drift or `-0`. */
export function productMargin(unitPrice: string, costPrice: string | null): ProductMargin | null {
  if (costPrice === null || costPrice.trim() === '') return null;
  const priceScaled = parseApiScaledBigInt(unitPrice, 4);
  const costScaled = parseApiScaledBigInt(costPrice, 4);
  if (priceScaled === null || costScaled === null) return null;
  const diffScaled = priceScaled - costScaled;
  const marginOre = roundHalfAwayFromZero(diffScaled, 100n);
  const rawNok = Number(marginOre) / 100;
  const marginNok = rawNok === 0 ? 0 : rawNok;
  let marginPercent: number | null = null;
  if (priceScaled > 0n) {
    const tenths = roundHalfAwayFromZero(diffScaled * 1000n, priceScaled);
    const rawPct = Number(tenths) / 10;
    marginPercent = rawPct === 0 ? 0 : rawPct;
  }
  return { marginNok, marginPercent };
}

/** Filter products by active state and case-insensitive substring on number, name, or description. */
export function filterProducts(
  products: readonly Product[],
  query: string,
  showInactive: boolean,
): Product[] {
  const needle = query.trim().toLowerCase();
  return products.filter((item) => {
    if (!showInactive && !item.active) return false;
    if (!needle) return true;
    const haystack = `${item.product_number} ${item.name} ${item.description ?? ''}`.toLowerCase();
    return haystack.includes(needle);
  });
}

/** Build an editable invoice line prefilled from a registered product. */
export function productToInvoiceLine(product: Product): LinePayload {
  const description = product.description
    ? `${product.name} - ${product.description}`
    : product.name;
  return {
    description,
    quantity: '1',
    unit_code: product.unit_code || unitCodeForProductUnit(product.unit),
    unit_price: product.unit_price,
    tax_code: product.tax_code,
    discount_percent: '0',
    income_account_number: product.sales_account_number,
  };
}

export interface RawInvoiceLine {
  description: string;
  quantity: string;
  unit_price: string;
  tax_code: string;
  unit_code: string;
  discount_percent: string;
  income_account_number: string | null;
}

export interface InvoiceLineParseError {
  index: number;
  field: 'quantity' | 'unit_price' | 'discount_percent';
  message: string;
}

export type ParsedInvoiceLines =
  | { ok: true; lines: LinePayload[] }
  | { ok: false; error: InvoiceLineParseError };

/**
 * Normalise user-typed Norwegian decimal strings on invoice lines before
 * sending them to the API.
 *
 * Blank descriptions are preserved so draft creation reaches the backend's
 * § 5-1 compliance review instead of failing Pydantic validation, while
 * unparseable numbers («abc», «1,2,3») are refused here with a clear message
 * instead of triggering an English RequestValidationError on /drift/.
 */
export function parseInvoiceLines(rows: readonly RawInvoiceLine[]): ParsedInvoiceLines {
  const lines: LinePayload[] = [];
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index]!;
    const lineNo = index + 1;

    const rawQuantity = row.quantity.trim();
    const quantity = rawQuantity === '' ? '1' : normaliseAmount(rawQuantity, 6);
    if (quantity === null) {
      return {
        ok: false,
        error: {
          index,
          field: 'quantity',
          message: `Linje ${lineNo}: antall må være et gyldig tall.`,
        },
      };
    }

    const rawPrice = row.unit_price.trim();
    const unitPrice = rawPrice === '' ? '0' : normaliseAmount(rawPrice, 4);
    if (unitPrice === null) {
      return {
        ok: false,
        error: {
          index,
          field: 'unit_price',
          message: `Linje ${lineNo}: pris må være et gyldig tall.`,
        },
      };
    }

    const rawDiscount = row.discount_percent.trim();
    const discountPercent = rawDiscount === '' ? '0' : normaliseAmount(rawDiscount, 4);
    if (discountPercent === null) {
      return {
        ok: false,
        error: {
          index,
          field: 'discount_percent',
          message: `Linje ${lineNo}: rabatt må være et gyldig tall.`,
        },
      };
    }

    lines.push({
      description: row.description.trim(),
      quantity,
      unit_price: unitPrice,
      tax_code: row.tax_code,
      unit_code: row.unit_code,
      discount_percent: discountPercent,
      income_account_number: row.income_account_number,
    });
  }
  return { ok: true, lines };
}

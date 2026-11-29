/**
 * Pure helpers for the products register, discounts, and recurring invoices.
 *
 * Kept free of DOM and network calls so formatting, filtering, unit mapping,
 * and invoice-line conversion can be unit-tested directly under Vitest.
 */

import type { InvoiceLanguage, LinePayload, Product, RecurringInterval } from './api';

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

/** Compute gross margin (dekningsbidrag / dekningsgrad) when cost price is known. */
export function productMargin(unitPrice: string, costPrice: string | null): ProductMargin | null {
  if (costPrice === null || costPrice.trim() === '') return null;
  const price = Number(unitPrice);
  const cost = Number(costPrice);
  if (!Number.isFinite(price) || !Number.isFinite(cost)) return null;
  const marginNok = Math.round((price - cost) * 100) / 100;
  const marginPercent = price > 0 ? Math.round(((price - cost) / price) * 1000) / 10 : null;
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

/** Format a document-level discount summary for display, or null when no discount applies. */
export function formatDocumentDiscount(
  percentStr: string | undefined,
  amountStr: string | undefined,
): string | null {
  const pct = Number(percentStr ?? '0');
  if (Number.isFinite(pct) && pct > 0) {
    const clean = String(pct).replace('.', ',');
    return `${clean} % fakturarabatt`;
  }
  const amt = Number(amountStr ?? '0');
  if (Number.isFinite(amt) && amt > 0) {
    const formatted = amt.toLocaleString('nb-NO', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    return `${formatted} kr fakturarabatt (eks. mva)`;
  }
  return null;
}

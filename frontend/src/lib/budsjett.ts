/**
 * Pure helpers for the /budsjett/ page: exact øre arithmetic, annual-to-monthly
 * splitting, variance formatting, and year navigation.
 *
 * Money stays in integer øre (BigInt) or backend decimal strings everywhere so
 * row totals, column totals, and 12-month splits never drift by an øre from
 * IEEE-754 floats.
 */

import { normaliseAmount } from './amount';
import type { BudgetRow, EligibleBudgetAccount, VarianceFigure } from './api';
import { kroner } from './format';

export const MONTH_SHORT_NB = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'Mai',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Okt',
  'Nov',
  'Des',
] as const;

export const MONTH_LONG_NB = [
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
] as const;

/** Parse a user-typed or backend decimal string into exact integer øre. */
export function toOre(raw: string): bigint | null {
  const norm = normaliseAmount(raw, 2);
  if (norm === null) return null;
  const negative = norm.startsWith('-');
  const unsigned = negative ? norm.slice(1) : norm;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const fracPadded = (fracPart + '00').slice(0, 2);
  const magnitude = BigInt(wholePart) * 100n + BigInt(fracPadded);
  return negative && magnitude !== 0n ? -magnitude : magnitude;
}

/** Format exact integer øre as a canonical 2-decimal API string (e.g. "1234.50"). */
export function fromOre(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const frac = abs % 100n;
  const fracStr = frac.toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${fracStr}`;
}

/**
 * Split an annual amount evenly across 12 months, matching the backend's
 * Decimal ROUND_HALF_UP rule and placing the exact remainder in December.
 */
export function splitAnnualDecimal(raw: string): string[] | null {
  const total = toOre(raw);
  if (total === null) return null;
  const abs = total < 0n ? -total : total;
  const monthlyAbs = (abs + 6n) / 12n;
  const monthly = total < 0n ? -monthlyAbs : monthlyAbs;
  const december = total - monthly * 11n;
  const out: string[] = [];
  const monthlyStr = fromOre(monthly);
  for (let i = 0; i < 11; i++) out.push(monthlyStr);
  out.push(fromOre(december));
  return out;
}

/** Exact sum of decimal strings. Invalid entries are ignored as 0. */
export function sumDecimals(values: readonly string[]): string {
  let total = 0n;
  for (const v of values) {
    const ore = toOre(v);
    if (ore !== null) total += ore;
  }
  return fromOre(total);
}

/** Exact difference `a - b` of two decimal strings. */
export function diffDecimals(a: string, b: string): string {
  const oa = toOre(a) ?? 0n;
  const ob = toOre(b) ?? 0n;
  return fromOre(oa - ob);
}

/** Format a variance amount with an explicit + or minus sign. */
export function formatSignedKroner(raw: string): string {
  const ore = toOre(raw);
  if (ore === null || ore === 0n) return kroner('0.00');
  if (ore > 0n) return `+${kroner(fromOre(ore))}`;
  return kroner(fromOre(ore));
}

/** Format a backend percentage string (e.g. "9.1" -> "+9,1 %"), or "-" if null. */
export function formatPercent(raw: string | null): string {
  if (raw === null || raw === '') return '-';
  const negative = raw.startsWith('-');
  const unsigned = negative ? raw.slice(1) : raw;
  const formatted = unsigned.replace('.', ',');
  if (unsigned === '0' || unsigned === '0.0' || unsigned === '0.00') return '0,0 %';
  return negative ? `−${formatted} %` : `+${formatted} %`;
}

/** Semantic colour tone for a variance figure. */
export function varianceTone(figure: VarianceFigure): 'ok' | 'warn' | 'neutral' {
  const ore = toOre(figure.avvik_kr);
  if (ore === null || ore === 0n) return 'neutral';
  return figure.gunstig ? 'ok' : 'warn';
}

/**
 * Format a decimal string for an editable Norwegian input cell.
 * Zero renders blank so dense 12-month grids stay scannable; whole kroner omit ",00".
 */
export function editableValue(raw: string): string {
  const ore = toOre(raw);
  if (ore === null || ore === 0n) return '';
  const canonical = fromOre(ore);
  if (canonical.endsWith('.00')) return canonical.slice(0, -3);
  return canonical.replace('.', ',');
}

/** Sorted descending list of candidate budget years (always includes prior, current, next). */
export function yearOptions(
  currentYear: number,
  budgetYears: readonly number[],
  financialYears: readonly number[],
): number[] {
  const years = new Set<number>([
    currentYear - 1,
    currentYear,
    currentYear + 1,
    ...budgetYears,
    ...financialYears,
  ]);
  return [...years].sort((a, b) => b - a);
}

export interface DraftBudgetRow {
  account_number: string;
  description: string;
  side: 'inntekt' | 'kostnad';
  group_key: string;
  group_label: string;
  maneder: string[];
}

/** Convert backend BudgetRow items into mutable 12-month draft rows for the editor. */
export function toDraftRows(rows: readonly BudgetRow[]): DraftBudgetRow[] {
  return rows.map((row) => ({
    account_number: row.account_number,
    description: row.description,
    side: row.side,
    group_key: row.group_key,
    group_label: row.group_label,
    maneder: row.maneder.length === 12 ? [...row.maneder] : Array<string>(12).fill('0.00'),
  }));
}

/** Create an empty 12-month draft row from an eligible P&L account. */
export function emptyDraftRow(account: EligibleBudgetAccount): DraftBudgetRow {
  return {
    account_number: account.account_number,
    description: account.description,
    side: account.side,
    group_key: account.group_key,
    group_label: account.group_label,
    maneder: Array<string>(12).fill('0.00'),
  };
}

export interface DraftTotals {
  monthlyInntekter: string[];
  monthlyKostnader: string[];
  monthlyResultat: string[];
  totalInntekter: string;
  totalKostnader: string;
  totalResultat: string;
}

/** Compute exact monthly and annual totals for the in-progress budget editor. */
export function computeDraftTotals(rows: readonly DraftBudgetRow[]): DraftTotals {
  const monthlyInntekter: string[] = [];
  const monthlyKostnader: string[] = [];
  const monthlyResultat: string[] = [];

  for (let m = 0; m < 12; m++) {
    let inc = 0n;
    let cost = 0n;
    for (const row of rows) {
      const ore = toOre(row.maneder[m] ?? '0') ?? 0n;
      if (row.side === 'inntekt') inc += ore;
      else cost += ore;
    }
    monthlyInntekter.push(fromOre(inc));
    monthlyKostnader.push(fromOre(cost));
    monthlyResultat.push(fromOre(inc - cost));
  }

  const totalInntekter = sumDecimals(monthlyInntekter);
  const totalKostnader = sumDecimals(monthlyKostnader);
  const totalResultat = diffDecimals(totalInntekter, totalKostnader);

  return {
    monthlyInntekter,
    monthlyKostnader,
    monthlyResultat,
    totalInntekter,
    totalKostnader,
    totalResultat,
  };
}

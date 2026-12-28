/**
 * Amounts on the Analyse page: as text, and as the change from a year earlier.
 *
 * Every figure comes from the backend. The one thing computed here is that
 * change, and it is computed exactly, on whole øre as BigInt, with the same
 * half-away-from-zero rounding as the backend's sentences, so «+12 %» under a
 * figure and «12 % mer» in the sentence beside it never disagree by a rounding.
 */

import type { AnalysisPeriod } from './api';
import { THIS_YEAR, tidyDates, wholeYear, yearOf } from './analyse_period';
import { isEnglish, t } from './i18n';

const NBSP = '\u00a0';
const MINUS = '\u2212';

/** A decimal string as a whole number of its last decimal; null for anything that is not one. */
function scaled(value: string, decimals: number): bigint | null {
  const match = /^\s*([+-])?(\d+)(?:\.(\d*))?\s*$/.exec(value);
  if (match === null) return null;
  const frac = (match[3] ?? '').padEnd(decimals + 1, '0');
  let size = BigInt(`${match[2] ?? '0'}${frac.slice(0, decimals)}`);
  // One decimal too many never comes from the ledger, but if it did it is
  // rounded half away from zero rather than cut, like everything else here.
  if ((frac[decimals] ?? '0') >= '5') size += 1n;
  return match[1] === '-' ? -size : size;
}

/** Øre as BigInt, from a decimal string; null for anything that is not one. */
export function toOre(value: string): bigint | null {
  return scaled(value, 2);
}

/** `numerator / denominator` rounded half away from zero, denominator above zero. */
function roundedDivision(numerator: bigint, denominator: bigint): bigint {
  const negative = numerator < 0n;
  const magnitude = negative ? -numerator : numerator;
  let quotient = magnitude / denominator;
  if ((magnitude % denominator) * 2n >= denominator) quotient += 1n;
  return negative ? -quotient : quotient;
}

function grouped(whole: bigint): string {
  const digits = (whole < 0n ? -whole : whole).toString();
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, isEnglish() ? ',' : NBSP);
}

/** A count, grouped: «1 200» / "1,200". */
export function countText(count: number): string {
  return grouped(BigInt(Math.max(0, Math.trunc(count))));
}

/** Whole kroner, for what is read at a glance: «4 210 kr» / "NOK 4,210". */
export function amountText(value: string): string {
  const ore = toOre(value);
  if (ore === null) return value;
  const whole = roundedDivision(ore, 100n);
  const sign = whole < 0n ? MINUS : '';
  return t(`${sign}${grouped(whole)}${NBSP}kr`, `${sign}NOK${NBSP}${grouped(whole)}`);
}

/** The same amount without its sign, for a sentence that says «i minus» itself. */
export function amountSize(value: string): string {
  return amountText(value.trim().replace(/^[+-]/, ''));
}

export function isZero(value: string): boolean {
  return (toOre(value) ?? 0n) === 0n;
}

/** Whether {@link amountText} would say «0 kr»: a rounding of some øre is not worth a row. */
export function showsAsNothing(value: string): boolean {
  const ore = toOre(value);
  return ore !== null && roundedDivision(ore, 100n) === 0n;
}

export function isNegative(value: string): boolean {
  return (toOre(value) ?? 0n) < 0n;
}

/** The change from `previous` in whole per cent, or null where a percentage means nothing. */
export function percentChange(current: string, previous: string): bigint | null {
  const now = toOre(current);
  const before = toOre(previous);
  if (now === null || before === null || before <= 0n) return null;
  return roundedDivision((now - before) * 100n, before);
}

/** Without its sign: «12 %» / "12%". */
export function percentText(percent: bigint): string {
  return t(`${grouped(percent)}${NBSP}%`, `${grouped(percent)}%`);
}

/** A share of the whole (`"0.1234"`) in whole per cent. A sliver says so rather than «0 %». */
export function shareText(share: string): string {
  const percent = toOre(share) ?? 0n;
  if (percent === 0n && /[1-9]/.test(share)) return t(`under 1${NBSP}%`, 'under 1%');
  return percent < 0n ? `${MINUS}${percentText(-percent)}` : percentText(percent);
}

/**
 * What a change is measured against, the way the backend's sentences name it:
 * «samme tid i fjor» for the year so far, the year itself for a whole calendar
 * year, «året før» for anything else.
 */
export function against(period: AnalysisPeriod, today: string): string {
  if (tidyDates(period.fra, period.til, today) === THIS_YEAR) {
    return t('samme tid i fjor', 'this time last year');
  }
  const year = yearOf(period.fra);
  const whole = wholeYear(year);
  if (whole.fra === period.fra && whole.til === period.til) return String(year - 1);
  return t('året før', 'the year before');
}

export type Figure = 'inntekter' | 'kostnader' | 'resultat';

/**
 * The line under a figure: «+12 % fra samme tid i fjor».
 *
 * Income and costs change in per cent, when the comparison had any; from
 * nothing, or from a negative amount, a percentage means nothing, so it is the
 * difference in kroner instead. The result is always in kroner, because it
 * crosses zero, and «+300 %» from a small loss to a small profit says the
 * opposite of what happened. A change that rounds to nothing says so in words.
 */
export function changeText(figure: Figure, current: string, previous: string, measured: string): string | null {
  const now = toOre(current);
  const before = toOre(previous);
  if (now === null || before === null) return null;
  const percent = figure === 'resultat' ? null : percentChange(current, previous);
  const change = percent ?? roundedDivision(now - before, 100n);
  if (change === 0n) return t(`Omtrent som ${measured}`, `About the same as ${measured}`);
  const sign = change > 0n ? '+' : MINUS;
  const size = change < 0n ? -change : change;
  const text = percent === null ? amountText(size.toString()) : percentText(size);
  return t(`${sign}${text} fra ${measured}`, `${sign}${text} from ${measured}`);
}

// --- Amounts a person types ----------------------------------------------------------

/**
 * A typed amount or quantity as the API's decimal string, or null when it is
 * not one. Takes both ways of writing: «1 250,50», «1.250,50», "1,250.50".
 */
export function decimalFrom(typed: string, decimals: number): string | null {
  const text = typed.replace(/[\s\u00a0]|kr\.?|NOK/gi, '').replace(MINUS, '-');
  const match = /^(-?)([\d.,]*?)(?:[.,](\d*))?$/.exec(text);
  if (match === null || !/\d/.test(text)) return null;
  const [, sign = '', before = '', after] = match;
  const grouped = before.replace(/[.,]/g, '');
  // «1.250» is one thousand and more, not a little over one.
  if (after !== undefined && after.length > decimals) {
    return after.length === 3 && decimals < 3 && grouped !== '' ? `${sign}${grouped}${after}` : null;
  }
  return `${sign}${grouped === '' ? '0' : grouped}${after === undefined || after === '' ? '' : `.${after}`}`;
}

/** Whether `quantity` at `price` each comes to `amount`, to the øre. Not when one of them is unknown. */
export function multipliesTo(quantity: string | null, price: string | null, amount: string): boolean {
  if (quantity === null || price === null) return false;
  const [count, each] = [scaled(quantity, 4), scaled(price, 4)];
  if (count === null || each === null) return false;
  // Four decimals times four is eight, and øre is two of them.
  return roundedDivision(count * each, 1_000_000n) === toOre(amount);
}

/** The sum of decimal strings, as one. */
export function sumOf(amounts: string[]): string {
  const ore = amounts.reduce((sum, amount) => sum + (toOre(amount) ?? 0n), 0n);
  const size = ore < 0n ? -ore : ore;
  return `${ore < 0n ? '-' : ''}${size / 100n}.${String(size % 100n).padStart(2, '0')}`;
}

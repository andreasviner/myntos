/**
 * String-level number and axis-tick formatters for the Myntos SVG chart kit.
 *
 * Every figure a person reads stays a decimal string from the backend, never
 * rounded or summed through IEEE-754 floats (CLAUDE.md rule 4). Only chosen
 * round grid ticks go through `Intl.NumberFormat`.
 */

import type { ChartUnit } from './api';
import { kroner } from './format';
import { isEnglish, t } from './i18n';

const MINUS = '−';
const NBSP = ' ';

export const NO_BOOKS = 'Ingen bilag';

/** What a chart with nothing in it says instead of drawing an empty ring or table. */
export const NOTHING_TO_SHOW = 'Ingen tall å vise for perioden.';

interface DecimalParts {
  negative: boolean;
  int: string;
  frac: string;
}

function parseDecimal(value: string): DecimalParts | null {
  const match = /^\s*([+-])?(\d*)(?:\.(\d*))?\s*$/.exec(value);
  if (match === null) return null;
  const int = (match[2] ?? '').replace(/^0+(?=\d)/, '');
  const frac = match[3] ?? '';
  if (int === '' && frac === '') return null;
  return { negative: match[1] === '-', int: int === '' ? '0' : int, frac };
}

/** «12 500», or "12,500" for someone who reads English. */
function groupDigits(digits: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, t(NBSP, ','));
}

function decimals(digits: string): string {
  return digits === '' ? '' : `${t(',', '.')}${digits}`;
}

/** Adds one to a string of digits, so rounding never goes through a float. */
function incrementDigits(digits: string): string {
  const out = digits.split('');
  for (let i = out.length - 1; i >= 0; i--) {
    if (out[i] !== '9') {
      out[i] = String(Number(out[i]) + 1);
      return out.join('');
    }
    out[i] = '0';
  }
  return `1${out.join('')}`;
}

/**
 * Fractions as percentages, one decimal at most, by moving the decimal point
 * in the string: `'0.125'` is «12,5 %». A list shares its decimals so a legend
 * reads «38,0 %» above «22,4 %» rather than mixing decimals.
 */
export function percentTexts(values: string[]): string[] {
  const parts = values.map((value) => {
    const parsed = parseDecimal(value);
    if (parsed === null) return null;
    const frac = parsed.frac.padEnd(3, '0');
    let whole = `${parsed.int}${frac.slice(0, 2)}`;
    let tenth = frac.slice(2, 3);
    if ((frac[3] ?? '0') >= '5') {
      const bumped = incrementDigits(`${whole}${tenth}`);
      whole = bumped.slice(0, -1);
      tenth = bumped.slice(-1);
    }
    whole = whole.replace(/^0+(?=\d)/, '');
    return { negative: parsed.negative, whole, tenth };
  });
  const tenths = parts.some((part) => part !== null && part.tenth !== '0');
  return parts.map((part, index) => {
    if (part === null) return values[index] ?? '';
    const zero = /^0*$/.test(part.whole) && part.tenth === '0';
    const sign = part.negative && !zero ? MINUS : '';
    return `${sign}${groupDigits(part.whole)}${decimals(tenths ? part.tenth : '')}${t(`${NBSP}%`, '%')}`;
  });
}

/** A count, grouped as it is read, without going through a float. */
function countText(value: string): string {
  const parsed = parseDecimal(value);
  if (parsed === null) return value;
  const frac = parsed.frac.replace(/0+$/, '');
  const zero = /^0*$/.test(parsed.int) && frac === '';
  return `${parsed.negative && !zero ? MINUS : ''}${groupDigits(parsed.int)}${decimals(frac)}`;
}

/**
 * Kroner rounded to whole kroner, half away from zero, on the string.
 * Drawn labels stay concise while the «Vis tallene» table keeps exact øre.
 */
function wholeKroner(value: string): string {
  const parsed = parseDecimal(value);
  if (parsed === null) return kroner(value);
  const int = (parsed.frac[0] ?? '0') >= '5' ? incrementDigits(parsed.int) : parsed.int;
  const zero = /^0*$/.test(int);
  const sign = parsed.negative && !zero ? MINUS : '';
  return t(`${sign}${groupDigits(int)}${NBSP}kr`, `${sign}NOK${NBSP}${groupDigits(int)}`);
}

/** One figure as a person reads it, in the chart's unit. */
export function valueText(unit: ChartUnit, value: string, whole = false): string {
  if (unit === 'kr') return whole ? wholeKroner(value) : kroner(value);
  if (unit === 'prosent') return percentTexts([value])[0] ?? value;
  return countText(value);
}

/** A column of figures: percentages share their decimals; kroner drop øre when `whole`. */
export function columnTexts(unit: ChartUnit, values: Array<string | null>, whole = false): Array<string | null> {
  if (unit !== 'prosent') return values.map((value) => (value === null ? null : valueText(unit, value, whole)));
  const present = values.filter((value): value is string => value !== null);
  const texts = percentTexts(present);
  let next = 0;
  return values.map((value) => (value === null ? null : (texts[next++] ?? value)));
}

// --- The value axis -----------------------------------------------------------------

function niceStep(rough: number, integer: boolean): number {
  const power = 10 ** Math.floor(Math.log10(rough));
  const fraction = rough / power;
  const steps = integer && power < 10 ? [1, 2, 5, 10] : [1, 2, 2.5, 5, 10];
  const multiple = steps.find((step) => fraction <= step + 1e-9) ?? 10;
  return integer ? Math.max(1, multiple * power) : multiple * power;
}

/** Strips float noise (`3 * 0.1`) and negative zero from a tick. */
function cleanTick(value: number): number {
  const clean = Number(value.toPrecision(12));
  return clean === 0 ? 0 : clean;
}

/**
 * Grid lines at 1, 2, 2,5 or 5 × 10ⁿ, about `count` intervals, always
 * including zero. Nothing but zeros gives the single tick 0.
 */
export function niceTicks(min: number, max: number, count = 5, integer = false): number[] {
  const lo = Math.min(0, min);
  const hi = Math.max(0, max);
  if (
    !Number.isFinite(lo) ||
    !Number.isFinite(hi) ||
    !(hi > lo) ||
    !Number.isFinite(hi - lo) ||
    !Number.isFinite(count) ||
    count <= 0
  ) {
    return [0];
  }
  const step = niceStep((hi - lo) / count, integer);
  if (!Number.isFinite(step) || step <= 0) return [0];
  const first = Math.floor(lo / step + 1e-9);
  const last = Math.ceil(hi / step - 1e-9);
  if (!Number.isFinite(first) || !Number.isFinite(last) || last - first > 100) return [0];
  const ticks: number[] = [];
  for (let i = first; i <= last; i++) ticks.push(cleanTick(i * step));
  return ticks;
}

const TICK_NB = new Intl.NumberFormat('nb-NO', { maximumFractionDigits: 2 });
const TICK_EN = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 });
const TICK_PERCENT_NB = new Intl.NumberFormat('nb-NO', { style: 'percent', maximumFractionDigits: 1 });
const TICK_PERCENT_EN = new Intl.NumberFormat('en-GB', { style: 'percent', maximumFractionDigits: 1 });

/**
 * Tick labels: «40 000», or «1,2 mill.» / "1.2M" for the whole axis once its largest
 * tick reaches a million, so one axis never mixes the two.
 */
export function tickTexts(ticks: number[], unit: ChartUnit): string[] {
  const largest = Math.max(0, ...ticks.map((tick) => Math.abs(tick)));
  const en = isEnglish();
  const tickFmt = en ? TICK_EN : TICK_NB;
  const pctFmt = en ? TICK_PERCENT_EN : TICK_PERCENT_NB;
  return ticks.map((tick) => {
    if (tick === 0) return '0';
    if (unit === 'prosent') return pctFmt.format(tick);
    if (largest >= 1e6) return en ? `${tickFmt.format(tick / 1e6)}M` : `${tickFmt.format(tick / 1e6)}${NBSP}mill.`;
    return tickFmt.format(tick);
  });
}

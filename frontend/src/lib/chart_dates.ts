/**
 * Months and dates as the charts (`charts.ts`) name them: short under the axis,
 * long in the table, the tooltips and the sentence a screen reader gets.
 *
 * Node's and the browsers' `Intl` disagree on the short months («jan» against
 * «jan.»), and the doc fixes the dotted form, so they are written out.
 */

import type { ChartAxis } from './api';
import { t } from './i18n';

const MONTHS_SHORT = [
  ['jan.', 'Jan'], ['feb.', 'Feb'], ['mars', 'Mar'], ['apr.', 'Apr'], ['mai', 'May'], ['juni', 'Jun'],
  ['juli', 'Jul'], ['aug.', 'Aug'], ['sep.', 'Sep'], ['okt.', 'Oct'], ['nov.', 'Nov'], ['des.', 'Dec'],
] as const;
const MONTHS_LONG = [
  ['januar', 'January'], ['februar', 'February'], ['mars', 'March'], ['april', 'April'],
  ['mai', 'May'], ['juni', 'June'], ['juli', 'July'], ['august', 'August'],
  ['september', 'September'], ['oktober', 'October'], ['november', 'November'], ['desember', 'December'],
] as const;

function monthName(names: typeof MONTHS_SHORT | typeof MONTHS_LONG, month: number): string {
  const [nb, en] = names[month] ?? ['', ''];
  return t(nb, en);
}

function dayAndMonth(day: number, names: typeof MONTHS_SHORT | typeof MONTHS_LONG, month: number): string {
  const name = monthName(names, month);
  return t(`${day}. ${name}`, `${day} ${name}`);
}

export function parseMonth(label: string): { year: string; month: number } | null {
  const match = /^(\d{4})-(\d{2})$/.exec(label);
  if (match === null) return null;
  const month = Number(match[2]) - 1;
  return month >= 0 && month < 12 ? { year: match[1] ?? '', month } : null;
}

/** `'2026-03'` as an axis label: «mars». A label that is not a month comes back as it is. */
export function monthShort(label: string): string {
  const parsed = parseMonth(label);
  return parsed === null ? label : monthName(MONTHS_SHORT, parsed.month);
}

/** `'2026-03'` as the table and the tooltips name it: «mars 2026». */
export function monthLong(label: string): string {
  const parsed = parseMonth(label);
  return parsed === null ? label : `${monthName(MONTHS_LONG, parsed.month)} ${parsed.year}`;
}

export function parseDate(label: string): { year: string; month: number; day: number } | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(label);
  if (match === null) return null;
  const yearStr = match[1] ?? '';
  const year = Number(yearStr);
  const month = Number(match[2]) - 1;
  const day = Number(match[3]);
  if (month < 0 || month >= 12 || day < 1 || day > 31) return null;
  const check = new Date(Date.UTC(year, month, day));
  if (
    check.getUTCFullYear() !== year ||
    check.getUTCMonth() !== month ||
    check.getUTCDate() !== day
  ) {
    return null;
  }
  return { year: yearStr, month, day };
}

/** `'2026-10-05'` as an axis label: «5. okt.». Non-dates come back unchanged. */
export function dateShort(label: string): string {
  const parsed = parseDate(label);
  return parsed === null ? label : dayAndMonth(parsed.day, MONTHS_SHORT, parsed.month);
}

/** `'2026-10-05'` as the table and the tooltips name it: «5. oktober 2026». */
export function dateLong(label: string): string {
  const parsed = parseDate(label);
  return parsed === null ? label : `${dayAndMonth(parsed.day, MONTHS_LONG, parsed.month)} ${parsed.year}`;
}

/** What the axis covers: «januar til mars 2026», or '' when it is not time. */
export function axisSpan(axis: ChartAxis): string {
  const first = axis.labels[0] ?? '';
  const last = axis.labels.at(-1) ?? '';
  if (first === '' || last === '') return '';
  const to = t('til', 'to');
  if (axis.kind === 'maned') {
    if (first === last) return monthLong(first);
    const a = parseMonth(first);
    const b = parseMonth(last);
    const from = a !== null && b !== null && a.year === b.year ? monthName(MONTHS_LONG, a.month) : monthLong(first);
    return `${from} ${to} ${monthLong(last)}`;
  }
  if (axis.kind === 'dato') {
    if (first === last) return dateLong(first);
    const a = parseDate(first);
    const b = parseDate(last);
    const from = a !== null && b !== null && a.year === b.year
      ? dayAndMonth(a.day, MONTHS_LONG, a.month)
      : dateLong(first);
    return `${from} ${to} ${dateLong(last)}`;
  }
  return '';
}

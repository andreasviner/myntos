/**
 * Which dates the Analyse page is about: the choices a person makes («Hittil i år»),
 * the dates they mean, how a sentence names them, and what the page remembers
 * between visits.
 */

import { monthLong } from './charts';
import { osloToday } from './format';
import { currentLocale, t } from './i18n';

export { osloToday };

/** A period as the address bar and the API have it. Both null: this year so far, or all time with `allTid`. */
export interface Dates {
  fra: string | null;
  til: string | null;
  allTid?: boolean;
}

export const THIS_YEAR: Dates = { fra: null, til: null };
export const ALL_TIME: Dates = { fra: null, til: null, allTid: true };

/**
 * What the person picked. `i-ar` and `i-fjor` are relative on purpose: a
 * choice of «I fjor» remembered in December still means last year in
 * January. `all-tid` spans the full booked history; `egne` is dates typed in,
 * or an older year from the list.
 */
export type PeriodChoice = 'i-ar' | 'i-fjor' | 'siste-12' | 'all-tid' | 'egne';

// --- Dates ---------------------------------------------------------------------------

function ymd(date: string): [number, number, number] {
  const [year, month, day] = date.split('-').map(Number);
  return [year ?? 0, month ?? 1, day ?? 1];
}

function iso(year: number, month: number, day: number): string {
  return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

function daysIn(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

/** Whether `value` is a date that exists, as `YYYY-MM-DD`. */
export function isDate(value: string | null): value is string {
  if (value === null || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const [year, month, day] = ymd(value);
  return year >= 1900 && month >= 1 && month <= 12 && day >= 1 && day <= daysIn(year, month);
}

/** The same date a year earlier, with 29 February as 28 February, as the backend does. */
export function yearEarlier(date: string): string {
  const [year, month, day] = ymd(date);
  return iso(year - 1, month, Math.min(day, daysIn(year - 1, month)));
}

function dayAfter(date: string): string {
  const [year, month, day] = ymd(date);
  if (day < daysIn(year, month)) return iso(year, month, day + 1);
  if (month < 12) return iso(year, month + 1, 1);
  return iso(year + 1, 1, 1);
}

export function yearOf(date: string): number {
  return ymd(date)[0];
}

/** A whole calendar year. */
export function wholeYear(year: number): Dates {
  return { fra: iso(year, 1, 1), til: iso(year, 12, 31) };
}

/** The dates a choice means today; `egne` has dates of its own. */
export function datesOf(choice: Exclude<PeriodChoice, 'egne'>, today: string): Dates {
  if (choice === 'i-ar') return THIS_YEAR;
  if (choice === 'all-tid') return ALL_TIME;
  if (choice === 'siste-12') return { fra: dayAfter(yearEarlier(today)), til: today };
  return wholeYear(yearOf(today) - 1);
}

/** The choice these dates are, so the right button is marked whoever set them. */
export function choiceOf(dates: Dates, today: string): PeriodChoice {
  if (dates.allTid === true && dates.fra === null && dates.til === null) return 'all-tid';
  const named = (['i-ar', 'i-fjor', 'siste-12'] as const).find((choice) => {
    const meant = datesOf(choice, today);
    return meant.fra === dates.fra && meant.til === dates.til;
  });
  return named ?? 'egne';
}

/** The dates without what goes without saying, so «Hittil i år» is the same however it was asked for. */
export function tidyDates(fra: string, til: string, today: string): Dates {
  return fra === iso(yearOf(today), 1, 1) && til === today ? THIS_YEAR : { fra, til };
}

/**
 * The dates in a link. One date alone means what it means to the search: from
 * it until today, or from New Year until it. Dates that cannot be are left out.
 */
export function linkDates(fra: string | null, til: string | null, today: string): Dates {
  const from = isDate(fra) ? fra : null;
  const to = isDate(til) ? til : null;
  if (from === null && to === null) return THIS_YEAR;
  const end = to ?? today;
  const start = from ?? iso(yearOf(end), 1, 1);
  return start > end ? THIS_YEAR : tidyDates(start, end, today);
}

/** The years before last year, newest first: the ones offered beside own dates. */
export function olderYears(years: number[], today: string): number[] {
  const lastYear = yearOf(today) - 1;
  return [...new Set(years)].filter((year) => year < lastYear).sort((a, b) => b - a);
}

/**
 * Whether a typed question names its own period. The page's period is sent
 * along unless it does, and the backend lets sent dates win. Reads the same
 * words as the backend; one too many only means «Hittil i år».
 */
export function namesPeriod(question: string): boolean {
  return /\b20\d\d\b|\b(?:i fjor|fjoråret|forrige år|i år|hittil|denne måneden|(?:forrige|sist) måned|siste året|siste år|last year|this year|year to date|this month|last month|past year|kvartal|quarter|q[1-4]|(?:siste|last|past) \d{1,2}|januar|february|februar|january|mars|march|april|mai|may|juni|june|juli|july|august|aug|september|sept|oktober|october|okt|november|nov|desember|december|des)(?![\wæøå])/i.test(
    question,
  );
}

// --- In words ------------------------------------------------------------------------

/** «5. oktober 2026» / "5 October 2026". */
export function dayText(date: string): string {
  const [year, month, day] = ymd(date);
  return new Intl.DateTimeFormat(currentLocale(), {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(Date.UTC(year, month - 1, day)));
}

/** «mars 2026» / "March 2026". */
export function monthText(month: string): string {
  const [year, at] = ymd(`${month}-01`);
  return t(
    monthLong(month),
    new Intl.DateTimeFormat('en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(
      new Date(Date.UTC(year, at - 1, 1)),
    ),
  );
}

/** The period as the end of a sentence: «hittil i år», «i 2025», «i mars 2026». */
export function periodPhrase(fra: string, til: string, today: string): string {
  const [year, month, day] = ymd(fra);
  const [lastYear, lastMonth, lastDay] = ymd(til);
  const ends = lastDay === daysIn(lastYear, lastMonth);
  if (tidyDates(fra, til, today) === THIS_YEAR) return t('hittil i år', 'so far this year');
  if (year === lastYear && day === 1 && ends) {
    if (month === 1 && lastMonth === 12) return t(`i ${year}`, `in ${year}`);
    if (month === lastMonth) return t(`i ${monthText(fra.slice(0, 7))}`, `in ${monthText(fra.slice(0, 7))}`);
    if (month % 3 === 1 && lastMonth === month + 2) {
      const quarter = (month + 2) / 3;
      return t(`i ${quarter}. kvartal ${year}`, `in Q${quarter} ${year}`);
    }
  }
  if (til === today && fra === datesOf('siste-12', today).fra) {
    return t('de siste 12 månedene', 'in the last 12 months');
  }
  return t(`fra ${dayText(fra)} til ${dayText(til)}`, `from ${dayText(fra)} to ${dayText(til)}`);
}

/** How the same dates a year earlier are named at the start of a sentence. */
export function yearBeforePhrase(fra: string, til: string, today: string): string {
  if (tidyDates(fra, til, today) === THIS_YEAR) {
    return t('På samme tid i fjor', 'At this time last year');
  }
  return t('Året før', 'The year before');
}

// --- What the page remembers --------------------------------------------------------

const STORAGE_PREFIX = 'myntos.analyse.';

/**
 * The period last chosen for this company, or «Hittil i år». Per company, because a
 * bookkeeper looking at last year for one client should not open the next one
 * on last year. Own dates are not remembered: they were for one question. A
 * convenience only: anything unreadable, a private window included, is «Hittil i år».
 */
export function rememberedPeriod(
  storage: Pick<Storage, 'getItem'> | null,
  companyId: number,
): Exclude<PeriodChoice, 'egne'> {
  try {
    const parsed: unknown = JSON.parse(storage?.getItem(`${STORAGE_PREFIX}${companyId}`) ?? 'null');
    const chosen = typeof parsed === 'object' && parsed !== null ? (parsed as { periode?: unknown }).periode : null;
    return chosen === 'siste-12' || chosen === 'i-fjor' || chosen === 'all-tid' ? chosen : 'i-ar';
  } catch {
    return 'i-ar';
  }
}

export function rememberPeriod(
  storage: Pick<Storage, 'setItem'> | null,
  companyId: number,
  choice: PeriodChoice,
): void {
  if (choice === 'egne') return;
  try {
    storage?.setItem(`${STORAGE_PREFIX}${companyId}`, JSON.stringify({ periode: choice }));
  } catch {
    // Full or blocked storage: the choice still holds until the page is left.
  }
}

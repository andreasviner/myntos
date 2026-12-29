/**
 * Official Norwegian public holidays (lov om helligdager og helligdagsfred).
 *
 * Mirrors `backend/src/myntos/core/holidays.py` so frontend suggested paydays
 * match the backend's `_default_payday` without an extra network round trip.
 *
 * Fixed holidays: 1 Jan, 1 May, 17 May, 25 Dec, 26 Dec.
 * Movable holidays (from Gregorian Easter Sunday via Meeus/Jones/Butcher):
 * Skjærtorsdag (-3), Langfredag (-2), 1. påskedag (0), 2. påskedag (+1),
 * Kristi himmelfartsdag (+39), 1. pinsedag (+49), 2. pinsedag (+50).
 */

function toIsoUtc(d: Date): string {
  const y = String(d.getUTCFullYear()).padStart(4, '0');
  const m = String(d.getUTCMonth() + 1).padStart(2, '0');
  const day = String(d.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function addDaysUtc(d: Date, days: number): Date {
  return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() + days));
}

/** Gregorian Easter Sunday (1. påskedag) for `year` as a UTC Date. */
export function easterSundayUtc(year: number): Date {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  return new Date(Date.UTC(year, month - 1, day));
}

const holidayCache = new Map<number, ReadonlySet<string>>();

/** Set of `YYYY-MM-DD` official Norwegian public holidays for `year`. */
export function norwegianPublicHolidays(year: number): ReadonlySet<string> {
  const cached = holidayCache.get(year);
  if (cached) return cached;
  const easter = easterSundayUtc(year);
  const days = new Set<string>([
    `${String(year).padStart(4, '0')}-01-01`,
    toIsoUtc(addDaysUtc(easter, -3)), // Skjærtorsdag
    toIsoUtc(addDaysUtc(easter, -2)), // Langfredag
    toIsoUtc(easter), // 1. påskedag
    toIsoUtc(addDaysUtc(easter, 1)), // 2. påskedag
    `${String(year).padStart(4, '0')}-05-01`,
    `${String(year).padStart(4, '0')}-05-17`,
    toIsoUtc(addDaysUtc(easter, 39)), // Kristi himmelfartsdag
    toIsoUtc(addDaysUtc(easter, 49)), // 1. pinsedag
    toIsoUtc(addDaysUtc(easter, 50)), // 2. pinsedag
    `${String(year).padStart(4, '0')}-12-25`,
    `${String(year).padStart(4, '0')}-12-26`,
  ]);
  holidayCache.set(year, days);
  return days;
}

function parseIsoUtc(iso: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) return null;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  if (y < 1583) return null;
  const dt = new Date(Date.UTC(y, mo - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() + 1 !== mo || dt.getUTCDate() !== d) {
    return null;
  }
  return dt;
}

export function isNorwegianBusinessDay(iso: string): boolean {
  const dt = parseIsoUtc(iso);
  if (!dt) return false;
  const wd = dt.getUTCDay(); // 0=Sun, 6=Sat
  if (wd === 0 || wd === 6) return false;
  return !norwegianPublicHolidays(dt.getUTCFullYear()).has(iso);
}

/** Return `iso` if it is a Norwegian business day, else the preceding one. */
export function previousNorwegianBusinessDay(iso: string): string {
  let dt = parseIsoUtc(iso);
  if (!dt) return '';
  for (let steps = 0; steps < 30; steps += 1) {
    const current = toIsoUtc(dt);
    if (isNorwegianBusinessDay(current)) return current;
    dt = addDaysUtc(dt, -1);
  }
  return '';
}

/** Return `iso` if it is a Norwegian business day, else the next one. */
export function nextNorwegianBusinessDay(iso: string): string {
  let dt = parseIsoUtc(iso);
  if (!dt) return '';
  for (let steps = 0; steps < 30; steps += 1) {
    const current = toIsoUtc(dt);
    if (isNorwegianBusinessDay(current)) return current;
    dt = addDaysUtc(dt, 1);
  }
  return '';
}

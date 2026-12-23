/**
 * Local calendar date & timestamp formatting helpers for `/betalinger/`.
 *
 * Never uses `Date#toISOString().slice(0, 10)` for user-facing local dates:
 * in Norway (UTC+1 / UTC+2), `toISOString()` shifts timestamps between 00:00
 * and 01:59 local time back to yesterday's UTC date.
 */

import { isoDate } from './format';

/** Format a `Date` as a local `YYYY-MM-DD` calendar date string. */
export function localIsoDate(date: Date): string {
  const yyyy = String(date.getFullYear()).padStart(4, '0');
  const mm = String(date.getMonth() + 1).padStart(2, '0');
  const dd = String(date.getDate()).padStart(2, '0');
  return `${yyyy}-${mm}-${dd}`;
}

/**
 * Format an ISO-8601 timestamp from a live bank balance or payment status in
 * the user's local timezone (`DD.MM.YYYY HH:MM`), using local calendar date
 * components for both the date and the clock so dates never show yesterday
 * just after midnight.
 */
export function formatLiveTimestamp(raw: string): string {
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return isoDate(raw.slice(0, 10));
  const datePart = isoDate(localIsoDate(parsed));
  const hh = String(parsed.getHours()).padStart(2, '0');
  const mm = String(parsed.getMinutes()).padStart(2, '0');
  return `${datePart} ${hh}:${mm}`;
}

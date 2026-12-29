/**
 * Pure formatting helpers for project profitability (/timer/).
 *
 * Kept free of DOM and network calls so formatting is directly verified under
 * Vitest. Employee timesheet helpers live in the standalone `timelister/` app.
 */

import type { ProjectBillingType } from './api_timelister';
import { currentLocale } from './i18n';

/** Parse a backend decimal string (e.g. "-7.50" or "-7.500") into exact integer hundredths. */
function toHundredths(value: string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const cleaned = value.trim().replace(',', '.');
  if (!/^-?\d+(?:\.\d+)?$/.test(cleaned)) return null;
  const negative = cleaned.startsWith('-');
  const unsigned = negative ? cleaned.slice(1) : cleaned;
  const [wholePart, rawFrac = ''] = unsigned.split('.');
  const trimmedFrac = rawFrac.replace(/0+$/, '');
  if (trimmedFrac.length > 2) return null;
  const cents = Number(wholePart) * 100 + Number(trimmedFrac.padEnd(2, '0'));
  if (!Number.isSafeInteger(cents)) return null;
  return negative && cents !== 0 ? -cents : cents;
}

/** Human-readable bokmål label for a ProjectBillingType value. */
export function billingTypeLabel(billingType: ProjectBillingType | string): string {
  return billingType === 'fastpris' ? 'Fastpris' : 'Timepris';
}

/** Format a gross margin percentage ("42,5 %") or en-dash when revenue is zero. */
export function formatMarginPercent(percent: string | null): string {
  if (percent === null) return '–';
  const hundredths = toHundredths(percent);
  if (hundredths === null) return `${percent} %`;
  // Exact half-up-away-from-zero rounding to tenths, normalizing -0.0 to 0.0.
  const absTenths = Math.floor((Math.abs(hundredths) + 5) / 10);
  const value = absTenths === 0 ? 0 : ((hundredths < 0 ? -1 : 1) * absTenths) / 10;
  const formatted = value.toLocaleString(currentLocale(), {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
  return `${formatted} %`;
}

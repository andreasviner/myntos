/**
 * Pure formatting helpers for project profitability (/timer/).
 *
 * Kept free of DOM and network calls so formatting is directly verified under
 * Vitest. Employee timesheet helpers live in the standalone `timelister/` app.
 */

import type { ProjectBillingType } from './api_timelister';

/** Parse a backend decimal string (e.g. "-7.50") into exact integer hundredths. */
function toHundredths(value: string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const cleaned = value.trim().replace(',', '.');
  if (!/^-?\d+(?:\.\d{1,2})?$/.test(cleaned)) return null;
  const negative = cleaned.startsWith('-');
  const unsigned = negative ? cleaned.slice(1) : cleaned;
  const [wholePart, fracPart = ''] = unsigned.split('.');
  const cents = Number(wholePart) * 100 + Number(fracPart.padEnd(2, '0'));
  return negative ? -cents : cents;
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
  const formatted = (hundredths / 100).toLocaleString('nb-NO', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
  return `${formatted} %`;
}

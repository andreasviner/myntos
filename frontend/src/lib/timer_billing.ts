/**
 * Pure period-preset, date-range filtering, and exact rational preview math
 * for the project billing preview modal on `/timer/` (issue #54).
 *
 * Uses BigInt integer-øre arithmetic mirroring `backend/src/myntos/domain/timer/billing.py`
 * and `duration.py` so live modal totals match the created draft invoice down to the øre.
 */

import type { RebillExpense, TimeEntry, TimeInvoiceGroupBy } from './api';
import { durationSecondsFromEntry, fromHundredths, toHundredths } from './timer';

export type BillingPeriodPreset = 'prev_month' | 'this_month' | 'all';

export interface BillingDateRange {
  dateFrom: string | null;
  dateTo: string | null;
}

export interface PartitionedEntries {
  inRange: TimeEntry[];
  outsideRange: TimeEntry[];
}

export interface BillingPreviewTotals {
  selectedEntryCount: number;
  totalEntryCount: number;
  excludedEntryCount: number;
  selectedDurationSeconds: number;
  hoursSubtotalNok: string;
  selectedExpenseCount: number;
  totalExpenseCount: number;
  expensesSubtotalNok: string;
  totalNetNok: string;
  estimatedLineCount: number;
  canSubmit: boolean;
}

function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

function resolveYearMonth(reference?: Date | string): { year: number; month: number } {
  if (typeof reference === 'string') {
    const m = /^(\d{4})-(\d{2})-\d{2}/.exec(reference.trim());
    if (m) {
      return { year: Number(m[1]), month: Number(m[2]) };
    }
  }
  const d = reference instanceof Date ? reference : new Date();
  return { year: d.getFullYear(), month: d.getMonth() + 1 };
}

function monthBounds(year: number, month: number): BillingDateRange {
  // Day 0 of month+1 (1-based) in UTC yields the exact last calendar day of
  // `month` across leap years without local-timezone DST midnight shifts.
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const yyyy = String(year).padStart(4, '0');
  const mm = pad2(month);
  return {
    dateFrom: `${yyyy}-${mm}-01`,
    dateTo: `${yyyy}-${mm}-${pad2(lastDay)}`,
  };
}

/** Compute calendar date bounds for the billing modal's quick-pick presets. */
export function computeBillingPeriodRange(
  preset: BillingPeriodPreset,
  referenceDate?: Date | string,
): BillingDateRange {
  if (preset === 'all') {
    return { dateFrom: null, dateTo: null };
  }
  const { year, month } = resolveYearMonth(referenceDate);
  if (preset === 'this_month') {
    return monthBounds(year, month);
  }
  const prevYear = month === 1 ? year - 1 : year;
  const prevMonth = month === 1 ? 12 : month - 1;
  return monthBounds(prevYear, prevMonth);
}

/** Identify which quick-pick preset matches the current date inputs, or `'custom'`. */
export function detectActivePreset(
  range: BillingDateRange,
  referenceDate?: Date | string,
): BillingPeriodPreset | 'custom' {
  const from = range.dateFrom?.trim() || null;
  const to = range.dateTo?.trim() || null;
  if (from === null && to === null) return 'all';
  const prev = computeBillingPeriodRange('prev_month', referenceDate);
  if (from === prev.dateFrom && to === prev.dateTo) return 'prev_month';
  const curr = computeBillingPeriodRange('this_month', referenceDate);
  if (from === curr.dateFrom && to === curr.dateTo) return 'this_month';
  return 'custom';
}

/** Check whether an ISO date (`YYYY-MM-DD`) falls within inclusive optional bounds. */
export function isEntryInDateRange(workedOn: string, range: BillingDateRange): boolean {
  const from = range.dateFrom?.trim() || null;
  const to = range.dateTo?.trim() || null;
  if (from && workedOn < from) return false;
  if (to && workedOn > to) return false;
  return true;
}

/** Sort entries chronologically (`worked_on`, then `id`) matching backend billing order. */
function compareEntriesChronological(a: TimeEntry, b: TimeEntry): number {
  if (a.worked_on !== b.worked_on) return a.worked_on < b.worked_on ? -1 : 1;
  return a.id - b.id;
}

/** Partition entries into those matching the chosen date range and those outside it. */
export function partitionEntriesByRange(
  entries: readonly TimeEntry[],
  range: BillingDateRange,
): PartitionedEntries {
  const sorted = [...entries].sort(compareEntriesChronological);
  const inRange: TimeEntry[] = [];
  const outsideRange: TimeEntry[] = [];
  for (const entry of sorted) {
    if (isEntryInDateRange(entry.worked_on, range)) {
      inRange.push(entry);
    } else {
      outsideRange.push(entry);
    }
  }
  return { inRange, outsideRange };
}

/**
 * Exact rational net amount `(seconds * rateOre / 3600)` rounded half-up to integer øre.
 * Matches `compute_amount_from_seconds` and `seconds_to_invoice_quantity * rate` on the backend.
 */
export function computeDurationAmountOre(durationSeconds: number, hourlyRateOre: number): number {
  if (durationSeconds <= 0 || hourlyRateOre <= 0) return 0;
  const num = BigInt(Math.round(durationSeconds)) * BigInt(Math.round(hourlyRateOre));
  const rounded = (num + 1800n) / 3600n;
  return Number(rounded);
}

/**
 * Compute live preview totals for the billing modal, respecting the chosen
 * `groupBy` mode (`aktivitet` sums duration per `(activity, hourly_rate)` group
 * before rounding to øre; `linje` sums each entry's exact amount).
 */
export function computeBillingPreview(params: {
  entries: readonly TimeEntry[];
  selectedEntryIds: ReadonlySet<number>;
  expenses: readonly RebillExpense[];
  selectedExpenseIds: ReadonlySet<number>;
  groupBy: TimeInvoiceGroupBy;
}): BillingPreviewTotals {
  const selectedEntries = params.entries.filter((e) => params.selectedEntryIds.has(e.id));
  const selectedExpenses = params.expenses.filter((x) => params.selectedExpenseIds.has(x.id));

  let selectedDurationSeconds = 0;
  let hoursOre = 0;
  let hourLineCount = 0;

  if (params.groupBy === 'aktivitet') {
    const grouped = new Map<string, { seconds: number; rateOre: number }>();
    for (const entry of selectedEntries) {
      const sec = durationSecondsFromEntry(entry);
      const rateOre = toHundredths(entry.hourly_rate) ?? 0;
      selectedDurationSeconds += sec;
      const key = `${entry.activity}\0${rateOre}`;
      const bucket = grouped.get(key);
      if (bucket) {
        bucket.seconds += sec;
      } else {
        grouped.set(key, { seconds: sec, rateOre });
      }
    }
    for (const bucket of grouped.values()) {
      hoursOre += computeDurationAmountOre(bucket.seconds, bucket.rateOre);
    }
    hourLineCount = grouped.size;
  } else {
    for (const entry of selectedEntries) {
      const sec = durationSecondsFromEntry(entry);
      const rateOre = toHundredths(entry.hourly_rate) ?? 0;
      selectedDurationSeconds += sec;
      hoursOre += computeDurationAmountOre(sec, rateOre);
    }
    hourLineCount = selectedEntries.length;
  }

  let expensesOre = 0;
  for (const exp of selectedExpenses) {
    expensesOre += toHundredths(exp.billable_amount) ?? 0;
  }

  const totalOre = hoursOre + expensesOre;

  return {
    selectedEntryCount: selectedEntries.length,
    totalEntryCount: params.entries.length,
    excludedEntryCount: params.entries.length - selectedEntries.length,
    selectedDurationSeconds,
    hoursSubtotalNok: fromHundredths(hoursOre),
    selectedExpenseCount: selectedExpenses.length,
    totalExpenseCount: params.expenses.length,
    expensesSubtotalNok: fromHundredths(expensesOre),
    totalNetNok: fromHundredths(totalOre),
    estimatedLineCount: hourLineCount + selectedExpenses.length,
    canSubmit: selectedEntries.length > 0 || selectedExpenses.length > 0,
  };
}

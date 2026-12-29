import { describe, expect, it } from 'vitest';
import type { RebillExpense, TimeEntry } from './api';
import {
  computeBillingPeriodRange,
  computeBillingPreview,
  computeDurationAmountOre,
  detectActivePreset,
  isEntryInDateRange,
  partitionEntriesByRange,
} from './timer_billing';

const makeEntry = (overrides: Partial<TimeEntry> = {}): TimeEntry => ({
  id: 1,
  company_id: 10,
  project_id: 1,
  project_code: 'P-001',
  project_name: 'Nettportal',
  user_id: 1,
  user_name: 'Kari',
  worked_on: '2026-12-15',
  hours: '1.33',
  duration_seconds: 4800,
  duration_minutes: 80,
  duration_display: '1 t 20 min',
  hourly_rate: '1200.00',
  amount: '1600.00',
  billable: true,
  activity: 'Utvikling',
  description: '',
  invoiced_document_id: null,
  invoiced_at: null,
  created_at: '2026-12-15T12:00:00Z',
  ...overrides,
});

const makeExpense = (overrides: Partial<RebillExpense> = {}): RebillExpense => ({
  id: 10,
  company_id: 10,
  project_id: 1,
  project_code: 'P-001',
  project_name: 'Nettportal',
  transaction_pk: 55,
  description: 'Flybillett Oslo–Bergen',
  cost_amount: '1000.00',
  markup_percent: '15.00',
  billable_amount: '1150.00',
  tax_code: '3',
  invoiced_document_id: null,
  invoiced_at: null,
  created_at: '2026-12-10T09:00:00Z',
  ...overrides,
});

describe('computeBillingPeriodRange', () => {
  it('handles January -> December previous year cleanly', () => {
    expect(computeBillingPeriodRange('prev_month', '2027-01-12')).toEqual({
      dateFrom: '2026-12-01',
      dateTo: '2026-12-31',
    });
    expect(computeBillingPeriodRange('this_month', '2027-01-12')).toEqual({
      dateFrom: '2027-01-01',
      dateTo: '2027-01-31',
    });
  });

  it('handles leap-year February, 30-day months, and DST transition months via UTC', () => {
    expect(computeBillingPeriodRange('prev_month', '2028-03-05')).toEqual({
      dateFrom: '2028-02-01',
      dateTo: '2028-02-29',
    });
    expect(computeBillingPeriodRange('prev_month', '2026-05-02')).toEqual({
      dateFrom: '2026-04-01',
      dateTo: '2026-04-30',
    });
    expect(computeBillingPeriodRange('this_month', '2026-03-29')).toEqual({
      dateFrom: '2026-03-01',
      dateTo: '2026-03-31',
    });
    expect(computeBillingPeriodRange('this_month', '2026-10-25')).toEqual({
      dateFrom: '2026-10-01',
      dateTo: '2026-10-31',
    });
  });

  it('clears bounds for "all"', () => {
    expect(computeBillingPeriodRange('all', '2027-01-12')).toEqual({
      dateFrom: null,
      dateTo: null,
    });
  });

  it('detects matching presets vs custom ranges', () => {
    expect(
      detectActivePreset({ dateFrom: '2026-12-01', dateTo: '2026-12-31' }, '2027-01-04'),
    ).toBe('prev_month');
    expect(
      detectActivePreset({ dateFrom: '2027-01-01', dateTo: '2027-01-31' }, '2027-01-04'),
    ).toBe('this_month');
    expect(detectActivePreset({ dateFrom: null, dateTo: null }, '2027-01-04')).toBe('all');
    expect(
      detectActivePreset({ dateFrom: '2026-12-10', dateTo: '2026-12-20' }, '2027-01-04'),
    ).toBe('custom');
  });
});

describe('partitionEntriesByRange', () => {
  it('separates December and January entries when "prev_month" is selected in January', () => {
    const dec1 = makeEntry({ id: 2, worked_on: '2026-12-20' });
    const dec2 = makeEntry({ id: 1, worked_on: '2026-12-05' });
    const jan1 = makeEntry({ id: 3, worked_on: '2027-01-03' });
    const range = computeBillingPeriodRange('prev_month', '2027-01-08');
    const result = partitionEntriesByRange([dec1, jan1, dec2], range);
    expect(result.inRange.map((e) => e.id)).toEqual([1, 2]);
    expect(result.outsideRange.map((e) => e.id)).toEqual([3]);
    expect(isEntryInDateRange('2026-12-31', range)).toBe(true);
    expect(isEntryInDateRange('2027-01-01', range)).toBe(false);
  });
});

describe('computeBillingPreview', () => {
  it('computes exact rational amounts for three 1:20 entries (4 t 00 min) plus outlay', () => {
    expect(computeDurationAmountOre(4800, 120000)).toBe(160000);
    const entries = [
      makeEntry({ id: 1, duration_seconds: 4800, hourly_rate: '1200.00' }),
      makeEntry({ id: 2, duration_seconds: 4800, hourly_rate: '1200.00' }),
      makeEntry({ id: 3, duration_seconds: 4800, hourly_rate: '1200.00' }),
    ];
    const expenses = [makeExpense({ id: 10, billable_amount: '1150.00' })];

    const grouped = computeBillingPreview({
      entries,
      selectedEntryIds: new Set([1, 2, 3]),
      expenses,
      selectedExpenseIds: new Set([10]),
      groupBy: 'aktivitet',
    });
    expect(grouped).toEqual({
      selectedEntryCount: 3,
      totalEntryCount: 3,
      excludedEntryCount: 0,
      selectedDurationSeconds: 14400,
      hoursSubtotalNok: '4800.00',
      selectedExpenseCount: 1,
      totalExpenseCount: 1,
      expensesSubtotalNok: '1150.00',
      totalNetNok: '5950.00',
      estimatedLineCount: 2,
      canSubmit: true,
    });
  });

  it('matches grouped vs per-line rounding for non-terminating 1:20 @ 1000 kr/t', () => {
    const entries = [
      makeEntry({ id: 1, duration_seconds: 4800, hourly_rate: '1000.00', amount: '1333.33' }),
      makeEntry({ id: 2, duration_seconds: 4800, hourly_rate: '1000.00', amount: '1333.33' }),
      makeEntry({ id: 3, duration_seconds: 4800, hourly_rate: '1000.00', amount: '1333.33' }),
    ];
    const grouped = computeBillingPreview({
      entries,
      selectedEntryIds: new Set([1, 2, 3]),
      expenses: [],
      selectedExpenseIds: new Set(),
      groupBy: 'aktivitet',
    });
    const perLine = computeBillingPreview({
      entries,
      selectedEntryIds: new Set([1, 2, 3]),
      expenses: [],
      selectedExpenseIds: new Set(),
      groupBy: 'linje',
    });
    // Grouped sums 14400 s = 4 h -> 4000.00 kr; per-line sums 3 * 1333.33 = 3999.99 kr.
    expect(grouped.hoursSubtotalNok).toBe('4000.00');
    expect(grouped.estimatedLineCount).toBe(1);
    expect(perLine.hoursSubtotalNok).toBe('3999.99');
    expect(perLine.estimatedLineCount).toBe(3);
  });

  it('allows expenses-only billing and disables submit when 0 items selected', () => {
    const entries = [makeEntry({ id: 1 })];
    const expenses = [makeExpense({ id: 10, billable_amount: '500.00' })];

    const expenseOnly = computeBillingPreview({
      entries,
      selectedEntryIds: new Set(),
      expenses,
      selectedExpenseIds: new Set([10]),
      groupBy: 'aktivitet',
    });
    expect(expenseOnly.canSubmit).toBe(true);
    expect(expenseOnly.totalNetNok).toBe('500.00');
    expect(expenseOnly.excludedEntryCount).toBe(1);

    const empty = computeBillingPreview({
      entries,
      selectedEntryIds: new Set(),
      expenses,
      selectedExpenseIds: new Set(),
      groupBy: 'aktivitet',
    });
    expect(empty.canSubmit).toBe(false);
    expect(empty.totalNetNok).toBe('0.00');
  });
});

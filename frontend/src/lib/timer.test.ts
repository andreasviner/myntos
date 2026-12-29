import { describe, expect, it } from 'vitest';
import type { TimeEntry, TimeProject } from './api';
import {
  budgetProgress,
  computeRebillPreview,
  filterProjects,
  filterTimeEntries,
  formatDuration,
  formatEntryDuration,
  formatHours,
  parseDurationInput,
  summarizePortfolio,
} from './timer';

const sampleProject = (overrides: Partial<TimeProject> = {}): TimeProject => ({
  id: 1,
  company_id: 10,
  code: 'P-001',
  name: 'Nettportal',
  party_id: 2,
  party_name: 'Fjordbygg AS',
  dimension_value_id: null,
  dimension_label: null,
  default_hourly_rate: '1250.00',
  default_tax_code: '3',
  budget_hours: '20.00',
  active: true,
  created_at: '2026-11-01T10:00:00Z',
  summary: {
    total_hours: '10.00',
    billable_hours: '8.00',
    unbilled_hours: '5.50',
    billed_hours: '2.50',
    unbilled_hours_amount: '6875.00',
    unbilled_expenses_total: '1150.00',
    unbilled_amount: '8025.00',
    budget_hours_remaining: '10.00',
    unbilled_entry_count: 2,
    unbilled_expense_count: 1,
    total_duration_seconds: 36000,
    total_duration_display: '10 t 00 min',
    billable_duration_seconds: 28800,
    unbilled_duration_seconds: 19800,
    billed_duration_seconds: 9000,
  },
  ...overrides,
});

const sampleEntry = (overrides: Partial<TimeEntry> = {}): TimeEntry => ({
  id: 1,
  company_id: 10,
  project_id: 1,
  project_code: 'P-001',
  project_name: 'Nettportal',
  user_id: 1,
  user_name: 'Kari',
  worked_on: '2026-11-10',
  hours: '3.50',
  duration_seconds: 12600,
  duration_minutes: 210,
  duration_display: '3 t 30 min',
  hourly_rate: '1250.00',
  amount: '4375.00',
  billable: true,
  activity: 'Utvikling',
  description: 'API',
  invoiced_document_id: null,
  invoiced_at: null,
  created_at: '2026-11-10T12:00:00Z',
  ...overrides,
});

describe('parseDurationInput', () => {
  it('parses H:MM and HH:MM inputs into exact minutes and seconds', () => {
    expect(parseDurationInput('1:20', 'nb')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 80,
      durationSeconds: 4800,
      display: '1 t 20 min',
    });
    expect(parseDurationInput('0:45', 'en')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 45,
      durationSeconds: 2700,
      display: '0 h 45 min',
    });
    expect(parseDurationInput('7:30', 'nb')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 450,
      durationSeconds: 27000,
      display: '7 t 30 min',
    });
    expect(parseDurationInput('24:00', 'nb')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 1440,
      durationSeconds: 86400,
      display: '24 t 00 min',
    });
  });

  it('parses decimal hours with comma or dot', () => {
    expect(parseDurationInput('7,5', 'nb')).toEqual({
      ok: true,
      kind: 'decimal',
      hours: '7.50',
      durationSeconds: 27000,
      display: '7 t 30 min',
    });
    expect(parseDurationInput('1.25', 'en')).toEqual({
      ok: true,
      kind: 'decimal',
      hours: '1.25',
      durationSeconds: 4500,
      display: '1 h 15 min',
    });
    expect(parseDurationInput('1,33', 'nb')).toEqual({
      ok: true,
      kind: 'decimal',
      hours: '1.33',
      durationSeconds: 4788,
      display: '1,33 t',
    });
  });

  it('rejects invalid HH:MM and out-of-range or over-precise decimals', () => {
    expect(parseDurationInput('')).toEqual({ ok: false, reason: 'empty' });
    expect(parseDurationInput('1:60')).toEqual({ ok: false, reason: 'minutes_range' });
    expect(parseDurationInput('0:00')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('24:01')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('-1:00')).toEqual({ ok: false, reason: 'format' });
    expect(parseDurationInput('1:5')).toEqual({ ok: false, reason: 'format' });
    expect(parseDurationInput('0')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('-2.5')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('24.01')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('1.333')).toEqual({ ok: false, reason: 'too_many_decimals' });
    expect(parseDurationInput('abc')).toEqual({ ok: false, reason: 'format' });
  });
});

describe('formatDuration', () => {
  it('formats whole-minute durations in Norwegian and English', () => {
    expect(formatDuration(0, 'nb')).toBe('0 t 00 min');
    expect(formatDuration(0, 'en')).toBe('0 h 00 min');
    expect(formatDuration(4800, 'nb')).toBe('1 t 20 min');
    expect(formatDuration(4800, 'en')).toBe('1 h 20 min');
    expect(formatDuration(14400, 'nb')).toBe('4 t 00 min');
    expect(formatDuration(14400, 'en')).toBe('4 h 00 min');
  });

  it('falls back to clean 2-decimal hours when seconds are not whole minutes', () => {
    expect(formatDuration(4788, 'nb')).toBe('1,33 t');
    expect(formatDuration(4788, 'en')).toBe('1.33 h');
    expect(formatDuration(10, 'nb')).toBe('0,01 t');
  });

  it('formats TimeEntry using duration_seconds with hours fallback', () => {
    expect(formatEntryDuration(sampleEntry({ hours: '1.33', duration_seconds: 4800 }), 'nb')).toBe(
      '1 t 20 min',
    );
    expect(
      formatEntryDuration({ hours: '1.50', duration_seconds: undefined }, 'en'),
    ).toBe('1 h 30 min');
  });
});

describe('budgetProgress', () => {
  it('computes percentage and remaining hours within budget', () => {
    const progress = budgetProgress('15.00', '20.00');
    expect(progress).toEqual({
      percent: 75,
      clampedPercent: 75,
      overBudget: false,
      remaining: 5,
    });
  });

  it('uses exact seconds when provided so three 1:20 entries equal 100 % of a 4-hour budget', () => {
    const progress = budgetProgress('3.99', '4.00', 14400);
    expect(progress).toEqual({
      percent: 100,
      clampedPercent: 100,
      overBudget: false,
      remaining: 0,
    });
  });

  it('clamps bar width at 100 % and flags overBudget when exceeded', () => {
    const progress = budgetProgress('25.00', '20.00');
    expect(progress).toEqual({
      percent: 125,
      clampedPercent: 100,
      overBudget: true,
      remaining: -5,
    });
  });

  it('returns null when project has no hour budget and avoids -0 remaining hours', () => {
    expect(budgetProgress('10.00', null)).toBeNull();
    const tinyOver = budgetProgress('1.00', '1.00', 3601);
    expect(tinyOver?.overBudget).toBe(true);
    expect(Object.is(tinyOver?.remaining, 0)).toBe(true);
  });
});

describe('computeRebillPreview', () => {
  it('computes exact billable amount with percentage markup and Norwegian number formats', () => {
    expect(computeRebillPreview('1000.00', '15.00')).toBe('1150.00');
    expect(computeRebillPreview('800.00', '0')).toBe('800.00');
    expect(computeRebillPreview('333.33', '10.00')).toBe('366.66');
    expect(computeRebillPreview('1 000,50', '10,5')).toBe('1105.55');
    expect(computeRebillPreview('10.000,00', '15')).toBe('11500.00');
    // 1.00 * 1.005 = 1.005 -> half-up = 1.01 (float 100 * 1.005 = 100.49999999999999)
    expect(computeRebillPreview('1.00', '0.5')).toBe('1.01');
  });

  it('rejects non-positive cost, negative markup, and 3-decimal thousands-dot markup', () => {
    expect(computeRebillPreview('0', '10')).toBeNull();
    expect(computeRebillPreview('500', '-5')).toBeNull();
    expect(computeRebillPreview('abc', '10')).toBeNull();
    expect(computeRebillPreview('1000', '1.500')).toBeNull();
  });
});

describe('formatHours', () => {
  it('formats decimal hours in Norwegian style, handling trailing zeros and -0.00', () => {
    expect(formatHours('7.50')).toBe('7,50 t');
    expect(formatHours('7.5000')).toBe('7,50 t');
    expect(formatHours('-0.00')).toBe('0,00 t');
  });
});

describe('filterProjects and filterTimeEntries', () => {
  it('hides inactive projects unless showInactive is true and matches code/name/customer', () => {
    const active = sampleProject({ id: 1, code: 'P-001', name: 'Portal', party_name: 'Fjord AS' });
    const inactive = sampleProject({ id: 2, code: 'P-002', name: 'Arkiv', active: false });
    expect(filterProjects([active, inactive], '', false).map((p) => p.id)).toEqual([1]);
    expect(filterProjects([active, inactive], '', true).map((p) => p.id)).toEqual([1, 2]);
    expect(filterProjects([active, inactive], 'fjord', false).map((p) => p.id)).toEqual([1]);
  });

  it('filters entries by project and unbilled status', () => {
    const e1 = sampleEntry({ id: 1, project_id: 1, invoiced_document_id: null });
    const e2 = sampleEntry({ id: 2, project_id: 1, invoiced_document_id: 42 });
    const e3 = sampleEntry({ id: 3, project_id: 2, invoiced_document_id: null });
    expect(
      filterTimeEntries([e1, e2, e3], { projectId: 1, unbilledOnly: true }).map((e) => e.id),
    ).toEqual([1]);
  });
});

describe('summarizePortfolio', () => {
  it('aggregates exact totals and exact duration seconds across multiple projects', () => {
    const totals = summarizePortfolio([
      sampleProject({ id: 1, active: true }),
      sampleProject({
        id: 2,
        active: false,
        summary: {
          total_hours: '4.00',
          billable_hours: '4.00',
          unbilled_hours: '2.25',
          billed_hours: '1.75',
          unbilled_hours_amount: '2250.00',
          unbilled_expenses_total: '0.00',
          unbilled_amount: '2250.00',
          budget_hours_remaining: null,
          unbilled_entry_count: 1,
          unbilled_expense_count: 0,
          total_duration_seconds: 14400,
          unbilled_duration_seconds: 8100,
          billed_duration_seconds: 6300,
        },
      }),
    ]);
    expect(totals).toEqual({
      activeProjects: 1,
      unbilledHours: '7.75',
      unbilledDurationSeconds: 27900,
      unbilledAmount: '10275.00',
      billedHours: '4.25',
      billedDurationSeconds: 15300,
    });
    expect(formatDuration(totals.unbilledDurationSeconds, 'nb')).toBe('7 t 45 min');
    expect(formatDuration(totals.billedDurationSeconds, 'nb')).toBe('4 t 15 min');
  });

  it('accumulates three 1:20 entries to exactly 4 t 00 min', () => {
    const proj = sampleProject({
      summary: {
        total_hours: '4.00',
        billable_hours: '4.00',
        unbilled_hours: '4.00',
        billed_hours: '0.00',
        unbilled_hours_amount: '4800.00',
        unbilled_expenses_total: '0.00',
        unbilled_amount: '4800.00',
        budget_hours_remaining: '16.00',
        unbilled_entry_count: 3,
        unbilled_expense_count: 0,
        total_duration_seconds: 14400,
        total_duration_display: '4 t 00 min',
        billable_duration_seconds: 14400,
        unbilled_duration_seconds: 14400,
        billed_duration_seconds: 0,
      },
    });
    const kpis = summarizePortfolio([proj]);
    expect(formatDuration(kpis.unbilledDurationSeconds, 'nb')).toBe('4 t 00 min');
  });
});

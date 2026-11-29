import { describe, expect, it } from 'vitest';
import type { TimeEntry, TimeProject } from './api';
import {
  budgetProgress,
  computeRebillPreview,
  filterProjects,
  filterTimeEntries,
  formatHours,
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

  it('clamps bar width at 100 % and flags overBudget when exceeded', () => {
    const progress = budgetProgress('25.00', '20.00');
    expect(progress).toEqual({
      percent: 125,
      clampedPercent: 100,
      overBudget: true,
      remaining: -5,
    });
  });

  it('returns null when project has no hour budget', () => {
    expect(budgetProgress('10.00', null)).toBeNull();
  });
});

describe('computeRebillPreview', () => {
  it('computes exact billable amount with percentage markup', () => {
    expect(computeRebillPreview('1000.00', '15.00')).toBe('1150.00');
    expect(computeRebillPreview('800.00', '0')).toBe('800.00');
    expect(computeRebillPreview('333.33', '10.00')).toBe('366.66');
  });

  it('rejects non-positive cost or negative markup', () => {
    expect(computeRebillPreview('0', '10')).toBeNull();
    expect(computeRebillPreview('500', '-5')).toBeNull();
  });
});

describe('formatHours', () => {
  it('formats decimal hours in Norwegian style', () => {
    expect(formatHours('7.50')).toBe('7,50 t');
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
  it('aggregates exact totals across multiple projects', () => {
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
        },
      }),
    ]);
    expect(totals).toEqual({
      activeProjects: 1,
      unbilledHours: '7.75',
      unbilledAmount: '10275.00',
      billedHours: '4.25',
    });
  });
});

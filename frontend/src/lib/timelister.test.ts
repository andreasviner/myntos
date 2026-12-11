import { describe, expect, it } from 'vitest';

import type { ProjectProfitability, WeeklyDaySummary } from './api_timelister';
import {
  billingTypeLabel,
  buildWeeklyMatrix,
  entryKindLabel,
  formatElapsed,
  formatMarginPercent,
  formatSignedHours,
  shiftWeekIso,
  summarizeProfitabilityPortfolio,
  timesheetStatusLabel,
  timesheetStatusTone,
  weekdayShortLabel,
} from './timelister';

describe('timelister pure helpers', () => {
  it('formats elapsed stopwatch durations cleanly and clamps negative deltas', () => {
    const start = '2026-05-04T08:00:00Z';
    const after = Date.parse('2026-05-04T09:15:07Z');
    expect(formatElapsed(start, after)).toBe('01:15:07');
    expect(formatElapsed(start, Date.parse('2026-05-04T07:59:00Z'))).toBe('00:00:00');
    expect(formatElapsed('not-a-date', after)).toBe('00:00:00');
  });

  it('formats labels, tones, signed hours, and margin percentages in Norwegian bokmål', () => {
    expect(weekdayShortLabel(0)).toBe('Man');
    expect(weekdayShortLabel(6)).toBe('Søn');
    expect(entryKindLabel('overtid_50')).toBe('Overtid 50 %');
    expect(entryKindLabel('avspasering')).toBe('Avspasering');
    expect(timesheetStatusLabel('overfort_lonn')).toBe('Overført til lønn');
    expect(timesheetStatusTone('avvist')).toBe('danger');
    expect(timesheetStatusTone('godkjent')).toBe('ok');
    expect(billingTypeLabel('fastpris')).toBe('Fastpris');
    expect(billingTypeLabel('timepris')).toBe('Timepris');

    expect(formatSignedHours('1.50')).toBe('+1,50 t');
    expect(formatSignedHours('-2.25')).toBe('-2,25 t');
    expect(formatSignedHours('0.00')).toBe('0,00 t');

    expect(formatMarginPercent('42.50')).toBe('42,5 %');
    expect(formatMarginPercent(null)).toBe('–');
  });

  it('shifts ISO dates by whole weeks without DST drift', () => {
    expect(shiftWeekIso('2026-03-23', 1)).toBe('2026-03-30');
    expect(shiftWeekIso('2026-03-30', -1)).toBe('2026-03-23');
    expect(shiftWeekIso('2026-12-28', 1)).toBe('2027-01-04');
  });

  it('builds a weekly matrix grouped by project, activity, and entry_kind', () => {
    const emptyDay = (worked_on: string, weekday_index: number): WeeklyDaySummary => ({
      worked_on,
      weekday_index,
      expected_hours: weekday_index < 5 ? '7.50' : '0.00',
      normal_hours: '0.00',
      overtime_50_hours: '0.00',
      overtime_100_hours: '0.00',
      evening_weekend_hours: '0.00',
      avspasering_hours: '0.00',
      total_worked_hours: '0.00',
      flex_delta_hours: '0.00',
      entries: [],
    });

    const days: WeeklyDaySummary[] = [
      {
        ...emptyDay('2026-05-04', 0),
        entries: [
          {
            id: 1,
            company_id: 1,
            project_id: 10,
            project_code: 'P-001',
            project_name: 'Portal',
            user_id: 1,
            user_name: 'Ola',
            employee_id: 2,
            employee_name: 'Ola Ansatt',
            worked_on: '2026-05-04',
            started_at: null,
            ended_at: null,
            break_minutes: 0,
            hours: '4.00',
            hourly_rate: '1200.00',
            amount: '4800.00',
            billable: true,
            entry_kind: 'normal',
            activity: 'Utvikling',
            description: '',
            timesheet_period_id: null,
            payroll_run_id: null,
            invoiced_document_id: null,
            invoiced_at: null,
            created_at: '2026-05-04T12:00:00Z',
          },
          {
            id: 2,
            company_id: 1,
            project_id: 10,
            project_code: 'P-001',
            project_name: 'Portal',
            user_id: 1,
            user_name: 'Ola',
            employee_id: 2,
            employee_name: 'Ola Ansatt',
            worked_on: '2026-05-04',
            started_at: null,
            ended_at: null,
            break_minutes: 0,
            hours: '3.50',
            hourly_rate: '1200.00',
            amount: '4200.00',
            billable: true,
            entry_kind: 'normal',
            activity: 'Utvikling',
            description: '',
            timesheet_period_id: null,
            payroll_run_id: null,
            invoiced_document_id: null,
            invoiced_at: null,
            created_at: '2026-05-04T16:00:00Z',
          },
          {
            id: 3,
            company_id: 1,
            project_id: 10,
            project_code: 'P-001',
            project_name: 'Portal',
            user_id: 1,
            user_name: 'Ola',
            employee_id: 2,
            employee_name: 'Ola Ansatt',
            worked_on: '2026-05-04',
            started_at: null,
            ended_at: null,
            break_minutes: 0,
            hours: '2.00',
            hourly_rate: '1200.00',
            amount: '2400.00',
            billable: true,
            entry_kind: 'overtid_50',
            activity: 'Utvikling',
            description: '',
            timesheet_period_id: null,
            payroll_run_id: null,
            invoiced_document_id: null,
            invoiced_at: null,
            created_at: '2026-05-04T18:00:00Z',
          },
        ],
      },
      {
        ...emptyDay('2026-05-05', 1),
        entries: [
          {
            id: 4,
            company_id: 1,
            project_id: 10,
            project_code: 'P-001',
            project_name: 'Portal',
            user_id: 1,
            user_name: 'Ola',
            employee_id: 2,
            employee_name: 'Ola Ansatt',
            worked_on: '2026-05-05',
            started_at: null,
            ended_at: null,
            break_minutes: 0,
            hours: '7.50',
            hourly_rate: '1200.00',
            amount: '9000.00',
            billable: true,
            entry_kind: 'normal',
            activity: 'Utvikling',
            description: '',
            timesheet_period_id: null,
            payroll_run_id: null,
            invoiced_document_id: null,
            invoiced_at: null,
            created_at: '2026-05-05T16:00:00Z',
          },
        ],
      },
      emptyDay('2026-05-06', 2),
      emptyDay('2026-05-07', 3),
      emptyDay('2026-05-08', 4),
      emptyDay('2026-05-09', 5),
      emptyDay('2026-05-10', 6),
    ];

    const rows = buildWeeklyMatrix(days);
    expect(rows).toHaveLength(2);
    const normalRow = rows.find((r) => r.entry_kind === 'normal');
    const otRow = rows.find((r) => r.entry_kind === 'overtid_50');
    expect(normalRow?.dailyHours).toEqual(['7.50', '7.50', '0.00', '0.00', '0.00', '0.00', '0.00']);
    expect(normalRow?.totalHours).toBe('15.00');
    expect(otRow?.dailyHours[0]).toBe('2.00');
    expect(otRow?.totalHours).toBe('2.00');
  });

  it('aggregates project profitability across a portfolio in exact integer øre', () => {
    const makeRow = (
      id: number,
      rev: string,
      wip: string,
      cost: string,
      margin: string,
    ): ProjectProfitability => ({
      company_id: 1,
      project_id: id,
      project_code: `P-00${id}`,
      project_name: `Prosjekt ${id}`,
      party_id: null,
      party_name: null,
      billing_type: 'timepris',
      active: true,
      parent_project_id: null,
      parent_project_code: null,
      sub_project_count: 0,
      included_project_ids: [id],
      fixed_price_amount: null,
      progress_percent: '0.00',
      budget_hours: null,
      budget_hours_remaining: null,
      budget_amount_nok: null,
      budget_nok_remaining: null,
      total_hours: '10.00',
      billable_hours: '10.00',
      unbilled_hours: '10.00',
      billed_hours: '0.00',
      billed_revenue_nok: '0.00',
      draft_billed_nok: '0.00',
      unbilled_wip_nok: wip,
      total_revenue_nok: rev,
      internal_labor_cost_nok: cost,
      rebill_expenses_cost_nok: '0.00',
      gl_dimension_expenses_nok: '0.00',
      direct_expenses_nok: '0.00',
      total_cost_nok: cost,
      gross_margin_nok: margin,
      gross_margin_percent: null,
      remaining_contract_value_nok: null,
      milestone_invoices: [],
    });

    const summary = summarizeProfitabilityPortfolio([
      makeRow(1, '10000.50', '4000.25', '6000.00', '4000.50'),
      makeRow(2, '9999.50', '1000.75', '4000.00', '5999.50'),
    ]);
    expect(summary.totalRevenueNok).toBe('20000.00');
    expect(summary.totalWipNok).toBe('5001.00');
    expect(summary.totalCostNok).toBe('10000.00');
    expect(summary.totalGrossMarginNok).toBe('10000.00');
    expect(summary.grossMarginPercent).toBe('50.00');
  });
});

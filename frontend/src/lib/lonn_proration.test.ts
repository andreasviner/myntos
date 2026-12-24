import { describe, expect, it } from 'vitest';

import { activeEmploymentsForPeriod, defaultBaseSalaryForPeriod } from './lonn_proration';

describe('payroll mid-month base salary proration (mirrors backend ROUND_HALF_UP)', () => {
  it('returns full monthly salary when active across the whole month', () => {
    const res = defaultBaseSalaryForPeriod(
      [{ start_date: '2026-01-01', end_date: null, monthly_salary: '50000.00', is_primary: true }],
      2026,
      3,
    );
    expect(res).toEqual({
      amount: '50000.00',
      fullMonthlySalary: '50000.00',
      prorated: false,
      activeDays: 31,
      daysInMonth: 31,
      salariedCount: 1,
    });
  });

  it('prorates salary for an employee who started mid-month using exact øre half-up rounding', () => {
    // 2026-03-16 .. 2026-03-31 = 16 calendar days out of 31.
    // 50000.00 * 16 / 31 = 25806.4516129... -> 25806.45
    const res = defaultBaseSalaryForPeriod(
      [{ start_date: '2026-03-16', end_date: null, monthly_salary: '50000.00', is_primary: true }],
      2026,
      3,
    );
    expect(res).toEqual({
      amount: '25806.45',
      fullMonthlySalary: '50000.00',
      prorated: true,
      activeDays: 16,
      daysInMonth: 31,
      salariedCount: 1,
    });
  });

  it('prorates salary for an employee who ended mid-month and respects leap-year February', () => {
    // 2024-02-01 .. 2024-02-15 = 15 calendar days out of 29.
    // 29000.00 * 15 / 29 = 15000.00
    const res = defaultBaseSalaryForPeriod(
      [
        {
          start_date: '2023-01-01',
          end_date: '2024-02-15',
          monthly_salary: '29000.00',
          is_primary: true,
        },
      ],
      2024,
      2,
    );
    expect(res).toEqual({
      amount: '15000.00',
      fullMonthlySalary: '29000.00',
      prorated: true,
      activeDays: 15,
      daysInMonth: 29,
      salariedCount: 1,
    });
  });

  it('rounds half-øre ties up (ROUND_HALF_UP) identically to Python Decimal', () => {
    // 100.01 * 1 / 2 = 50.005 -> 50.01 (in 30-day April: 15/30 = 1/2)
    const res = defaultBaseSalaryForPeriod(
      [
        {
          start_date: '2026-04-01',
          end_date: '2026-04-15',
          monthly_salary: '100.01',
          is_primary: true,
        },
      ],
      2026,
      4,
    );
    expect(res.amount).toBe('50.01');
    expect(res.prorated).toBe(true);
  });

  it('sums prorated salaries across a mid-month salary change (two employments in one month)', () => {
    // April has 30 days: 1..15 at 40 000 (20 000.00) + 16..30 at 60 000 (30 000.00) = 50 000.00
    const emps = [
      {
        start_date: '2026-01-01',
        end_date: '2026-04-15',
        monthly_salary: '40000.00',
        is_primary: false,
      },
      {
        start_date: '2026-04-16',
        end_date: null,
        monthly_salary: '60000.00',
        is_primary: true,
      },
    ];
    expect(activeEmploymentsForPeriod(emps, 2026, 4)).toHaveLength(2);
    const res = defaultBaseSalaryForPeriod(emps, 2026, 4);
    expect(res).toEqual({
      amount: '50000.00',
      fullMonthlySalary: '100000.00',
      prorated: true,
      activeDays: 15,
      daysInMonth: 30,
      salariedCount: 2,
    });
  });

  it('returns 0.00 and not prorated for hourly employees with 0 fixed salary', () => {
    const res = defaultBaseSalaryForPeriod(
      [{ start_date: '2026-03-16', end_date: null, monthly_salary: '0.00', is_primary: true }],
      2026,
      3,
    );
    expect(res).toEqual({
      amount: '0.00',
      fullMonthlySalary: '0.00',
      prorated: false,
      activeDays: 0,
      daysInMonth: 31,
      salariedCount: 0,
    });
  });
});

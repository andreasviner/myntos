import { describe, expect, it } from 'vitest';

import {
  BANK_KID_WARNING,
  FORSKUDDSTREKK_2026_INFO,
  activeEmploymentForPeriod,
  buildPayrollPayoutPlan,
  defaultPaydayForPeriod,
  earliestEmploymentStartDate,
  formatAccountNumber,
  formatAgaZone,
  formatExtraTaxAmountDisplay,
  formatExtraTaxOverrideInput,
  formatExtraTaxPercentDisplay,
  formatExtraTaxSummary,
  formatPercent,
  formatPeriodLabel,
  formatPeriodLabelEn,
  formatSkattekort,
  hasStandingExtraTax,
  navRefundKindLabel,
  navRefundStatusMeta,
  openPayrollPayoutCount,
  otpDecimalToPercent,
  parseNonNegativeAmount,
  parseOtpPercentInput,
  parseOverrideExtraTaxAmount,
  parseOverrideExtraTaxMinPercent,
  parseOverrideTargetTax,
  parseStandingExtraTaxAmount,
  parseStandingExtraTaxMinPercent,
  payrollRunStatusMeta,
  validateEmploymentDraft,
} from './lonn';

describe('payroll display helpers', () => {
  it('formats 11-digit Norwegian bank accounts in 4-2-5 groups', () => {
    expect(formatAccountNumber('76940524802')).toBe('7694 05 24802');
    expect(formatAccountNumber(null)).toBe('Ikke registrert');
  });

  it('formats AGA zones and percentages without float drift or -0 formatting', () => {
    expect(formatAgaZone('1')).toContain('14,1 %');
    expect(formatAgaZone('1a')).toContain('850 000');
    expect(formatAgaZone('5')).toContain('0,0 %');
    expect(formatPercent('0.1410')).toBe('14,1 %');
    expect(formatPercent('0.0200')).toBe('2,0 %');
    expect(formatPercent('0.1415')).toBe('14,2 %');
    expect(formatPercent('-0.0000')).toBe('0,0 %');
    expect(formatPercent('-0.0001')).toBe('0,0 %');
    expect(formatPercent(-0)).toBe('0,0 %');
  });

  it('describes every Norwegian skattekort type cleanly', () => {
    expect(
      formatSkattekort({
        skattekort_type: 'tabellkort',
        skattekort_tabell: '8000',
        skattekort_prosent: '34.00',
        skattekort_frikort_belop: null,
        skattekort_year: 2026,
      }),
    ).toBe('Tabell 8000 / 34 % (2026)');
    expect(
      formatSkattekort({
        skattekort_type: 'kildeskatt',
        skattekort_tabell: null,
        skattekort_prosent: '25.00',
        skattekort_frikort_belop: null,
        skattekort_year: 2026,
      }),
    ).toBe('Kildeskatt 25 % (2026)');
    expect(
      formatSkattekort({
        skattekort_type: 'mangler',
        skattekort_tabell: null,
        skattekort_prosent: null,
        skattekort_frikort_belop: null,
        skattekort_year: null,
      }),
    ).toContain('50 %');
  });

  it('maps payroll run status badges and period labels', () => {
    expect(payrollRunStatusMeta('utkast')).toEqual({ label: 'Utkast', tone: 'neutral' });
    expect(payrollRunStatusMeta('bokfort')).toEqual({ label: 'Bokført', tone: 'positive' });
    expect(payrollRunStatusMeta('reversert')).toEqual({ label: 'Reversert', tone: 'warning' });
    expect(formatPeriodLabel(2026, 6)).toBe('Juni 2026');
  });

  it('carries the 2026 reform and Skatteetaten KID warning verbatim', () => {
    expect(FORSKUDDSTREKK_2026_INFO).toContain('1950');
    expect(FORSKUDDSTREKK_2026_INFO).toContain('7694 05 24802');
    expect(BANK_KID_WARNING).toContain('Lønn');
    expect(BANK_KID_WARNING).toContain('SALARY');
  });

  it('labels NAV refund kinds and statuses', () => {
    expect(navRefundKindLabel('sykepenger')).toBe('Sykepenger');
    expect(navRefundKindLabel('foreldrepenger')).toBe('Foreldrepenger');
    expect(navRefundStatusMeta('bokfort')).toEqual({
      label: 'Bokført krav (1579)',
      tone: 'neutral',
    });
    expect(navRefundStatusMeta('utbetalt')).toEqual({
      label: 'Utbetalt fra NAV',
      tone: 'positive',
    });
    expect(navRefundStatusMeta('reversert')).toEqual({
      label: 'Reversert',
      tone: 'warning',
    });
  });

  it('normalizes Norwegian decimals and rejects empty or invalid employment inputs', () => {
    expect(
      validateEmploymentDraft({
        startDate: '2026-01-01',
        monthlySalary: '55 000,50',
        ftePercent: '80,5',
        hoursPerWeek: '37,5',
        occupationCode: ' 1310101 ',
        arbeidsforholdId: ' ',
      }),
    ).toEqual({
      ok: true,
      payload: {
        start_date: '2026-01-01',
        monthly_salary: '55000.50',
        fte_percent: '80.5',
        hours_per_week: '37.5',
        occupation_code: '1310101',
        arbeidsforhold_id: null,
        salary_type: 'fastloenn',
        remuneration_type: 'fastloenn',
        end_date: null,
        end_reason: null,
      },
    });

    expect(
      validateEmploymentDraft({
        startDate: '2026-01-01',
        monthlySalary: '0',
        ftePercent: '100',
        hoursPerWeek: '37.50',
        occupationCode: '',
        arbeidsforholdId: 'AF-1',
        salaryType: 'timeloenn',
        endDate: '2026-11-30',
        endReason: 'arbeidstakerHarSagtOppSelv',
      }),
    ).toEqual({
      ok: true,
      payload: {
        start_date: '2026-01-01',
        monthly_salary: '0',
        fte_percent: '100',
        hours_per_week: '37.50',
        occupation_code: null,
        arbeidsforhold_id: 'AF-1',
        salary_type: 'timeloenn',
        remuneration_type: 'timeloenn',
        end_date: '2026-11-30',
        end_reason: 'arbeidstakerHarSagtOppSelv',
      },
    });

    const badOcc = validateEmploymentDraft({
      startDate: '2026-01-01',
      monthlySalary: '55000',
      ftePercent: '100',
      hoursPerWeek: '37.50',
      occupationCode: '13101',
      arbeidsforholdId: '',
    });
    expect(badOcc.ok).toBe(false);
    if (!badOcc.ok) {
      expect(badOcc.error).toContain('STYRK-98');
      expect(badOcc.error).toContain('7 siffer');
    }

    const emptySalary = validateEmploymentDraft({
      startDate: '2026-01-01',
      monthlySalary: '  ',
      ftePercent: '100.00',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(emptySalary.ok).toBe(false);
    if (!emptySalary.ok) expect(emptySalary.error).toContain('månedslønn');

    const krSalary = validateEmploymentDraft({
      startDate: '2026-01-01',
      monthlySalary: '55 000 kr',
      ftePercent: '100.00',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(krSalary.ok).toBe(true);
    if (krSalary.ok) expect(krSalary.payload.monthly_salary).toBe('55000');

    const invalidSalary = validateEmploymentDraft({
      startDate: '2026-01-01',
      monthlySalary: '55 000 eur',
      ftePercent: '100.00',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(invalidSalary.ok).toBe(false);
    if (!invalidSalary.ok) expect(invalidSalary.error).toContain('månedslønn');

    const endBeforeStart = validateEmploymentDraft({
      startDate: '2026-06-01',
      monthlySalary: '55000',
      ftePercent: '100',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
      endDate: '2026-05-01',
    });
    expect(endBeforeStart.ok).toBe(false);
    if (!endBeforeStart.ok) expect(endBeforeStart.error).toContain('Sluttdato');

    const badFte = validateEmploymentDraft({
      startDate: '2026-01-01',
      monthlySalary: '55000',
      ftePercent: '150',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(badFte.ok).toBe(false);
    if (!badFte.ok) expect(badFte.error).toContain('Stillingsprosent');

    const badHours = validateEmploymentDraft({
      startDate: '2026-01-01',
      monthlySalary: '55000',
      ftePercent: '100',
      hoursPerWeek: '0',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(badHours.ok).toBe(false);
    if (!badHours.ok) expect(badHours.error).toContain('Timer per uke');

    const missingDate = validateEmploymentDraft({
      startDate: '',
      monthlySalary: '55000',
      ftePercent: '100',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(missingDate.ok).toBe(false);
    if (!missingDate.ok) expect(missingDate.error).toContain('startdato');

    const impossibleStart = validateEmploymentDraft({
      startDate: '2026-02-29',
      monthlySalary: '55000',
      ftePercent: '100',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(impossibleStart.ok).toBe(false);
    if (!impossibleStart.ok) expect(impossibleStart.error).toContain('startdato');

    const impossibleEnd = validateEmploymentDraft({
      startDate: '2026-01-01',
      endDate: '2026-04-31',
      monthlySalary: '55000',
      ftePercent: '100',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(impossibleEnd.ok).toBe(false);
    if (!impossibleEnd.ok) expect(impossibleEnd.error).toContain('sluttdato');

    const negZeroSalary = validateEmploymentDraft({
      startDate: '2026-01-01',
      monthlySalary: '-0',
      ftePercent: '100',
      hoursPerWeek: '37.50',
      occupationCode: '1310101',
      arbeidsforholdId: '',
    });
    expect(negZeroSalary.ok).toBe(false);
  });

  it('computes default paydays clamped to month length and shifted off weekends and Norwegian holidays', () => {
    // 2026-01-25 is Sunday -> Friday 2026-01-23
    expect(defaultPaydayForPeriod(2026, 1, 25)).toBe('2026-01-23');
    // 2026-02-28 is Saturday -> Friday 2026-02-27
    expect(defaultPaydayForPeriod(2026, 2, 31)).toBe('2026-02-27');
    // 2024-02-29 is Thursday (leap year business day)
    expect(defaultPaydayForPeriod(2024, 2, 31)).toBe('2024-02-29');
    // 2026-04-30 is Thursday (business day)
    expect(defaultPaydayForPeriod(2026, 4, 31)).toBe('2026-04-30');
    // 2026-04-02 is Skjærtorsdag -> Wednesday 2026-04-01
    expect(defaultPaydayForPeriod(2026, 4, 2)).toBe('2026-04-01');
    // 2026-05-14 is Kristi himmelfartsdag -> Wednesday 2026-05-13
    expect(defaultPaydayForPeriod(2026, 5, 14)).toBe('2026-05-13');
    // 2027-05-17 is 17. mai (Monday) -> Friday 2027-05-14
    expect(defaultPaydayForPeriod(2027, 5, 17)).toBe('2027-05-14');
    // 2026-05-25 is 2. pinsedag (Monday) -> Friday 2026-05-22
    expect(defaultPaydayForPeriod(2026, 5, 25)).toBe('2026-05-22');
    // 2026-12-25 is 1. juledag (Friday) -> Thursday 2026-12-24
    expect(defaultPaydayForPeriod(2026, 12, 25)).toBe('2026-12-24');
    // Preferred day 1 on 1. januar (Thursday) stays inside January -> Friday 2026-01-02
    expect(defaultPaydayForPeriod(2026, 1, 1)).toBe('2026-01-02');
    // Preferred day 1 on 1. mai (Friday) stays inside May -> Monday 2026-05-04
    expect(defaultPaydayForPeriod(2026, 5, 1)).toBe('2026-05-04');
    expect(defaultPaydayForPeriod(2026, 13, 25)).toBe('');
  });

  it('converts OTP percentages to and from backend 4-decimal fractions without float drift', () => {
    expect(otpDecimalToPercent('0.0200')).toBe('2.0');
    expect(otpDecimalToPercent('0.0525')).toBe('5.25');
    expect(otpDecimalToPercent('0.1455')).toBe('14.55');
    expect(otpDecimalToPercent('0.0000')).toBe('0');

    expect(parseOtpPercentInput('2')).toEqual({ ok: true, decimal: '0.0200' });
    expect(parseOtpPercentInput('2,5')).toEqual({ ok: true, decimal: '0.0250' });
    expect(parseOtpPercentInput('2,55')).toEqual({ ok: true, decimal: '0.0255' });
    expect(parseOtpPercentInput('0')).toEqual({ ok: true, decimal: '0.0000' });
    expect(parseOtpPercentInput('25')).toEqual({ ok: true, decimal: '0.2500' });
    expect(parseOtpPercentInput('-0').ok).toBe(false);
    expect(parseOtpPercentInput('26').ok).toBe(false);
    expect(parseOtpPercentInput('-1').ok).toBe(false);
    expect(parseOtpPercentInput('').ok).toBe(false);
  });

  it('resolves active employments per period and earliest start date', () => {
    const employments = [
      { id: 1, start_date: '2026-03-01', end_date: null, is_primary: true },
      { id: 2, start_date: '2026-01-15', end_date: '2026-02-28', is_primary: false },
    ];
    expect(activeEmploymentForPeriod(employments, 2026, 1)?.id).toBe(2);
    expect(activeEmploymentForPeriod(employments, 2026, 2)?.id).toBe(2);
    expect(activeEmploymentForPeriod(employments, 2026, 3)?.id).toBe(1);
    expect(activeEmploymentForPeriod(employments, 2025, 12)).toBeNull();
    expect(earliestEmploymentStartDate([{ employments }])).toBe('2026-01-15');
    expect(earliestEmploymentStartDate([{ employments: [] }])).toBeNull();
  });

  it('parses optional non-negative NOK draft amounts', () => {
    expect(parseNonNegativeAmount('', 'grunnlønn')).toEqual({ ok: true, value: '0.00' });
    expect(parseNonNegativeAmount('45 000,50', 'grunnlønn')).toEqual({
      ok: true,
      value: '45000.50',
    });
    expect(parseNonNegativeAmount('-100', 'bonus').ok).toBe(false);
    expect(parseNonNegativeAmount('abc', 'bonus').ok).toBe(false);
  });

  it('formats and validates standing and per-run voluntary extra tax withholding', () => {
    expect(hasStandingExtraTax({})).toBe(false);
    expect(hasStandingExtraTax({ extra_tax_amount: '0.00', extra_tax_min_percent: null })).toBe(
      false,
    );
    expect(hasStandingExtraTax({ extra_tax_amount: '1500.00', extra_tax_min_percent: null })).toBe(
      true,
    );
    expect(hasStandingExtraTax({ extra_tax_amount: null, extra_tax_min_percent: '40.00' })).toBe(
      true,
    );

    expect(formatExtraTaxAmountDisplay('1500.00')).toBe('1 500');
    expect(formatExtraTaxAmountDisplay('1500.50')).toBe('1 500,5');
    expect(formatExtraTaxAmountDisplay('0.00')).toBe('');
    expect(formatExtraTaxPercentDisplay('40.00')).toBe('40');
    expect(formatExtraTaxPercentDisplay('42.50')).toBe('42,5');
    expect(formatExtraTaxPercentDisplay('0.00')).toBe('');

    expect(formatExtraTaxOverrideInput(null)).toBe('');
    expect(formatExtraTaxOverrideInput('0.00')).toBe('0');
    expect(formatExtraTaxOverrideInput('2500.00')).toBe('2500');
    expect(formatExtraTaxOverrideInput('42.50')).toBe('42,5');

    expect(formatExtraTaxSummary({})).toBeNull();
    expect(formatExtraTaxSummary({ extra_tax_amount: '1500.00' })).toBe('+1 500 kr/mnd');
    expect(formatExtraTaxSummary({ extra_tax_min_percent: '40.00' })).toBe('Min. 40 % skatt');
    expect(
      formatExtraTaxSummary({ extra_tax_amount: '1500.00', extra_tax_min_percent: '40.00' }),
    ).toBe('+1 500 kr/mnd · Min. 40 %');

    expect(parseStandingExtraTaxAmount('')).toEqual({ ok: true, value: null });
    expect(parseStandingExtraTaxAmount('0')).toEqual({ ok: true, value: null });
    expect(parseStandingExtraTaxAmount('1 500,50')).toEqual({ ok: true, value: '1500.50' });
    expect(parseStandingExtraTaxAmount('-50').ok).toBe(false);

    expect(parseStandingExtraTaxMinPercent('')).toEqual({ ok: true, value: null });
    expect(parseStandingExtraTaxMinPercent('40,5')).toEqual({ ok: true, value: '40.50' });
    expect(parseStandingExtraTaxMinPercent('100')).toEqual({ ok: true, value: '100.00' });
    expect(parseStandingExtraTaxMinPercent('0').ok).toBe(false);
    expect(parseStandingExtraTaxMinPercent('-5').ok).toBe(false);
    expect(parseStandingExtraTaxMinPercent('101').ok).toBe(false);

    expect(parseOverrideExtraTaxAmount('', 'Kari')).toEqual({
      ok: true,
      provided: false,
      value: null,
    });
    expect(parseOverrideExtraTaxAmount('0', 'Kari')).toEqual({
      ok: true,
      provided: true,
      value: '0.00',
    });
    expect(parseOverrideExtraTaxAmount('2 000', 'Kari')).toEqual({
      ok: true,
      provided: true,
      value: '2000.00',
    });
    expect(parseOverrideExtraTaxAmount('-1', 'Kari').ok).toBe(false);

    expect(parseOverrideExtraTaxMinPercent('', 'Kari')).toEqual({
      ok: true,
      provided: false,
      value: null,
    });
    expect(parseOverrideExtraTaxMinPercent('0', 'Kari')).toEqual({
      ok: true,
      provided: true,
      value: '0.00',
    });
    expect(parseOverrideExtraTaxMinPercent('45,5', 'Kari')).toEqual({
      ok: true,
      provided: true,
      value: '45.50',
    });
    expect(parseOverrideExtraTaxMinPercent('105', 'Kari').ok).toBe(false);

    expect(parseOverrideTargetTax('', 'Kari')).toEqual({
      ok: true,
      provided: false,
      value: null,
    });
    expect(parseOverrideTargetTax('0', 'Kari')).toEqual({
      ok: true,
      provided: true,
      value: '0.00',
    });
    expect(parseOverrideTargetTax('20 000', 'Kari')).toEqual({
      ok: true,
      provided: true,
      value: '20000.00',
    });
    expect(parseOverrideTargetTax('-50', 'Kari').ok).toBe(false);
  });

  it('builds a clean 1-to-3 item payroll payout plan skipping zero amounts and reading live status', () => {
    expect(formatPeriodLabelEn(2026, 3)).toBe('March 2026');
    const plan = buildPayrollPayoutPlan({
      year: 2026,
      month: 3,
      payday: '2026-03-25',
      forskuddstrekk_due_date: '2026-03-26',
      aga_due_date: '2026-05-15',
      total_net: '35000.00',
      total_forskuddstrekk: '15000.00',
      total_aga: '0.00',
      payment_status: {
        net_salary: {
          account_number: '2930',
          run_amount: '35000.00',
          remaining_amount: '0.00',
          account_balance: '0.00',
          status: 'paid',
        },
        forskuddstrekk: {
          account_number: '2600',
          run_amount: '15000.00',
          remaining_amount: '15000.00',
          account_balance: '15000.00',
          status: 'open',
        },
        aga: {
          account_number: '2770',
          run_amount: '0.00',
          remaining_amount: '0.00',
          account_balance: '0.00',
          status: 'not_applicable',
        },
        open_count: 1,
        all_settled: false,
      },
    });
    expect(plan).toHaveLength(2);
    expect(plan[0]).toMatchObject({
      key: 'net_salary',
      typeCode: 'lonn_utbetaling',
      accountNumber: '2930',
      status: 'paid',
      defaultDescriptionEn: 'Salary payout March 2026',
    });
    expect(plan[1]).toMatchObject({
      key: 'forskuddstrekk',
      typeCode: 'forskuddstrekk',
      accountNumber: '2600',
      status: 'open',
      remainingAmount: '15000.00',
      defaultDate: '2026-03-26',
      defaultDescriptionEn: 'Withholding tax March 2026',
    });
    expect(openPayrollPayoutCount(plan)).toBe(1);
  });
});

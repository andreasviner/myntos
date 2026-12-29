import { describe, expect, it } from 'vitest';
import type { LedgerAccount } from './api';
import {
  activeLoanEvents,
  addMonthIso,
  canBookDrawdown,
  canBookExpansion,
  canBookInstalment,
  canBookInterest,
  canDeleteDividend,
  canEditLoan,
  canEditLoanAccount,
  canEditLoanPrincipal,
  canReverseDividendProvision,
  canShowSchedule,
  defaultLiabilityAccountFor,
  defaultProvisionDate,
  defaultRepaymentTypeFor,
  dividendKindLabel,
  dividendStatusLabel,
  dividendStatusTone,
  eligibleInterestAccounts,
  eligibleLoanAccounts,
  formatInterestRate,
  formatRateForInput,
  hasActiveLoanEvents,
  initialTabFromHash,
  interestSettlementLabel,
  isFlexibleLoan,
  isPositiveDecimal,
  loanEventTypeLabel,
  loanStatusLabel,
  loanStatusTone,
  loanTypeLabel,
  loanVoucherUrl,
  normalizeInterestRate,
  repaymentTypeLabel,
  validateDividendFormInput,
  validateLoanFormInput,
  validateLoanInstalmentInput,
  validateLoanInterestInput,
  validatePositiveAmountInput,
} from './laan';

function makeAccount(
  number: string,
  description: string,
  accountType: LedgerAccount['account_type'],
  isActive = true,
): LedgerAccount {
  return {
    id: Number(number),
    number,
    description,
    account_type: accountType,
    is_active: isActive,
    is_locked: false,
    has_postings: false,
    created_date: '2026-01-01',
    grouping_category: null,
    grouping_code: null,
    grouping_chosen_at: null,
    is_bank_account: number === '1920' || number === '1900',
  };
}

describe('laan and utbytte helpers', () => {
  it('formats Norwegian labels and tones for loans and dividends', () => {
    expect(loanTypeLabel('banklan')).toBe('Banklån');
    expect(loanTypeLabel('aksjonaerlan')).toBe('Aksjonærlån');
    expect(loanTypeLabel('annet')).toBe('Annet lån');
    expect(repaymentTypeLabel('annuitet')).toBe('Annuitetslån');
    expect(repaymentTypeLabel('serie')).toBe('Serielån');
    expect(repaymentTypeLabel('avdragsfritt')).toBe('Avdragsfritt');
    expect(repaymentTypeLabel('fleksibelt')).toBe('Fleksibelt lån');
    expect(loanStatusLabel('aktiv')).toBe('Aktivt');
    expect(loanStatusLabel('nedbetalt')).toBe('Nedbetalt');
    expect(loanStatusTone('nedbetalt')).toBe('ok');
    expect(loanStatusTone('aktiv')).toBe('warn');
    expect(loanStatusTone('avsluttet')).toBe('muted');
    expect(loanEventTypeLabel('utbetaling')).toBe('Utbetaling');
    expect(loanEventTypeLabel('utvidelse')).toBe('Utvidelse');
    expect(loanEventTypeLabel('termin')).toBe('Termin');
    expect(loanEventTypeLabel('ekstra_avdrag')).toBe('Ekstra avdrag');
    expect(loanEventTypeLabel('renter', 'bank')).toBe('Renter og gebyr');
    expect(loanEventTypeLabel('renter', 'kapitalisert')).toBe('Renter (lagt til lån)');
    expect(loanEventTypeLabel('renter', 'paalopt')).toBe('Påløpte renter (2960)');
    expect(interestSettlementLabel('bank')).toBe('Betalt fra bank');
    expect(interestSettlementLabel('kapitalisert')).toBe('Lagt til lånet (øker gjelden)');
    expect(interestSettlementLabel('paalopt')).toBe('Påløpt, ikke betalt (konto 2960)');

    expect(dividendKindLabel('ordinaert')).toBe('Ordinært utbytte');
    expect(dividendKindLabel('tilleggsutbytte')).toBe('Tilleggsutbytte');
    expect(dividendKindLabel('ekstraordinaert')).toBe('Ekstraordinært utbytte');
    expect(dividendStatusLabel('utkast')).toBe('Utkast');
    expect(dividendStatusLabel('avsatt')).toBe('Avsatt');
    expect(dividendStatusLabel('delvis_utbetalt')).toBe('Delvis utbetalt');
    expect(dividendStatusLabel('utbetalt')).toBe('Utbetalt');
    expect(dividendStatusLabel('reversert')).toBe('Reversert');
    expect(dividendStatusTone('utbetalt')).toBe('ok');
    expect(dividendStatusTone('avsatt')).toBe('warn');
    expect(dividendStatusTone('reversert')).toBe('danger');
  });

  it('picks default liability accounts and filters chart options cleanly', () => {
    expect(defaultLiabilityAccountFor('banklan')).toBe('2220');
    expect(defaultLiabilityAccountFor('aksjonaerlan')).toBe('2255');
    expect(defaultLiabilityAccountFor('annet')).toBe('2290');
    expect(defaultRepaymentTypeFor('aksjonaerlan')).toBe('fleksibelt');
    expect(defaultRepaymentTypeFor('banklan')).toBe('annuitet');
    expect(isFlexibleLoan({ repayment_type: 'fleksibelt' })).toBe(true);
    expect(isFlexibleLoan({ repayment_type: 'annuitet' })).toBe(false);

    const chart: LedgerAccount[] = [
      makeAccount('1920', 'Bankinnskudd', 'eiendel'),
      makeAccount('2220', 'Gjeld til kredittinstitusjoner', 'gjeld'),
      makeAccount('2280', 'Ansvarlig lånekapital', 'gjeld'),
      makeAccount('2400', 'Leverandørgjeld', 'gjeld'),
      makeAccount('2800', 'Avsatt utbytte', 'gjeld'),
      makeAccount('2960', 'Påløpte renter', 'gjeld'),
      makeAccount('2295', 'Deaktivert lån', 'gjeld', false),
      makeAccount('8150', 'Rentekostnad', 'kostnad'),
      makeAccount('8151', 'Rentekostnad banklån', 'kostnad'),
      makeAccount('8300', 'Betalbar skatt', 'kostnad'),
      makeAccount('8155', 'Deaktivert rente', 'kostnad', false),
    ];
    const options = eligibleLoanAccounts(chart);
    expect(options.map((o) => o.number)).toEqual([
      '2220',
      '2240',
      '2255',
      '2290',
      '2380',
      '2915',
      '2280',
    ]);
    expect(options.find((o) => o.number === '2220')?.autoCreate).toBe(false);
    expect(options.find((o) => o.number === '2255')?.autoCreate).toBe(true);
    expect(options.find((o) => o.number === '2915')?.autoCreate).toBe(true);
    expect(options.find((o) => o.number === '2280')?.autoCreate).toBe(false);

    const interestOptions = eligibleInterestAccounts(chart);
    expect(interestOptions.map((o) => o.number)).toEqual(['8150', '8159', '8130', '8151']);
    expect(interestOptions.find((o) => o.number === '8150')?.autoCreate).toBe(false);
    expect(interestOptions.find((o) => o.number === '8159')?.autoCreate).toBe(true);
    expect(interestOptions.find((o) => o.number === '8130')?.autoCreate).toBe(true);
    expect(interestOptions.find((o) => o.number === '8151')?.autoCreate).toBe(false);
  });

  it('evaluates loan and dividend action eligibility and voucher links', () => {
    expect(loanVoucherUrl('2026-03-15', '2026-0002')).toBe(
      '/bilag/?aar=2026&journal=LAAN&sok=2026-0002',
    );
    expect(formatInterestRate('5.7500')).toContain('5,75');
    expect(initialTabFromHash('#utbytte')).toBe('utbytte');
    expect(initialTabFromHash('#laan')).toBe('laan');
    expect(initialTabFromHash('')).toBe('laan');

    const activeLoanEvent = {
      id: 10,
      loan_id: 1,
      event_type: 'utbetaling' as const,
      event_date: '2026-01-15',
      principal_amount: '50000.00',
      interest_amount: '0.00',
      fee_amount: '0.00',
      total_amount: '50000.00',
      settlement_mode: 'bank' as const,
      interest_account_number: null,
      transaction_id: 11,
      voucher_no: '2026-0001',
      reversal_transaction_id: null,
      reversal_voucher_no: null,
      reversed: false,
      created_by_id: 1,
      created_by_name: 'Kari',
      created_at: '2026-01-15T10:00:00Z',
    };
    const reversedLoanEvent = {
      ...activeLoanEvent,
      reversed: true,
      reversal_transaction_id: 12,
      reversal_voucher_no: '2026-0002',
    };

    expect(activeLoanEvents({ events: [activeLoanEvent, reversedLoanEvent] })).toEqual([
      activeLoanEvent,
    ]);
    expect(hasActiveLoanEvents({ events: [reversedLoanEvent], drawdown_transaction_id: null })).toBe(
      false,
    );
    expect(hasActiveLoanEvents({ events: [activeLoanEvent], drawdown_transaction_id: null })).toBe(
      true,
    );
    expect(canEditLoan({ status: 'aktiv' })).toBe(true);
    expect(canEditLoan({ status: 'nedbetalt' })).toBe(true);
    expect(canEditLoan({ status: 'avsluttet' })).toBe(false);
    expect(canEditLoanAccount({ events: [reversedLoanEvent], drawdown_transaction_id: null })).toBe(
      true,
    );
    expect(canEditLoanAccount({ events: [activeLoanEvent], drawdown_transaction_id: null })).toBe(
      false,
    );
    expect(canEditLoanPrincipal({ drawdown_booked: false })).toBe(true);
    expect(canEditLoanPrincipal({ drawdown_booked: true })).toBe(false);
    expect(
      canBookDrawdown({ drawdown_booked: false, status: 'aktiv', principal_amount: '50000.00' }),
    ).toBe(true);
    expect(
      canBookDrawdown({ drawdown_booked: false, status: 'aktiv', principal_amount: '0.00' }),
    ).toBe(false);
    expect(
      canBookDrawdown({ drawdown_booked: true, status: 'aktiv', principal_amount: '50000.00' }),
    ).toBe(false);
    expect(canBookExpansion({ status: 'aktiv' })).toBe(true);
    expect(canBookExpansion({ status: 'nedbetalt' })).toBe(true);
    expect(canBookExpansion({ status: 'avsluttet' })).toBe(false);
    expect(canBookInterest({ status: 'aktiv' })).toBe(true);
    expect(canBookInterest({ status: 'avsluttet' })).toBe(false);
    expect(canShowSchedule({ repayment_type: 'annuitet' })).toBe(true);
    expect(canShowSchedule({ repayment_type: 'fleksibelt' })).toBe(false);
    expect(canBookInstalment({ status: 'aktiv', remaining_principal: '10000.00' })).toBe(true);
    expect(canBookInstalment({ status: 'nedbetalt', remaining_principal: '0.00' })).toBe(false);

    expect(
      defaultProvisionDate({ kind: 'ordinaert', fiscal_year: 2026, decision_date: '2027-04-10' }),
    ).toBe('2026-12-31');
    expect(
      defaultProvisionDate({
        kind: 'tilleggsutbytte',
        fiscal_year: 2026,
        decision_date: '2026-09-15',
      }),
    ).toBe('2026-09-15');

    expect(
      canDeleteDividend({ status: 'utkast', provision_transaction_id: null, payouts: [] }),
    ).toBe(true);
    expect(
      canDeleteDividend({ status: 'avsatt', provision_transaction_id: 1, payouts: [] }),
    ).toBe(false);

    const activePayout = {
      id: 1,
      decision_id: 1,
      paid_on: '2026-06-01',
      amount: '10000.00',
      payment_account: '1920',
      transaction_id: 5,
      voucher_no: '2026-0002',
      reversal_transaction_id: null,
      reversal_voucher_no: null,
      reversed: false,
      created_by_id: 1,
      created_by_name: 'Kari',
      created_at: '2026-06-01T10:00:00Z',
    };
    expect(
      canReverseDividendProvision({
        provision_transaction_id: 4,
        provision_reversal_id: null,
        payouts: [activePayout],
      }),
    ).toBe(false);
    expect(
      canReverseDividendProvision({
        provision_transaction_id: 4,
        provision_reversal_id: null,
        payouts: [{ ...activePayout, reversed: true, reversal_transaction_id: 6 }],
      }),
    ).toBe(true);
  });

  it('normalizes -0 rates, advances months in UTC, and validates loan/dividend inputs in exact øre', () => {
    expect(formatInterestRate('-0.0000')).toBe('0,00 %');
    expect(formatInterestRate('5,75')).toBe('5,75 %');
    expect(formatRateForInput('-0.0000')).toBe('0,00');
    expect(formatRateForInput('5.7500')).toBe('5,75');
    expect(formatRateForInput('5.1250')).toBe('5,125');

    expect(addMonthIso('2026-01-31')).toBe('2026-02-28');
    expect(addMonthIso('2024-01-31')).toBe('2024-02-29');
    expect(addMonthIso('2026-12-15')).toBe('2027-01-15');

    expect(isPositiveDecimal('0.01')).toBe(true);
    expect(isPositiveDecimal('0.00')).toBe(false);
    expect(isPositiveDecimal('-10.00')).toBe(false);
    expect(normalizeInterestRate('-0')).toBe('0.0000');
    expect(normalizeInterestRate('-0.01')).toBeNull();
    expect(normalizeInterestRate('5,75')).toBe('5.7500');

    // Regression: negative principal offset by larger positive interest MUST be rejected!
    expect(
      validateLoanInstalmentInput({ principalRaw: '-500', interestRaw: '600', feeRaw: '0' }).ok,
    ).toBe(false);
    expect(
      validateLoanInstalmentInput({ principalRaw: '500', interestRaw: '-10', feeRaw: '0' }).ok,
    ).toBe(false);
    expect(
      validateLoanInstalmentInput({ principalRaw: '0', interestRaw: '0', feeRaw: '-0' }).ok,
    ).toBe(false);
    expect(
      validateLoanInstalmentInput({
        principalRaw: '12 500,50',
        interestRaw: '-0',
        feeRaw: '50,00',
      }),
    ).toEqual({
      ok: true,
      value: { principal: '12500.50', interest: '0.00', fee: '50.00' },
    });

    // Regression: negative interest offset by positive fee MUST be rejected!
    expect(
      validateLoanInterestInput({ mode: 'bank', interestRaw: '-100', feeRaw: '200' }).ok,
    ).toBe(false);
    expect(
      validateLoanInterestInput({ mode: 'paalopt', interestRaw: '1 250,00', feeRaw: '99' }),
    ).toEqual({
      ok: true,
      value: { interest: '1250.00', fee: '0.00' },
    });

    // Strict integer termMonths & -0 normalization on loan create/edit form.
    expect(
      validateLoanFormInput({
        name: 'Banklån',
        lenderName: 'DNB',
        repaymentType: 'annuitet',
        principalRaw: '250 000,00',
        principalEditable: true,
        rateRaw: '5,75',
        feeRaw: '-0',
        monthsRaw: '36.5',
        startDate: '2026-01-01',
        firstPaymentDate: '2026-02-01',
        requireDates: true,
      }).ok,
    ).toBe(false);

    expect(
      validateLoanFormInput({
        name: 'Aksjonærlån',
        lenderName: 'Eier',
        repaymentType: 'fleksibelt',
        principalRaw: '-0',
        principalEditable: true,
        rateRaw: '-0',
        feeRaw: '',
        monthsRaw: '',
        startDate: '2026-01-01',
        firstPaymentDate: '',
        requireDates: true,
      }),
    ).toEqual({
      ok: true,
      value: {
        name: 'Aksjonærlån',
        lenderName: 'Eier',
        principal: '0.00',
        rate: '0.0000',
        fee: '0.00',
        termMonths: null,
      },
    });

    expect(validatePositiveAmountInput('-0').ok).toBe(false);
    expect(validatePositiveAmountInput('25 000,00')).toEqual({ ok: true, value: '25000.00' });

    expect(validateDividendFormInput({ yearRaw: '2026.5', amountRaw: '10000' }).ok).toBe(false);
    expect(validateDividendFormInput({ yearRaw: '2026', amountRaw: '100 000,50' })).toEqual({
      ok: true,
      value: { fiscalYear: 2026, totalAmount: '100000.50' },
    });
  });
});

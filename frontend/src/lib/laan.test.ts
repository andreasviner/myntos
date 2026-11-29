import { describe, expect, it } from 'vitest';
import type { LedgerAccount } from './api';
import {
  canBookDrawdown,
  canBookInstalment,
  canDeleteDividend,
  canDeleteLoan,
  canReverseDividendProvision,
  defaultLiabilityAccountFor,
  defaultProvisionDate,
  dividendKindLabel,
  dividendStatusLabel,
  dividendStatusTone,
  eligibleLoanAccounts,
  formatInterestRate,
  initialTabFromHash,
  loanEventTypeLabel,
  loanStatusLabel,
  loanStatusTone,
  loanTypeLabel,
  loanVoucherUrl,
  repaymentTypeLabel,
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
    expect(loanStatusLabel('aktiv')).toBe('Aktivt');
    expect(loanStatusLabel('nedbetalt')).toBe('Nedbetalt');
    expect(loanStatusTone('nedbetalt')).toBe('ok');
    expect(loanStatusTone('aktiv')).toBe('warn');
    expect(loanStatusTone('avsluttet')).toBe('muted');
    expect(loanEventTypeLabel('utbetaling')).toBe('Utbetaling');
    expect(loanEventTypeLabel('termin')).toBe('Termin');
    expect(loanEventTypeLabel('ekstra_avdrag')).toBe('Ekstra avdrag');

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

    const chart: LedgerAccount[] = [
      makeAccount('1920', 'Bankinnskudd', 'eiendel'),
      makeAccount('2220', 'Gjeld til kredittinstitusjoner', 'gjeld'),
      makeAccount('2280', 'Ansvarlig lånekapital', 'gjeld'),
      makeAccount('2400', 'Leverandørgjeld', 'gjeld'),
      makeAccount('2800', 'Avsatt utbytte', 'gjeld'),
      makeAccount('2295', 'Deaktivert lån', 'gjeld', false),
    ];
    const options = eligibleLoanAccounts(chart);
    expect(options.map((o) => o.number)).toEqual(['2220', '2240', '2255', '2290', '2380', '2280']);
    expect(options.find((o) => o.number === '2220')?.autoCreate).toBe(false);
    expect(options.find((o) => o.number === '2255')?.autoCreate).toBe(true);
    expect(options.find((o) => o.number === '2280')?.autoCreate).toBe(false);
  });

  it('evaluates loan and dividend action eligibility and voucher links', () => {
    expect(loanVoucherUrl('2026-03-15', '2026-0002')).toBe(
      '/bilag/?aar=2026&journal=LAAN&sok=2026-0002',
    );
    expect(formatInterestRate('5.7500')).toContain('5,75');
    expect(initialTabFromHash('#utbytte')).toBe('utbytte');
    expect(initialTabFromHash('#laan')).toBe('laan');
    expect(initialTabFromHash('')).toBe('laan');

    expect(canDeleteLoan({ events: [], drawdown_transaction_id: null })).toBe(true);
    expect(canDeleteLoan({ events: [], drawdown_transaction_id: 9 })).toBe(false);
    expect(canBookDrawdown({ drawdown_booked: false, status: 'aktiv' })).toBe(true);
    expect(canBookDrawdown({ drawdown_booked: true, status: 'aktiv' })).toBe(false);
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
});

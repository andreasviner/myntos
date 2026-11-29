import { describe, expect, it } from 'vitest';
import type { LedgerAccount } from './api';
import {
  accrualKindLabel,
  accrualStatusLabel,
  accrualStatusTone,
  canCancelSchedule,
  canReverseSchedule,
  currentYearMonth,
  defaultBalanceAccountFor,
  eligibleBalanceAccounts,
  eligibleResultAccounts,
  formatPeriodMonth,
  installmentStatusLabel,
  voucherUrl,
} from './periodisering';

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

describe('periodisering helpers', () => {
  it('formats Norwegian labels and tones for kinds and statuses', () => {
    expect(accrualKindLabel('forskuddsbetalt_kostnad')).toBe('Forskuddsbetalt kostnad');
    expect(accrualKindLabel('forskuddsfakturert_inntekt')).toBe('Forskuddsfakturert inntekt');
    expect(accrualStatusLabel('aktiv')).toBe('Aktiv');
    expect(accrualStatusLabel('fullfort')).toBe('Fullført');
    expect(accrualStatusLabel('avbrutt')).toBe('Avbrutt');
    expect(accrualStatusLabel('reversert')).toBe('Reversert');
    expect(accrualStatusTone('fullfort')).toBe('ok');
    expect(accrualStatusTone('aktiv')).toBe('warn');
    expect(accrualStatusTone('avbrutt')).toBe('muted');
    expect(accrualStatusTone('reversert')).toBe('danger');
    expect(installmentStatusLabel('planlagt')).toBe('Planlagt');
    expect(installmentStatusLabel('bokfort')).toBe('Bokført');
  });

  it('formats periods and defaults cleanly', () => {
    expect(formatPeriodMonth(2026, 1)).toBe('Januar 2026');
    expect(formatPeriodMonth(2026, 12)).toBe('Desember 2026');
    expect(currentYearMonth('2026-11-29')).toBe('2026-11');
    expect(defaultBalanceAccountFor('forskuddsbetalt_kostnad')).toBe('1700');
    expect(defaultBalanceAccountFor('forskuddsfakturert_inntekt')).toBe('2970');
  });

  it('filters eligible result accounts by kind and excludes closing/inactive accounts', () => {
    const chart: LedgerAccount[] = [
      makeAccount('3000', 'Salgsinntekt', 'inntekt'),
      makeAccount('6300', 'Leie av lokaler', 'kostnad'),
      makeAccount('7500', 'Forsikringspremie', 'kostnad'),
      makeAccount('7790', 'Gammel kostnad', 'kostnad', false),
      makeAccount('8300', 'Betalbar skatt', 'kostnad'),
      makeAccount('8800', 'Årsresultat', 'kostnad'),
    ];
    expect(eligibleResultAccounts(chart, 'forskuddsbetalt_kostnad').map((a) => a.number)).toEqual([
      '6300',
      '7500',
    ]);
    expect(
      eligibleResultAccounts(chart, 'forskuddsfakturert_inntekt').map((a) => a.number),
    ).toEqual(['3000']);
  });

  it('proposes default balance accounts first and flags auto-created ones', () => {
    const chart: LedgerAccount[] = [
      makeAccount('1250', 'Inventar og utstyr', 'eiendel'),
      makeAccount('1500', 'Kundefordringer', 'eiendel'),
      makeAccount('1920', 'Bankinnskudd', 'eiendel'),
      makeAccount('2400', 'Leverandørgjeld', 'gjeld'),
      makeAccount('2900', 'Forskudd fra kunder', 'gjeld'),
      makeAccount('2960', 'Påløpte kostnader', 'gjeld'),
    ];

    const costOptions = eligibleBalanceAccounts(chart, 'forskuddsbetalt_kostnad');
    expect(costOptions[0]).toEqual({
      number: '1700',
      description: 'Forskuddsbetalte kostnader',
      autoCreate: true,
    });
    expect(costOptions.map((o) => o.number)).toEqual(['1700', '1250']);

    const incomeOptions = eligibleBalanceAccounts(chart, 'forskuddsfakturert_inntekt');
    expect(incomeOptions).toEqual([
      { number: '2970', description: 'Uopptjent inntekt', autoCreate: true },
      { number: '2900', description: 'Forskudd fra kunder', autoCreate: false },
      { number: '2960', description: 'Påløpte kostnader', autoCreate: false },
    ]);
  });

  it('builds /bilag/ URLs and evaluates cancel/reverse eligibility', () => {
    expect(voucherUrl(2026, '2026-0004')).toBe('/bilag/?aar=2026&journal=PERIOD&sok=2026-0004');
    expect(canCancelSchedule({ remaining_count: 3 })).toBe(true);
    expect(canCancelSchedule({ remaining_count: 0 })).toBe(false);
    expect(
      canReverseSchedule({
        posted_count: 0,
        reclassification_transaction_id: 10,
        reclassification_reversal_transaction_id: null,
      }),
    ).toBe(true);
    expect(
      canReverseSchedule({
        posted_count: 0,
        reclassification_transaction_id: 10,
        reclassification_reversal_transaction_id: 11,
      }),
    ).toBe(false);
    expect(
      canReverseSchedule({
        posted_count: 2,
        reclassification_transaction_id: null,
        reclassification_reversal_transaction_id: null,
      }),
    ).toBe(true);
  });
});

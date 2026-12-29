import { describe, expect, it } from 'vitest';
import type { LedgerAccount } from './api';
import {
  accrualKindLabel,
  accrualStatusLabel,
  accrualStatusTone,
  buildAccrualPreviewPayload,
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

  it('validates accrual draft payloads using exact integer øre', () => {
    const base = {
      kind: 'forskuddsbetalt_kostnad' as const,
      description: 'Årsforsikring 2026',
      amountRaw: '12 000,50',
      resultAccount: '7500',
      balanceAccount: '1700',
      startMonth: '2026-01',
      monthsRaw: '12',
      reclassify: true,
      reclassificationDate: '2026-01-01',
      sourceTransactionRaw: '',
      partyIdRaw: '',
      dimensionValueIds: [5],
      note: 'Polise 123',
    };

    const ok = buildAccrualPreviewPayload(base);
    expect(ok).toEqual({
      ok: true,
      payload: {
        kind: 'forskuddsbetalt_kostnad',
        description: 'Årsforsikring 2026',
        total_amount: '12000.50',
        result_account_number: '7500',
        balance_account_number: '1700',
        start_month: '2026-01',
        months: 12,
        for_omklassifisering: true,
        reclassification_date: '2026-01-01',
        source_transaction_id: null,
        party_id: null,
        dimension_value_ids: [5],
        note: 'Polise 123',
      },
    });

    expect(buildAccrualPreviewPayload({ ...base, amountRaw: '0,00' }).ok).toBe(false);
    expect(buildAccrualPreviewPayload({ ...base, amountRaw: '-500' }).ok).toBe(false);
    expect(buildAccrualPreviewPayload({ ...base, monthsRaw: '1' }).ok).toBe(false);
    expect(buildAccrualPreviewPayload({ ...base, monthsRaw: '12abc' }).ok).toBe(false);
    expect(buildAccrualPreviewPayload({ ...base, monthsRaw: '6.5' }).ok).toBe(false);
    expect(buildAccrualPreviewPayload({ ...base, startMonth: '2026-13' }).ok).toBe(false);
    expect(buildAccrualPreviewPayload({ ...base, sourceTransactionRaw: '0' }).ok).toBe(false);
    expect(buildAccrualPreviewPayload({ ...base, sourceTransactionRaw: '42xyz' }).ok).toBe(false);
    const badParty = buildAccrualPreviewPayload({ ...base, partyIdRaw: 'not-a-number' });
    expect(badParty.ok && badParty.payload.party_id).toBeNull();
  });
});

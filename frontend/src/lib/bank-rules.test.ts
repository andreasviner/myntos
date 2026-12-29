import { describe, expect, it } from 'vitest';
import {
  filterAndSortVoucherCandidates,
  fromOre,
  isEligibleOverpaymentAccount,
  suggestAllocation,
  summariseAllocations,
  summariseComposite,
  summariseVoucherMatch,
  toInputAmount,
  toOre,
  validateRuleDraft,
} from './bank-rules';

describe('toOre and fromOre', () => {
  it('parses Norwegian and English decimal strings without float drift', () => {
    expect(toOre('1 234,56')).toBe(123456);
    expect(toOre('0,10')).toBe(10);
    expect(toOre('0,20')).toBe(20);
    expect(toOre('1250.5')).toBe(125050);
    expect(toOre('500')).toBe(50000);
    expect(toOre('-49,95')).toBe(-4995);
    expect(toOre('−49,95')).toBe(-4995);
    expect(toOre('0')).toBe(0);
    expect(toOre('-0,00')).toBe(0);
  });

  it('rejects empty, malformed, or 3-decimal amounts', () => {
    expect(toOre('')).toBeNull();
    expect(toOre('   ')).toBeNull();
    expect(toOre('abc')).toBeNull();
    expect(toOre('12,345')).toBeNull();
    expect(toOre('12,34,56')).toBeNull();
  });

  it('formats øre back into dot-decimal API strings and comma input strings', () => {
    expect(fromOre(123456)).toBe('1234.56');
    expect(fromOre(5)).toBe('0.05');
    expect(fromOre(0)).toBe('0.00');
    expect(fromOre(-50)).toBe('-0.50');
    expect(toInputAmount(123456)).toBe('1234,56');
  });
});

describe('summariseAllocations (1-to-many invoice settlement)', () => {
  it('reaches exact zero difference for multiple invoices down to the øre', () => {
    const result = summariseAllocations('3000.30', [
      { amount: '1 000,10', outstanding: '1000.10' },
      { amount: '2 000,20', outstanding: '2500.00' },
    ]);
    expect(result.isExact).toBe(true);
    expect(result.hasInvalid).toBe(false);
    expect(result.allocatedDecimal).toBe('3000.30');
    expect(result.remainingDecimal).toBe('0.00');
    expect(result.overOutstandingCount).toBe(0);
  });

  it('detects under-allocation and over-allocation', () => {
    const under = summariseAllocations('1000.00', [{ amount: '600,00', outstanding: '600.00' }]);
    expect(under.isExact).toBe(false);
    expect(under.remainingOre).toBe(40000);
    expect(under.remainingDecimal).toBe('400.00');

    const over = summariseAllocations('1000.00', [
      { amount: '700,00', outstanding: '700.00' },
      { amount: '400,00', outstanding: '400.00' },
    ]);
    expect(over.isExact).toBe(false);
    expect(over.remainingOre).toBe(-10000);
    expect(over.remainingDecimal).toBe('-100.00');
  });

  it('flags an allocation exceeding an invoice open balance even if the total matches', () => {
    const result = summariseAllocations('1000.00', [
      { amount: '600,00', outstanding: '500.00' },
      { amount: '400,00', outstanding: '500.00' },
    ]);
    expect(result.remainingOre).toBe(0);
    expect(result.hasInvalid).toBe(true);
    expect(result.overOutstandingCount).toBe(1);
    expect(result.isExact).toBe(false);
  });

  it('requires at least one valid positive allocation', () => {
    expect(summariseAllocations('500.00', []).isExact).toBe(false);
    const zero = summariseAllocations('500.00', [{ amount: '0', outstanding: '500.00' }]);
    expect(zero.hasInvalid).toBe(true);
    expect(zero.isExact).toBe(false);
  });

  it('suggests the lesser of invoice outstanding and remaining bank line', () => {
    expect(suggestAllocation('1200.00', 80000)).toBe('800,00');
    expect(suggestAllocation('450.50', 80000)).toBe('450,50');
    expect(suggestAllocation('450.50', 0)).toBe('450,50');
  });

  it('supports optional customer overpayment remainder when bank line exceeds invoice totals', () => {
    const base = summariseAllocations('5010.00', [
      { amount: '5 000,00', outstanding: '5000.00' },
    ]);
    expect(base.isExact).toBe(false);
    expect(base.remainingOre).toBe(1000);
    expect(base.remainingDecimal).toBe('10.00');
    expect(base.canBookOverpayment).toBe(true);
    expect(base.canSubmit).toBe(false);

    const allowed = summariseAllocations(
      '5010.00',
      [{ amount: '5 000,00', outstanding: '5000.00' }],
      { allowOverpayment: true },
    );
    expect(allowed.isExact).toBe(false);
    expect(allowed.canBookOverpayment).toBe(true);
    expect(allowed.canSubmit).toBe(true);

    // Invalid row (exceeding invoice outstanding) still blocks submission even with allowOverpayment.
    const invalid = summariseAllocations(
      '5010.00',
      [{ amount: '5 005,00', outstanding: '5000.00' }],
      { allowOverpayment: true },
    );
    expect(invalid.hasInvalid).toBe(true);
    expect(invalid.canBookOverpayment).toBe(false);
    expect(invalid.canSubmit).toBe(false);

    // Negative remaining (over-allocated) cannot book overpayment.
    const overAllocated = summariseAllocations(
      '4000.00',
      [{ amount: '4 500,00', outstanding: '5000.00' }],
      { allowOverpayment: true },
    );
    expect(overAllocated.remainingOre).toBe(-50000);
    expect(overAllocated.canBookOverpayment).toBe(false);
    expect(overAllocated.canSubmit).toBe(false);
  });
});

describe('summariseComposite (bank-line-to-composite split)', () => {
  it('balances a farm milk settlement mixing inn and ut lines to the exact øre', () => {
    const summary = summariseComposite('6800.00', 'inn', [
      { direction: 'inn', grossAmount: '12 500,00' },
      { direction: 'ut', grossAmount: '100,00' },
      { direction: 'ut', grossAmount: '600,00' },
      { direction: 'ut', grossAmount: '5 000,00' },
    ]);
    expect(summary.isExact).toBe(true);
    expect(summary.hasInvalid).toBe(false);
    expect(summary.netSignedOre).toBe(680000);
    expect(summary.diffOre).toBe(0);
    expect(summary.netDecimal).toBe('6800.00');
  });

  it('balances a Vipps/Stripe payout less card fee with øre precision', () => {
    const summary = summariseComposite('1228.12', 'inn', [
      { direction: 'inn', grossAmount: '1250,00' },
      { direction: 'ut', grossAmount: '21,88' },
    ]);
    expect(summary.isExact).toBe(true);
    expect(summary.diffOre).toBe(0);
  });

  it('balances an outgoing bank line split across two expense lines', () => {
    const summary = summariseComposite('1500.00', 'ut', [
      { direction: 'ut', grossAmount: '1000,00' },
      { direction: 'ut', grossAmount: '500,00' },
    ]);
    expect(summary.isExact).toBe(true);
    expect(summary.targetSignedOre).toBe(-150000);
    expect(summary.netSignedOre).toBe(-150000);
  });

  it('refuses fewer than 2 lines or wrong sign', () => {
    const single = summariseComposite('1000.00', 'inn', [
      { direction: 'inn', grossAmount: '1000,00' },
    ]);
    expect(single.isExact).toBe(false);

    const wrongSide = summariseComposite('1000.00', 'ut', [
      { direction: 'inn', grossAmount: '1500,00' },
      { direction: 'ut', grossAmount: '500,00' },
    ]);
    expect(wrongSide.isExact).toBe(false);
    expect(wrongSide.diffOre).toBe(-200000);
  });
});

describe('summariseVoucherMatch (single and multi-voucher bank matching)', () => {
  it('accepts one or more vouchers summing to the bank line to the exact øre', () => {
    const exact = summariseVoucherMatch('2500.30', ['1000.10', '1500.20']);
    expect(exact.isExact).toBe(true);
    expect(exact.selectedCount).toBe(2);
    expect(exact.selectedDecimal).toBe('2500.30');
    expect(exact.remainingOre).toBe(0);
    expect(exact.remainingDecimal).toBe('0.00');

    const single = summariseVoucherMatch('2500.30', ['2500.30']);
    expect(single.isExact).toBe(true);
    expect(single.selectedCount).toBe(1);
    expect(single.remainingOre).toBe(0);

    const empty = summariseVoucherMatch('2500.30', []);
    expect(empty.isExact).toBe(false);
    expect(empty.selectedCount).toBe(0);

    const short = summariseVoucherMatch('2500.30', ['1000.10', '1500.10']);
    expect(short.isExact).toBe(false);
    expect(short.remainingOre).toBe(10);
    expect(short.remainingDecimal).toBe('0.10');

    const over = summariseVoucherMatch('2500.30', ['1000.10', '1600.20']);
    expect(over.isExact).toBe(false);
    expect(over.remainingOre).toBe(-10000);
    expect(over.remainingDecimal).toBe('-100.00');
  });
});

describe('filterAndSortVoucherCandidates', () => {
  const candidates = [
    {
      voucher_id: 1,
      voucher_no: '2026-0010',
      occurred_on: '2026-03-01',
      description: 'Annet bilag',
      amount: '400.00',
      direction: 'ut' as const,
      bank_account: '1920',
      party_name: 'Alfa AS',
    },
    {
      voucher_id: 2,
      voucher_no: '2026-0002',
      occurred_on: '2026-01-15',
      description: 'Leverandørgjeld avvikende dato',
      amount: '1250.00',
      direction: 'ut' as const,
      bank_account: '1920',
      party_name: 'Beta Leverandør AS',
    },
    {
      voucher_id: 3,
      voucher_no: '2026-0001',
      occurred_on: '2026-01-10',
      description: 'Delbeløp',
      amount: '850.00',
      direction: 'ut' as const,
      bank_account: '2390',
      party_name: null,
    },
  ];

  it('places exact-amount matches first and filters by voucher no, text, date, or amount', () => {
    const sorted = filterAndSortVoucherCandidates(candidates, '1250.00', '');
    expect(sorted.map((c) => c.voucher_id)).toEqual([2, 1, 3]);

    expect(
      filterAndSortVoucherCandidates(candidates, '1250.00', '15.01.2026').map((c) => c.voucher_id),
    ).toEqual([2]);
    expect(
      filterAndSortVoucherCandidates(candidates, '1250.00', '1250,00').map((c) => c.voucher_id),
    ).toEqual([2]);
    expect(
      filterAndSortVoucherCandidates(candidates, '1250.00', '2026-0010').map((c) => c.voucher_id),
    ).toEqual([1]);
    expect(filterAndSortVoucherCandidates(candidates, '1250.00', 'ikke-funnet')).toEqual([]);
  });
});

describe('rule helpers and validation', () => {
  it('validates bank rule drafts against backend invariants', () => {
    expect(
      validateRuleDraft({
        name: '',
        matchText: 'gebyr',
        matchCounterparty: '',
        minAmount: '',
        maxAmount: '',
        typeCode: 'bankgebyr',
        typeDirection: 'ut',
        ruleDirection: 'ut',
      }).error,
    ).toMatch(/navn/i);

    expect(
      validateRuleDraft({
        name: 'Gebyr',
        matchText: '',
        matchCounterparty: '',
        minAmount: '',
        maxAmount: '',
        typeCode: 'bankgebyr',
        typeDirection: 'ut',
        ruleDirection: 'ut',
      }).error,
    ).toMatch(/tekstfilter/i);

    expect(
      validateRuleDraft({
        name: 'Gebyr',
        matchText: 'gebyr',
        matchCounterparty: '',
        minAmount: '',
        maxAmount: '',
        typeCode: 'bankgebyr',
        typeDirection: 'ut',
        ruleDirection: 'inn',
      }).error,
    ).toMatch(/motsatt vei/i);

    expect(
      validateRuleDraft({
        name: 'Gebyr',
        matchText: 'gebyr',
        matchCounterparty: '',
        minAmount: '500,00',
        maxAmount: '100,00',
        typeCode: 'bankgebyr',
        typeDirection: 'ut',
        ruleDirection: 'ut',
      }).error,
    ).toMatch(/større enn maksbeløpet/i);

    const ok = validateRuleDraft({
      name: 'Bankgebyr',
      matchText: 'gebyr',
      matchCounterparty: '',
      minAmount: '1,50',
      maxAmount: '250,00',
      typeCode: 'bankgebyr',
      typeDirection: 'ut',
      ruleDirection: 'ut',
    });
    expect(ok).toEqual({ error: null, minAmount: '1.50', maxAmount: '250.00' });
  });
});

describe('malformed target / row guards and overpayment account eligibility', () => {
  it('refuses invalid or zero target amounts across allocation, composite, and voucher summaries', () => {
    const allocInvalidTarget = summariseAllocations('0.00', [
      { amount: '100.00', outstanding: '100.00' },
    ]);
    expect(allocInvalidTarget.hasInvalid).toBe(true);
    expect(allocInvalidTarget.canSubmit).toBe(false);

    const allocBadOutstanding = summariseAllocations('100.00', [
      { amount: '100.00', outstanding: 'invalid' },
    ]);
    expect(allocBadOutstanding.hasInvalid).toBe(true);
    expect(allocBadOutstanding.isExact).toBe(false);

    const compInvalidTarget = summariseComposite('bad', 'inn', [
      { direction: 'inn', grossAmount: '100.00' },
      { direction: 'ut', grossAmount: '100.00' },
    ]);
    expect(compInvalidTarget.hasInvalid).toBe(true);
    expect(compInvalidTarget.isExact).toBe(false);

    const voucherWithMalformed = summariseVoucherMatch('100.00', ['100.00', 'bad']);
    expect(voucherWithMalformed.isExact).toBe(false);

    const voucherZeroTarget = summariseVoucherMatch('0.00', ['0.00']);
    expect(voucherZeroTarget.isExact).toBe(false);
  });

  it('blocks credit card liability (2385), bank/VAT accounts, and locked closing accounts from overpayment selection', () => {
    const companyBankGls = new Set(['1920', '1921', '2390']);
    for (const blocked of [
      '1500',
      '1900',
      '1920',
      '1921',
      '1950',
      '1960',
      '2050',
      '2060',
      '2080',
      '2385',
      '2390',
      '2400',
      '2500',
      '2700',
      '2740',
      '8300',
      '8320',
      '8800',
      '8960',
      '8990',
      '',
    ]) {
      expect(isEligibleOverpaymentAccount(blocked, companyBankGls), blocked).toBe(false);
    }
    for (const allowed of ['2900', '7740', '3900', '8079']) {
      expect(isEligibleOverpaymentAccount(allowed, companyBankGls), allowed).toBe(true);
    }
  });

  it('keeps 1-øre exactness via BigInt accumulation even when totals exceed Number.MAX_SAFE_INTEGER', () => {
    const big = '90000000000000.00'; // 9e15 øre (just under MAX_SAFE_INTEGER)
    const allocOffByOneOre = summariseAllocations('180000000000000.01', [
      { amount: big, outstanding: big },
      { amount: big, outstanding: big },
    ]);
    expect(allocOffByOneOre.isExact).toBe(false);
    expect(allocOffByOneOre.remainingDecimal).toBe('0.01');

    const allocExact = summariseAllocations('180000000000000.01', [
      { amount: big, outstanding: big },
      { amount: '90000000000000.01', outstanding: '90000000000000.01' },
    ]);
    expect(allocExact.isExact).toBe(true);
    expect(allocExact.remainingDecimal).toBe('0.00');

    const compOffByOneOre = summariseComposite('180000000000000.01', 'inn', [
      { direction: 'inn', grossAmount: big },
      { direction: 'inn', grossAmount: big },
    ]);
    expect(compOffByOneOre.isExact).toBe(false);
    expect(compOffByOneOre.diffDecimal).toBe('0.01');

    const voucherOffByOneOre = summariseVoucherMatch('180000000000000.01', [big, big]);
    expect(voucherOffByOneOre.isExact).toBe(false);
    expect(voucherOffByOneOre.remainingDecimal).toBe('0.01');
  });
});

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  collectManualVoucherInput,
  formatManualBalanceText,
  formatNonZeroAmount,
  formatTypedAmount,
  normaliseManualAmount,
  summarizeManualLinesBalance,
} from './manuelt_bilag_helpers';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('manuelt_bilag_helpers decimal and BigInt balance checks', () => {
  it('formats zero and negative-zero amounts cleanly without float conversion', () => {
    expect(formatNonZeroAmount('0')).toBe('');
    expect(formatNonZeroAmount('0.00')).toBe('');
    expect(formatNonZeroAmount('-0.00')).toBe('');
    expect(formatNonZeroAmount('1250.50')).toContain('1');

    expect(formatTypedAmount(undefined)).toBe('');
    expect(formatTypedAmount('0.00')).toBe('');
    expect(formatTypedAmount('-0.00')).toBe('');
    expect(formatTypedAmount('1250.50')).toBe('1250,50');
  });

  it('normalises Norwegian amounts and collapses -0 / 0,00 to canonical 0', () => {
    expect(normaliseManualAmount('')).toBe('0');
    expect(normaliseManualAmount('0,00')).toBe('0');
    expect(normaliseManualAmount('-0')).toBe('0');
    expect(normaliseManualAmount('-0,00')).toBe('0');
    expect(normaliseManualAmount('1 234,56')).toBe('1234.56');
    expect(normaliseManualAmount('abc')).toBeNull();
  });

  it('computes exact BigInt øre balance with zero float drift (0.10 + 0.20 === 0.30)', () => {
    const summary = summarizeManualLinesBalance([
      { debit: '0,10', credit: '' },
      { debit: '0,20', credit: '-0,00' },
      { debit: '', credit: '0,30' },
    ]);
    expect(summary.totalDebitOre).toBe(30n);
    expect(summary.totalCreditOre).toBe(30n);
    expect(summary.differenceOre).toBe(0n);
    expect(summary.totalDebit).toBe('0.30');
    expect(summary.totalCredit).toBe('0.30');
    expect(summary.balanced).toBe(true);
    expect(summary.hasNegative).toBe(false);
    expect(summary.hasBothSides).toBe(false);
    expect(summary.hasUnreadable).toBe(false);

    const formatted = formatManualBalanceText(summary);
    expect(formatted?.tone).toBe('ok');
    expect(formatted?.text).toContain('I balanse');
    expect(formatted?.text).not.toContain('\u2014');
  });

  it('flags unbalanced totals, negative values, both-sided lines, and unreadable amounts', () => {
    const unbalanced = summarizeManualLinesBalance([
      { debit: '1 000,00', credit: '' },
      { debit: '', credit: '999,99', taxCode: '1' },
    ]);
    expect(unbalanced.balanced).toBe(false);
    expect(unbalanced.difference).toBe('0.01');
    expect(unbalanced.hasVatCodes).toBe(true);
    const unbalancedText = formatManualBalanceText(unbalanced);
    expect(unbalancedText?.tone).toBe('warn');
    expect(unbalancedText?.text).toContain('Differanse');
    expect(unbalancedText?.text).toContain('mva-linjer');

    const negative = summarizeManualLinesBalance([
      { debit: '-100,00', credit: '' },
      { debit: '', credit: '-100,00' },
    ]);
    expect(negative.hasNegative).toBe(true);
    expect(negative.balanced).toBe(false);
    expect(formatManualBalanceText(negative)?.tone).toBe('error');

    const bothSides = summarizeManualLinesBalance([{ debit: '50', credit: '50' }]);
    expect(bothSides.hasBothSides).toBe(true);
    expect(bothSides.balanced).toBe(false);
    expect(formatManualBalanceText(bothSides)?.tone).toBe('warn');

    const unreadable = summarizeManualLinesBalance([{ debit: 'tolv', credit: '' }]);
    expect(unreadable.hasUnreadable).toBe(true);
    expect(formatManualBalanceText(unreadable)?.tone).toBe('error');

    // Empty form returns null (nothing shown).
    expect(formatManualBalanceText(summarizeManualLinesBalance([{ debit: '', credit: '' }]))).toBeNull();
  });

  it('formats balance summary in English without em dashes', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    const balanced = summarizeManualLinesBalance([
      { debit: '250.00', credit: '' },
      { debit: '', credit: '250.00', taxCode: '3' },
    ]);
    const formatted = formatManualBalanceText(balanced);
    expect(formatted?.tone).toBe('ok');
    expect(formatted?.text).toContain('Balanced');
    expect(formatted?.text).toContain('VAT lines are calculated on validation');
    expect(formatted?.text).not.toContain('\u2014');
  });

  it('collectManualVoucherInput skips blank rows with -0 / 0,00 and normalises -0 to 0', () => {
    const makeRow = (fields: {
      account: string;
      description?: string;
      debit: string;
      credit: string;
      party?: string;
      tax?: string;
      dimensions?: string;
    }) => ({
      dataset: { dimensions: fields.dimensions ?? '[]' },
      querySelector: (selector: string) => {
        if (selector === '.account') return { value: fields.account };
        if (selector === '.description') return { value: fields.description ?? '' };
        if (selector === '.debit') return { value: fields.debit };
        if (selector === '.credit') return { value: fields.credit };
        if (selector === '.party') return { value: fields.party ?? '' };
        if (selector === '.tax') return { value: fields.tax ?? '' };
        return null;
      },
    });

    const tbody = {
      querySelectorAll: () => [
        makeRow({ account: '', debit: '-0,00', credit: '0,00' }),
        makeRow({
          account: '6810',
          description: 'Programvare',
          debit: '1 250,00',
          credit: '-0',
          tax: '1',
          dimensions: '[3]',
        }),
        makeRow({
          account: '1920',
          debit: '',
          credit: '1 250,00',
          dimensions: 'corrupt-json',
        }),
      ],
    } as unknown as ParentNode;

    const result = collectManualVoucherInput(tbody, '2026-12-31', 'Test', 'Begrunnelse');
    expect(typeof result).toBe('object');
    if (typeof result !== 'string') {
      expect(result.lines).toHaveLength(2);
      expect(result.lines[0]).toEqual({
        account_number: '6810',
        debit: '1250.00',
        credit: '0',
        description: 'Programvare',
        party_id: null,
        tax_code: '1',
        dimension_value_ids: [3],
      });
      expect(result.lines[1]?.dimension_value_ids).toEqual([]);
    }
  });
});

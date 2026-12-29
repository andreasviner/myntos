import { describe, expect, it } from 'vitest';
import { API_BASE_URL, type EligibleBudgetAccount, type VarianceFigure } from './api';
import { budgetCsvUrlV2, budgetPdfUrlV2 } from './api_budsjett_v2';
import {
  computeDraftTotals,
  diffDecimals,
  editableValue,
  emptyDraftRow,
  formatPercent,
  formatSignedKroner,
  fromOre,
  splitAnnualDecimal,
  sumDecimals,
  toOre,
  varianceTone,
  yearOptions,
} from './budsjett';

describe('budsjett exact øre arithmetic', () => {
  it('parses Norwegian and canonical decimal inputs into exact øre', () => {
    expect(toOre('1 234,56')).toBe(123456n);
    expect(toOre('−500,05')).toBe(-50005n);
    expect(toOre('100000.00')).toBe(10000000n);
    expect(toOre('')).toBe(0n);
    expect(toOre('-0.00')).toBe(0n);
    expect(toOre('abc')).toBeNull();
    expect(fromOre(123456n)).toBe('1234.56');
    expect(fromOre(-5n)).toBe('-0.05');
  });

  it('splits annual amounts evenly across 12 months with exact remainder in December', () => {
    const parts = splitAnnualDecimal('100,00');
    expect(parts).not.toBeNull();
    expect(parts).toHaveLength(12);
    expect(parts!.slice(0, 11)).toEqual(Array(11).fill('8.33'));
    expect(parts![11]).toBe('8.37');
    expect(sumDecimals(parts!)).toBe('100.00');

    const big = splitAnnualDecimal('100000');
    expect(big![0]).toBe('8333.33');
    expect(big![11]).toBe('8333.37');
    expect(sumDecimals(big!)).toBe('100000.00');

    // Half-up tie check matches Python Decimal ROUND_HALF_UP
    const tie = splitAnnualDecimal('0,06');
    expect(tie![0]).toBe('0.01');
    expect(tie![11]).toBe('-0.05');
    expect(sumDecimals(tie!)).toBe('0.06');

    const neg = splitAnnualDecimal('-100000');
    expect(neg![0]).toBe('-8333.33');
    expect(neg![11]).toBe('-8333.37');
    expect(sumDecimals(neg!)).toBe('-100000.00');

    expect(splitAnnualDecimal('ikke-tall')).toBeNull();
  });

  it('computes exact draft totals across income and cost rows', () => {
    const incAcc: EligibleBudgetAccount = {
      account_number: '3000',
      description: 'Salgsinntekt',
      side: 'inntekt',
      group_key: 'salgsinntekter',
      group_label: 'Salgsinntekter',
      is_active: true,
    };
    const costAcc: EligibleBudgetAccount = {
      account_number: '4000',
      description: 'Varekjøp',
      side: 'kostnad',
      group_key: 'varekostnad',
      group_label: 'Varekjøp',
      is_active: true,
    };

    const r1 = emptyDraftRow(incAcc);
    r1.maneder = splitAnnualDecimal('120000')!;
    const r2 = emptyDraftRow(costAcc);
    r2.maneder[0] = '2500.50';
    r2.maneder[11] = '1499.50';

    const totals = computeDraftTotals([r1, r2]);
    expect(totals.totalInntekter).toBe('120000.00');
    expect(totals.totalKostnader).toBe('4000.00');
    expect(totals.totalResultat).toBe('116000.00');
    expect(totals.monthlyResultat[0]).toBe('7499.50');
    expect(totals.monthlyResultat[11]).toBe('8500.50');
    expect(diffDecimals('10.10', '0.20')).toBe('9.90');
  });
});

describe('budsjett display helpers', () => {
  it('formats signed kroner, percentages, editable cells, tones, and year options', () => {
    expect(formatSignedKroner('10000.00')).toMatch(/^\+10.000,00.kr$/);
    expect(formatSignedKroner('-3000.00')).toMatch(/^−3.000,00.kr$/);
    expect(formatSignedKroner('0.00')).toMatch(/^0,00.kr$/);

    expect(formatPercent('9.1')).toBe('+9,1 %');
    expect(formatPercent('+9.1')).toBe('+9,1 %');
    expect(formatPercent('-12.5')).toBe('−12,5 %');
    expect(formatPercent('0.0')).toBe('0,0 %');
    expect(formatPercent('-0.00')).toBe('0,0 %');
    expect(formatPercent(null)).toBe('-');

    expect(editableValue('0.00')).toBe('');
    expect(editableValue('12000.00')).toBe('12000');
    expect(editableValue('12000.50')).toBe('12000,50');

    const fig = (avvik_kr: string, gunstig: boolean): VarianceFigure => ({
      budsjett: '100.00',
      regnskap: '100.00',
      avvik_kr,
      avvik_prosent: null,
      gunstig,
    });
    expect(varianceTone(fig('0.00', true))).toBe('neutral');
    expect(varianceTone(fig('10.00', true))).toBe('ok');
    expect(varianceTone(fig('10.00', false))).toBe('warn');

    expect(yearOptions(2026, [2024, 2026], [2025, 2026])).toEqual([2027, 2026, 2025, 2024]);
  });

  it('builds budget PDF and CSV export URLs against API_BASE_URL with scope parameters', () => {
    const scope = { scenario: 'Optimistisk', budget_kind: 'likviditet' as const, dimension_value_id: 7 };
    const pdf = budgetPdfUrlV2(42, 2026, 6, scope);
    const csv = budgetCsvUrlV2(42, 2026, 6, scope);
    expect(pdf).toBe(
      `${API_BASE_URL}/api/v1/companies/42/budsjett/2026/pdf?scenario=Optimistisk&budget_kind=likviditet&dimension_value_id=7&tom_maned=6`,
    );
    expect(csv).toBe(
      `${API_BASE_URL}/api/v1/companies/42/budsjett/2026/csv?scenario=Optimistisk&budget_kind=likviditet&dimension_value_id=7&tom_maned=6`,
    );
  });
});

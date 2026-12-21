import { describe, expect, it } from 'vitest';
import {
  ALL_PROVIDER_CHOICE_LABELS,
  ALL_PROVIDER_LABELS,
  availableSalesTaxCodes,
  bilagUrl,
  computeZReportBalance,
  decimalToOre,
  defaultIncomeAccountForTaxCode,
  isVatActiveOn,
  oreToDecimal,
} from './oppgjor';

describe('decimalToOre and oreToDecimal', () => {
  it('parses Norwegian and English decimals without float rounding drift', () => {
    expect(decimalToOre('1 234,50')).toBe(123450);
    expect(decimalToOre('1.234,50')).toBe(123450);
    expect(decimalToOre('1234.50')).toBe(123450);
    expect(decimalToOre('0,10')).toBe(10);
    expect(decimalToOre('0.20')).toBe(20);
    expect(decimalToOre('500')).toBe(50000);
    expect(decimalToOre('0,5')).toBe(50);
    expect(decimalToOre('')).toBe(0);
    expect(decimalToOre('-12,34')).toBe(-1234);
    expect(decimalToOre('abc')).toBeNull();
    expect(decimalToOre('12,345')).toBeNull();
  });

  it('formats integer øre back to canonical API decimal strings', () => {
    expect(oreToDecimal(0)).toBe('0.00');
    expect(oreToDecimal(5)).toBe('0.05');
    expect(oreToDecimal(123450)).toBe('1234.50');
    expect(oreToDecimal(-250)).toBe('-2.50');
  });
});

describe('computeZReportBalance', () => {
  it('detects exact balance including classic float-hazard values', () => {
    const result = computeZReportBalance(['0,10', '0,20', '1 250,00'], ['1 250,30']);
    expect(result.status).toBe('balanced');
    expect(result.totalSalesOre).toBe(125030);
    expect(result.totalPaymentsOre).toBe(125030);
    expect(result.varianceOre).toBe(0);
    expect(result.varianceAccount).toBeNull();
    expect(result.totalSalesDecimal).toBe('1250.30');
  });

  it('flags shortage (kassamanko) to account 7790 when payments are below sales', () => {
    const result = computeZReportBalance(['2 500,00', '500,00'], ['1 000,00', '1 985,50']);
    expect(result.status).toBe('shortage');
    expect(result.varianceOre).toBe(-1450);
    expect(result.varianceDecimal).toBe('-14.50');
    expect(result.absVarianceDecimal).toBe('14.50');
    expect(result.varianceAccount).toBe('7790');
  });

  it('flags overage (kassaoverskudd) to account 3900 when payments exceed sales', () => {
    const result = computeZReportBalance(['1 000,00'], ['1 012,00']);
    expect(result.status).toBe('overage');
    expect(result.varianceOre).toBe(1200);
    expect(result.varianceDecimal).toBe('12.00');
    expect(result.absVarianceDecimal).toBe('12.00');
    expect(result.varianceAccount).toBe('3900');
  });

  it('handles empty and malformed rows cleanly', () => {
    expect(computeZReportBalance(['', ' '], ['']).status).toBe('empty');
    expect(computeZReportBalance(['100,00'], ['-50,00']).status).toBe('invalid');
    expect(computeZReportBalance(['ikke-tall'], ['100,00']).status).toBe('invalid');
  });
});

describe('VAT helpers and account defaults', () => {
  it('filters tax codes based on VAT registration date window (from and until)', () => {
    expect(
      isVatActiveOn(
        { vat_registered: false, vat_registered_from: null, vat_registered_until: null },
        '2026-06-01',
      ),
    ).toBe(false);
    expect(
      isVatActiveOn(
        { vat_registered: true, vat_registered_from: '2026-07-01', vat_registered_until: null },
        '2026-06-01',
      ),
    ).toBe(false);
    expect(
      isVatActiveOn(
        { vat_registered: true, vat_registered_from: '2026-07-01', vat_registered_until: null },
        '2026-07-01',
      ),
    ).toBe(true);

    // Deregistered company with vat_registered_until keeps VAT on or before the end date
    expect(
      isVatActiveOn(
        { vat_registered: false, vat_registered_from: null, vat_registered_until: '2026-06-30' },
        '2026-06-30',
      ),
    ).toBe(true);
    expect(
      isVatActiveOn(
        { vat_registered: false, vat_registered_from: null, vat_registered_until: '2026-06-30' },
        '2026-07-01',
      ),
    ).toBe(false);
    // Both bounds active: [2026-02-01, 2026-06-30]
    const bounded = {
      vat_registered: false,
      vat_registered_from: '2026-02-01',
      vat_registered_until: '2026-06-30',
    };
    expect(isVatActiveOn(bounded, '2026-01-31')).toBe(false);
    expect(isVatActiveOn(bounded, '2026-02-01')).toBe(true);
    expect(isVatActiveOn(bounded, '2026-06-30')).toBe(true);
    expect(isVatActiveOn(bounded, '2026-07-01')).toBe(false);
    // Still vat_registered=true with scheduled deregistration end date
    expect(
      isVatActiveOn(
        { vat_registered: true, vat_registered_from: null, vat_registered_until: '2026-06-30' },
        '2026-07-01',
      ),
    ).toBe(false);
    expect(
      isVatActiveOn(
        { vat_registered: true, vat_registered_from: null, vat_registered_until: '2026-06-30' },
        '2026-06-15',
      ),
    ).toBe(true);

    expect(availableSalesTaxCodes(false).map((o) => o.code)).toEqual(['0']);
    expect(availableSalesTaxCodes(true).map((o) => o.code)).toContain('3');
    expect(availableSalesTaxCodes(true).map((o) => o.code)).toContain('31');
    expect(availableSalesTaxCodes(true).map((o) => o.code)).toContain('33');
  });

  it('picks 3000 for VAT-taxable codes, 3200 for exempt code 6, and 3100 for 0 % / non-VAT codes', () => {
    expect(defaultIncomeAccountForTaxCode('3')).toBe('3000');
    expect(defaultIncomeAccountForTaxCode('31')).toBe('3000');
    expect(defaultIncomeAccountForTaxCode('33')).toBe('3000');
    expect(defaultIncomeAccountForTaxCode('5')).toBe('3100');
    expect(defaultIncomeAccountForTaxCode('6')).toBe('3200');
    expect(defaultIncomeAccountForTaxCode('0')).toBe('3100');
  });

  it('builds bilag filter links safely', () => {
    expect(bilagUrl()).toBe('/bilag/');
    expect(bilagUrl('2026-0042')).toBe('/bilag/?q=2026-0042');
  });

  it('exposes labels for all six supported payment-service providers', () => {
    expect(ALL_PROVIDER_LABELS.zettle).toBe('Zettle (PayPal)');
    expect(ALL_PROVIDER_LABELS.sumup).toBe('SumUp');
    expect(ALL_PROVIDER_LABELS.shopify).toBe('Shopify Payments');
    expect(ALL_PROVIDER_CHOICE_LABELS.auto).toContain('Zettle');
    expect(ALL_PROVIDER_CHOICE_LABELS.auto).toContain('SumUp');
    expect(ALL_PROVIDER_CHOICE_LABELS.auto).toContain('Shopify');
  });
});

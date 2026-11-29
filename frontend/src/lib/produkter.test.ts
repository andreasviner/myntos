import { describe, expect, it } from 'vitest';

import type { Product } from './api';
import {
  filterProducts,
  formatDocumentDiscount,
  productMargin,
  productToInvoiceLine,
  unitCodeForProductUnit,
} from './produkter';

function makeProduct(overrides: Partial<Product> = {}): Product {
  return {
    id: 1,
    product_number: '1001',
    name: 'Konsulenttime',
    description: 'Rådgivning og regnskapsbistand',
    unit: 'time',
    unit_code: 'HUR',
    unit_price: '1250.00',
    cost_price: '500.00',
    tax_code: '3',
    sales_account_number: '3000',
    active: true,
    created_at: '2026-11-29T00:00:00Z',
    updated_at: '2026-11-29T00:00:00Z',
    ...overrides,
  };
}

describe('unitCodeForProductUnit', () => {
  it('maps Norwegian unit names to UN/ECE Rec 20 codes', () => {
    expect(unitCodeForProductUnit('stk')).toBe('EA');
    expect(unitCodeForProductUnit('time')).toBe('HUR');
    expect(unitCodeForProductUnit('mnd')).toBe('MON');
    expect(unitCodeForProductUnit('dag')).toBe('DAY');
    expect(unitCodeForProductUnit('km')).toBe('KMT');
    expect(unitCodeForProductUnit('kg')).toBe('KGM');
  });

  it('passes through known UN/ECE codes and falls back to EA', () => {
    expect(unitCodeForProductUnit('HUR')).toBe('HUR');
    expect(unitCodeForProductUnit('eske')).toBe('EA');
    expect(unitCodeForProductUnit('')).toBe('EA');
  });
});

describe('productMargin', () => {
  it('returns null when cost_price is absent', () => {
    expect(productMargin('1000.00', null)).toBeNull();
    expect(productMargin('1000.00', '')).toBeNull();
  });

  it('computes margin in NOK and percent', () => {
    expect(productMargin('1250.00', '500.00')).toEqual({
      marginNok: 750,
      marginPercent: 60,
    });
  });

  it('returns null percent when unit price is zero', () => {
    expect(productMargin('0.00', '100.00')).toEqual({
      marginNok: -100,
      marginPercent: null,
    });
  });
});

describe('filterProducts', () => {
  const active = makeProduct({ id: 1, product_number: '1001', name: 'Konsulenttime' });
  const inactive = makeProduct({
    id: 2,
    product_number: '1002',
    name: 'Utgått pakke',
    description: null,
    active: false,
  });

  it('hides inactive products by default and includes them when requested', () => {
    expect(filterProducts([active, inactive], '', false)).toEqual([active]);
    expect(filterProducts([active, inactive], '', true)).toEqual([active, inactive]);
  });

  it('matches case-insensitively on number, name, and description', () => {
    expect(filterProducts([active, inactive], '1001', true)).toEqual([active]);
    expect(filterProducts([active, inactive], 'bistand', true)).toEqual([active]);
    expect(filterProducts([active, inactive], 'utgått', true)).toEqual([inactive]);
    expect(filterProducts([active, inactive], 'finnes-ikke', true)).toEqual([]);
  });
});

describe('productToInvoiceLine', () => {
  it('copies product details and revenue account onto an invoice line payload', () => {
    const line = productToInvoiceLine(makeProduct({ sales_account_number: '3100', tax_code: '5' }));
    expect(line).toEqual({
      description: 'Konsulenttime - Rådgivning og regnskapsbistand',
      quantity: '1',
      unit_code: 'HUR',
      unit_price: '1250.00',
      tax_code: '5',
      discount_percent: '0',
      income_account_number: '3100',
    });
  });

  it('uses only the name when description is null', () => {
    const line = productToInvoiceLine(makeProduct({ description: null }));
    expect(line.description).toBe('Konsulenttime');
  });
});

describe('formatDocumentDiscount', () => {
  it('returns null when neither percent nor amount is positive', () => {
    expect(formatDocumentDiscount('0', '0.00')).toBeNull();
    expect(formatDocumentDiscount(undefined, undefined)).toBeNull();
  });

  it('formats percentage and fixed NOK discounts', () => {
    expect(formatDocumentDiscount('12.5', '0.00')).toBe('12,5 % fakturarabatt');
    expect(formatDocumentDiscount('0', '250.00')).toContain('250,00 kr fakturarabatt (eks. mva)');
  });
});

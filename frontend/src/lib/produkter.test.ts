import { describe, expect, it } from 'vitest';

import type { Product } from './api';
import {
  filterProducts,
  parseInvoiceLines,
  productMargin,
  productToInvoiceLine,
  unitCodeForProductUnit,
  unitLabelForCode,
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

describe('unitLabelForCode', () => {
  it('maps UN/ECE Rec 20 codes to readable Norwegian labels', () => {
    expect(unitLabelForCode('HUR')).toBe('time');
    expect(unitLabelForCode('EA')).toBe('stk');
    expect(unitLabelForCode('C62')).toBe('stk');
    expect(unitLabelForCode('MON')).toBe('måned');
    expect(unitLabelForCode('MTK')).toBe('m²');
    expect(unitLabelForCode('hur')).toBe('time');
    expect(unitLabelForCode('XYZ')).toBe('XYZ');
    expect(unitLabelForCode('')).toBe('');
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
  it('avoids float drift, negative zero, and thousands-dot misparsing on 3-decimal API prices', () => {
    const nearZero = productMargin('100.00', '100.004');
    expect(nearZero).not.toBeNull();
    expect(Object.is(nearZero!.marginNok, -0)).toBe(false);
    expect(Object.is(nearZero!.marginPercent, -0)).toBe(false);
    expect(nearZero).toEqual({ marginNok: 0, marginPercent: 0 });

    expect(productMargin('1.500', '0.500')).toEqual({
      marginNok: 1,
      marginPercent: 66.7,
    });
    expect(productMargin('0.30', '0.10')).toEqual({
      marginNok: 0.2,
      marginPercent: 66.7,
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

describe('parseInvoiceLines', () => {
  it('normalises Norwegian decimal commas and spaces while keeping blank descriptions', () => {
    const parsed = parseInvoiceLines([
      {
        description: '',
        quantity: '7,5',
        unit_price: '1 500,50',
        tax_code: '3',
        unit_code: 'HUR',
        discount_percent: '12,5',
        income_account_number: null,
      },
      {
        description: '  Rådgivning  ',
        quantity: '',
        unit_price: '',
        tax_code: '3',
        unit_code: 'EA',
        discount_percent: '',
        income_account_number: '3000',
      },
    ]);
    expect(parsed).toEqual({
      ok: true,
      lines: [
        {
          description: '',
          quantity: '7.5',
          unit_price: '1500.50',
          tax_code: '3',
          unit_code: 'HUR',
          discount_percent: '12.5',
          income_account_number: null,
        },
        {
          description: 'Rådgivning',
          quantity: '1',
          unit_price: '0',
          tax_code: '3',
          unit_code: 'EA',
          discount_percent: '0',
          income_account_number: '3000',
        },
      ],
    });
  });

  it('returns a clear error identifying line number and field for unparseable numbers', () => {
    const badQty = parseInvoiceLines([
      {
        description: 'Timer',
        quantity: 'ti',
        unit_price: '1000',
        tax_code: '3',
        unit_code: 'HUR',
        discount_percent: '0',
        income_account_number: null,
      },
    ]);
    expect(badQty).toEqual({
      ok: false,
      error: { index: 0, field: 'quantity', message: 'Linje 1: antall må være et gyldig tall.' },
    });

    const badPrice = parseInvoiceLines([
      {
        description: 'OK',
        quantity: '1',
        unit_price: '100',
        tax_code: '3',
        unit_code: 'EA',
        discount_percent: '0',
        income_account_number: null,
      },
      {
        description: 'Feil pris',
        quantity: '1',
        unit_price: '1,2,3',
        tax_code: '3',
        unit_code: 'EA',
        discount_percent: '0',
        income_account_number: null,
      },
    ]);
    expect(badPrice).toEqual({
      ok: false,
      error: { index: 1, field: 'unit_price', message: 'Linje 2: pris må være et gyldig tall.' },
    });

    const badDiscount = parseInvoiceLines([
      {
        description: 'Rabatt',
        quantity: '1',
        unit_price: '100',
        tax_code: '3',
        unit_code: 'EA',
        discount_percent: 'fem%',
        income_account_number: null,
      },
    ]);
    expect(badDiscount).toEqual({
      ok: false,
      error: { index: 0, field: 'discount_percent', message: 'Linje 1: rabatt må være et gyldig tall.' },
    });
  });

  it('parses Norwegian thousands-dot unit prices like "1.500" and "100.000" without shrinking them by 1000x', () => {
    const parsed = parseInvoiceLines([
      {
        description: 'Konsulentbistand',
        quantity: '2',
        unit_price: '1.500',
        tax_code: '3',
        unit_code: 'HUR',
        discount_percent: '0',
        income_account_number: null,
      },
      {
        description: 'Årsavtale',
        quantity: '1',
        unit_price: '100.000',
        tax_code: '3',
        unit_code: 'EA',
        discount_percent: '0',
        income_account_number: null,
      },
    ]);
    expect(parsed).toEqual({
      ok: true,
      lines: [
        {
          description: 'Konsulentbistand',
          quantity: '2',
          unit_price: '1500',
          tax_code: '3',
          unit_code: 'HUR',
          discount_percent: '0',
          income_account_number: null,
        },
        {
          description: 'Årsavtale',
          quantity: '1',
          unit_price: '100000',
          tax_code: '3',
          unit_code: 'EA',
          discount_percent: '0',
          income_account_number: null,
        },
      ],
    });
  });
});

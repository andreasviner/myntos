import { afterEach, describe, expect, it, vi } from 'vitest';
import {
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
    expect(Object.is(decimalToOre('-0,00'), 0)).toBe(true);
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

  it('handles empty, malformed, and integer-overflow rows cleanly', () => {
    expect(computeZReportBalance(['', ' '], ['']).status).toBe('empty');
    expect(computeZReportBalance(['100,00'], ['-50,00']).status).toBe('invalid');
    expect(computeZReportBalance(['ikke-tall'], ['100,00']).status).toBe('invalid');
    // Two safe-integer amounts whose sum exceeds Number.MAX_SAFE_INTEGER must not silently drift.
    expect(
      computeZReportBalance(['90071992547400.00', '90071992547400.00'], ['100.00']).status,
    ).toBe('invalid');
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
});

describe('listSupplierInvoicesFx pagination options', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('forwards optional limit and offset query params while remaining backwards-compatible', async () => {
    vi.resetModules();
    const store = new Map<string, string>([
      ['myntos.company', JSON.stringify({ id: 12, name: 'Test AS', verified: true })],
    ]);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, val: string) => {
        store.set(key, val);
      },
      removeItem: (key: string) => {
        store.delete(key);
      },
    });
    const urls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: string | URL | Request) => {
        urls.push(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url);
        return new Response(
          JSON.stringify({
            company_id: 12,
            unpaid_total: '0.00',
            unpaid_count: 0,
            overdue_total: '0.00',
            overdue_count: 0,
            items: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }),
    );

    const { listSupplierInvoicesFx } = await import('./api_valuta_oppgjor');

    await listSupplierInvoicesFx(12, 'ubetalt', null);
    await listSupplierInvoicesFx(12, 'ubetalt', 4, {
      fra: '2026-01-01',
      til: '2026-12-31',
      sok: 'faktura',
      limit: 500,
      offset: 100,
    });
    await listSupplierInvoicesFx(12, 'alle', null, { limit: 250, offset: 0 });

    expect(urls[0]).toMatch(/\/api\/v1\/companies\/12\/leverandorfakturaer\?status=ubetalt$/);
    const url1 = new URL(urls[1]!, 'https://myntos.invalid');
    expect(url1.searchParams.get('status')).toBe('ubetalt');
    expect(url1.searchParams.get('party_id')).toBe('4');
    expect(url1.searchParams.get('fra')).toBe('2026-01-01');
    expect(url1.searchParams.get('til')).toBe('2026-12-31');
    expect(url1.searchParams.get('sok')).toBe('faktura');
    expect(url1.searchParams.get('limit')).toBe('500');
    expect(url1.searchParams.get('offset')).toBe('100');

    const url2 = new URL(urls[2]!, 'https://myntos.invalid');
    expect(url2.searchParams.get('limit')).toBe('250');
    expect(url2.searchParams.has('offset')).toBe(false);
  });
});

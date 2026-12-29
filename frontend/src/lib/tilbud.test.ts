import { describe, expect, it } from 'vitest';

import type { Product, QuoteResponse, SalesTaxOption } from './api';
import {
  addDaysIso,
  allowedQuoteTaxOptions,
  allowedStatusActions,
  canConvertQuote,
  canDeleteQuote,
  canEditQuote,
  computeQuoteTotals,
  filterQuotes,
  formatQuoteTaxOptionLabel,
  mapTilbudPrefillLines,
  parseDocumentDiscountAmount,
  parseDocumentDiscountPercent,
  productToQuoteLine,
  toQuoteLinePayload,
} from './tilbud';

const TAX_OPTIONS: SalesTaxOption[] = [
  { tax_code: '3', label: '25 %', income_account: '3000', note: '', rate_percent: '25' },
  { tax_code: '31', label: '15 %', income_account: '3010', note: '', rate_percent: '15' },
  { tax_code: '33', label: '12 %', income_account: '3020', note: '', rate_percent: '12' },
  { tax_code: '5', label: '0 %', income_account: '3100', note: '', rate_percent: '0' },
  { tax_code: '0', label: 'Ikke mva-registrert', income_account: '3100', note: '', rate_percent: '0' },
];

describe('computeQuoteTotals (BigInt øre arithmetic)', () => {
  it('computes exact øre totals with fractional quantity and line discount without floats', () => {
    // 3.5 * 1333.33 * (1 - 0.075) = 4316.655875 -> rounds half away from zero to 4316.66
    const result = computeQuoteTotals(
      [
        {
          description: 'Utvikling',
          quantity: '3,5',
          unit: 'time',
          unit_price: '1 333,33',
          discount_percent: '7,5',
          tax_code: '3',
        },
      ],
      TAX_OPTIONS,
    );
    expect(result.lineNets).toEqual(['4316.66']);
    expect(result.lineTotal).toBe('4316.66');
    expect(result.allowanceTotal).toBe('0.00');
    expect(result.netTotal).toBe('4316.66');
    // 4316.66 * 0.25 = 1079.165 -> half away from zero -> 1079.17
    expect(result.vatTotal).toBe('1079.17');
    expect(result.grossTotal).toBe('5395.83');
  });

  it('matches backend VAT-bucket allocation for fixed NOK document discount across multiple rates', () => {
    const result = computeQuoteTotals(
      [
        {
          description: 'Utvikling',
          quantity: '3.5',
          unit: 'time',
          unit_price: '1333.33',
          discount_percent: '7.5',
          tax_code: '3',
        },
        {
          description: 'Lunsj',
          quantity: '4',
          unit: 'stk',
          unit_price: '249.50',
          discount_percent: '0',
          tax_code: '31',
        },
        {
          description: 'Fagbøker',
          quantity: '2',
          unit: 'stk',
          unit_price: '399.00',
          discount_percent: '0',
          tax_code: '5',
        },
      ],
      TAX_OPTIONS,
      'amount',
      '100,00',
    );

    expect(result.lineNets).toEqual(['4316.66', '998.00', '798.00']);
    expect(result.lineTotal).toBe('6112.66');
    expect(result.allowanceTotal).toBe('100.00');
    expect(result.netTotal).toBe('6012.66');
    expect(result.subtotals).toHaveLength(3);
    // Sum of bucket taxable amounts equals netTotal exactly.
    const bucketTaxableSum = result.subtotals.reduce(
      (sum, sub) => sum + Number(sub.taxableAmount.replace('.', '')),
      0,
    );
    expect(bucketTaxableSum).toBe(601266);
  });

  it('applies percentage document discount per VAT bucket', () => {
    const result = computeQuoteTotals(
      [
        {
          description: 'Rådgivning',
          quantity: '10',
          unit: 'time',
          unit_price: '1500.00',
          discount_percent: '10',
          tax_code: '3',
        },
      ],
      TAX_OPTIONS,
      'percent',
      '5',
    );
    expect(result.lineTotal).toBe('13500.00');
    expect(result.allowanceTotal).toBe('675.00');
    expect(result.netTotal).toBe('12825.00');
    expect(result.vatTotal).toBe('3206.25');
    expect(result.grossTotal).toBe('16031.25');
  });

  it('avoids classic IEEE-754 float drift on 0.10 + 0.20', () => {
    const result = computeQuoteTotals(
      [
        { description: 'A', quantity: '1', unit: 'stk', unit_price: '0,10', discount_percent: '0', tax_code: '0' },
        { description: 'B', quantity: '1', unit: 'stk', unit_price: '0,20', discount_percent: '0', tax_code: '0' },
      ],
      TAX_OPTIONS,
    );
    expect(result.netTotal).toBe('0.30');
    expect(result.grossTotal).toBe('0.30');
  });
});

describe('product conversion, date helper, transitions, and filtering', () => {
  it('converts a product into a quote line and API payload cleanly', () => {
    const product: Product = {
      id: 42,
      product_number: '1001',
      name: 'Konsulenttime',
      description: 'Senior utvikler',
      unit: 'time',
      unit_code: 'HUR',
      unit_price: '1450.00',
      cost_price: '600.00',
      tax_code: '3',
      sales_account_number: '3000',
      active: true,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    };
    const editable = productToQuoteLine(product);
    expect(editable.product_id).toBe(42);
    expect(editable.description).toBe('Konsulenttime - Senior utvikler');
    expect(editable.unit).toBe('time');
    expect(editable.unit_price).toBe('1450');

    const payload = toQuoteLinePayload(editable);
    expect(payload).toEqual({
      product_id: 42,
      description: 'Konsulenttime - Senior utvikler',
      quantity: '1',
      unit: 'time',
      unit_price: '1450',
      discount_percent: '0',
      tax_code: '3',
      income_account_number: '3000',
    });
  });

  it('adds calendar days without timezone shift', () => {
    expect(addDaysIso('2026-03-20', 14)).toBe('2026-04-03');
    expect(addDaysIso('2026-12-25', 14)).toBe('2027-01-08');
  });

  it('computes allowed actions and filters expired quotes under utlopt', () => {
    const base: QuoteResponse = {
      id: 1,
      company_id: 1,
      quote_number: 'T-1',
      kind: 'tilbud',
      status: 'utkast',
      is_expired: false,
      party_id: null,
      buyer_name: 'Kunde AS',
      buyer_orgnr: null,
      buyer_address_line: null,
      buyer_postal_code: null,
      buyer_city: null,
      buyer_country: 'NO',
      buyer_is_business: true,
      buyer_reference: null,
      issue_date: '2026-05-01',
      valid_until: '2026-05-15',
      delivery_date: null,
      language: 'nb',
      document_discount_percent: '0',
      document_discount_amount: '0.00',
      intro_text: null,
      terms_text: null,
      lines: [
        {
          line_no: 1,
          product_id: null,
          description: 'Jobb',
          quantity: '1',
          unit: 'stk',
          unit_price: '1000.00',
          discount_percent: '0',
          tax_code: '3',
          tax_rate_percent: '25',
          income_account_number: '3000',
          net_amount: '1000.00',
          vat_amount: '250.00',
        },
      ],
      subtotals: [],
      line_total: '1000.00',
      allowance_total: '0.00',
      net_total: '1000.00',
      vat_total: '250.00',
      gross_total: '1250.00',
      converted_invoice_id: null,
      sent_at: null,
      accepted_at: null,
      declined_at: null,
      created_at: '2026-05-01T10:00:00Z',
      updated_at: '2026-05-01T10:00:00Z',
    };

    expect(canEditQuote(base)).toBe(true);
    expect(canDeleteQuote(base)).toBe(true);
    expect(canConvertQuote(base)).toBe(true);
    expect(allowedStatusActions(base)).toEqual(['sendt', 'akseptert', 'avslatt', 'ordrebekreftelse']);

    const invoiced: QuoteResponse = { ...base, id: 2, quote_number: 'T-2', status: 'fakturert', converted_invoice_id: 99 };
    expect(canEditQuote(invoiced)).toBe(false);
    expect(canDeleteQuote(invoiced)).toBe(false);
    expect(canConvertQuote(invoiced)).toBe(false);
    expect(allowedStatusActions(invoiced)).toEqual([]);

    const expired: QuoteResponse = { ...base, id: 3, quote_number: 'T-3', status: 'sendt', is_expired: true };
    expect(filterQuotes([base, invoiced, expired], { status: 'utlopt' }).map((q) => q.id)).toEqual([3]);
    expect(filterQuotes([base, invoiced, expired], { query: 't-2' }).map((q) => q.id)).toEqual([2]);

    const declined: QuoteResponse = { ...base, id: 4, quote_number: 'T-4', status: 'avslatt' };
    expect(allowedStatusActions(declined)).toEqual(['utkast']);
    const explicitlyExpired: QuoteResponse = { ...base, id: 5, quote_number: 'T-5', status: 'utlopt' };
    expect(allowedStatusActions(explicitlyExpired)).toContain('utkast');
    const accepted: QuoteResponse = { ...base, id: 6, quote_number: 'T-6', status: 'akseptert' };
    expect(canEditQuote(accepted)).toBe(false);
    expect(canConvertQuote(accepted)).toBe(true);
  });

  it('rejects zero-decimal quantities, >100% discounts, and malformed dates', () => {
    const validLine = {
      product_id: null,
      description: 'Tjeneste',
      quantity: '1',
      unit: 'stk',
      unit_price: '100',
      discount_percent: '0',
      tax_code: '3',
      income_account_number: '3000',
    };
    expect(toQuoteLinePayload({ ...validLine, quantity: '0,00' })).toBeNull();
    expect(toQuoteLinePayload({ ...validLine, quantity: '0.000000' })).toBeNull();
    expect(toQuoteLinePayload({ ...validLine, quantity: '-0' })).toBeNull();
    expect(toQuoteLinePayload({ ...validLine, discount_percent: '100,01' })).toBeNull();
    expect(toQuoteLinePayload({ ...validLine, discount_percent: '150' })).toBeNull();
    expect(toQuoteLinePayload({ ...validLine, discount_percent: '100' })).not.toBeNull();

    expect(parseDocumentDiscountPercent('100')).toBe('100');
    expect(parseDocumentDiscountPercent('100,01')).toBeNull();
    expect(parseDocumentDiscountPercent('-5')).toBeNull();
    expect(parseDocumentDiscountAmount('250,50')).toBe('250.50');
    expect(parseDocumentDiscountAmount('-1')).toBeNull();
    expect(addDaysIso('bad-date-val', 14)).toBe('bad-date-val');
  });

  it('filters quote VAT codes for unregistered companies and keeps unset AI tax_code unconfirmed', () => {
    const unregistered = allowedQuoteTaxOptions(TAX_OPTIONS, false);
    expect(unregistered.map((o) => o.tax_code)).toEqual(['0']);

    const fishOption: SalesTaxOption = {
      tax_code: '32',
      label: '11.11 % (råfisk)',
      income_account: '3030',
      note: '',
      rate_percent: '11.1100',
    };
    expect(formatQuoteTaxOptionLabel(fishOption)).toBe('32: 11,11 % (råfisk)');
    expect(formatQuoteTaxOptionLabel(TAX_OPTIONS[4]!)).toBe('0: 0 % – Ikke mva-registrert');

    // Rule 12: when AI leaves tax_code null (conflict), never silently force '3' (25 %).
    const mapped = mapTilbudPrefillLines(
      [
        {
          description: 'Konsulenttime',
          quantity: '2.5',
          unit_code: 'HUR',
          unit_price: '1250.00',
          tax_code: null,
        },
      ],
      TAX_OPTIONS,
      true,
    );
    expect(mapped[0]?.tax_code).toBe('');
    expect(mapped[0]?.quantity).toBe('2,5');
    expect(toQuoteLinePayload(mapped[0]!)).toBeNull();
  });

  it('never double-parses 3-decimal canonical VAT rates or comma decimals as thousands', () => {
    const threeDecTaxOptions: SalesTaxOption[] = [
      { tax_code: '3', label: '25 %', income_account: '3000', note: '', rate_percent: '25.000' },
      { tax_code: '31', label: '15 %', income_account: '3010', note: '', rate_percent: '15.000' },
    ];
    const totals = computeQuoteTotals(
      [
        {
          description: 'Tjeneste',
          quantity: '1,500',
          unit: 'time',
          unit_price: '100,00',
          discount_percent: '1,500',
          tax_code: '3',
        },
      ],
      threeDecTaxOptions,
    );
    // 1.5 * 100 * (1 - 0.015) = 147.75; 25% VAT = 36.9375 -> 36.94
    expect(totals.netTotal).toBe('147.75');
    expect(totals.vatTotal).toBe('36.94');
    expect(totals.grossTotal).toBe('184.69');

    const payload = toQuoteLinePayload({
      product_id: null,
      description: 'Tjeneste',
      quantity: '1,500',
      unit: 'time',
      unit_price: '12,500',
      discount_percent: '1,500',
      tax_code: '3',
      income_account_number: '3000',
    });
    expect(payload).not.toBeNull();
    expect(payload?.quantity).toBe('1.500');
    expect(payload?.unit_price).toBe('12.500');
    expect(payload?.discount_percent).toBe('1.500');

    expect(parseDocumentDiscountPercent('1,500')).toBe('1.500');
    expect(parseDocumentDiscountPercent('12,500')).toBe('12.500');
  });
});

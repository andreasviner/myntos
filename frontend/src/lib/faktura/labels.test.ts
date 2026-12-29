import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Faktura, InvoicePayment } from '../api';
import {
  EXEMPT_SALES_ACCOUNT,
  NO_VAT_CODE,
  UNREGISTERED_EXEMPT_VALUE,
  absDecimalString,
  decimalSign,
  isExemptSalesAccount,
  localizedDocumentDiscount,
  localizedIssueLabel,
  localizedOrgnrHint,
  localizedSortColumnLabel,
  parseTaxSelectValue,
  paymentEntrySummary,
  selectValueForLine,
  toFixedMoney,
} from './labels';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('unregistered VAT-exempt invoice line helpers', () => {
  it('recognises NS 4102 exempt revenue accounts 3200-3299 only', () => {
    expect(isExemptSalesAccount('3200')).toBe(true);
    expect(isExemptSalesAccount('3210')).toBe(true);
    expect(isExemptSalesAccount('3299')).toBe(true);
    expect(isExemptSalesAccount('32000')).toBe(false);
    expect(isExemptSalesAccount('32a')).toBe(false);
    expect(isExemptSalesAccount('3100')).toBe(false);
    expect(isExemptSalesAccount('3120')).toBe(false);
    expect(isExemptSalesAccount('3900')).toBe(false);
    expect(isExemptSalesAccount(null)).toBe(false);
  });

  it('maps unregistered business exempt lines to 0:3200 while keeping private individuals on 0', () => {
    expect(
      selectValueForLine(false, true, { tax_code: '0', income_account_number: '3200' }),
    ).toBe(UNREGISTERED_EXEMPT_VALUE);
    expect(selectValueForLine(false, true, { tax_code: '6' })).toBe(UNREGISTERED_EXEMPT_VALUE);
    expect(
      selectValueForLine(false, true, { tax_code: '0', income_account_number: '3100' }),
    ).toBe(NO_VAT_CODE);
    expect(
      selectValueForLine(false, false, { tax_code: '0', income_account_number: '3200' }),
    ).toBe(NO_VAT_CODE);
    expect(selectValueForLine(true, true, { tax_code: '6' })).toBe('6');
  });

  it('serialises 0:3200 to tax_code 0 + account 3200 and clears 3200 when switched back to 0', () => {
    expect(parseTaxSelectValue(UNREGISTERED_EXEMPT_VALUE)).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: EXEMPT_SALES_ACCOUNT,
    });
    expect(parseTaxSelectValue(UNREGISTERED_EXEMPT_VALUE, '3215')).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: '3215',
    });
    expect(parseTaxSelectValue(NO_VAT_CODE, '3200')).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: null,
    });
    expect(parseTaxSelectValue(NO_VAT_CODE, '3120')).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: '3120',
    });
  });
});

describe('decimal and localized label helpers', () => {
  it('avoids negative zero in toFixedMoney and inspects decimal signs without floats', () => {
    expect(toFixedMoney(-0)).toBe('0.00');
    expect(toFixedMoney(-0.001)).toBe('0.00');
    expect(toFixedMoney(-0.004)).toBe('0.00');
    expect(toFixedMoney(-0.01)).toBe('-0.01');
    expect(toFixedMoney(Number.NaN)).toBe('0.00');
    expect(decimalSign('0.00')).toBe(0);
    expect(decimalSign('-0.00')).toBe(0);
    expect(decimalSign('-12.50')).toBe(-1);
    expect(decimalSign('45.10')).toBe(1);
    expect(absDecimalString('-12.50')).toBe('12.50');
  });

  it('formats foreign-currency fixed invoice discounts in the invoice currency in both nb and en', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    const nbEur = localizedDocumentDiscount('0', '250.00', 'EUR');
    expect(nbEur?.replace(/\u00a0/g, ' ')).toBe('EUR 250,00 fakturarabatt (eks. mva)');
    expect(localizedDocumentDiscount('12.5000', '0.00', 'EUR')).toBe('12,5 % fakturarabatt');

    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    const enEur = localizedDocumentDiscount('0', '250.00', 'EUR');
    expect(enEur?.replace(/\u00a0/g, ' ')).toBe('EUR 250.00 invoice discount (excl. VAT)');
    expect(localizedDocumentDiscount('12.5000', '0.00', 'EUR')).toBe('12.5% invoice discount');
  });

  it('evaluates dynamic label getters against the active runtime language', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    expect(localizedIssueLabel()).toBe('Utsted fakturaen');
    expect(localizedOrgnrHint()).toContain('Enhetsregisteret');
    expect(localizedSortColumnLabel('buyer')).toBe('Kjøper');

    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(localizedIssueLabel()).toBe('Issue invoice');
    expect(localizedOrgnrHint()).toContain('Enter the number');
    expect(localizedSortColumnLabel('buyer')).toBe('Buyer');
  });

  it('formats FX loss and overpayment directly from decimal strings', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    const doc = { currency_code: 'EUR' } as unknown as Faktura;
    const payment = {
      paid_on: '2026-05-01',
      payment_account: '1920',
      voucher_no: 'B-12',
      paid_nok: '11200.00',
      fx_gain_loss: '-45.50',
      overpayment_amount: '100.00',
    } as unknown as InvoicePayment;
    const summary = paymentEntrySummary(doc, payment).replace(/\u00a0/g, ' ');
    expect(summary).toContain('disagio 8160: 45,50 kr');
    expect(summary).toContain('forskudd kunde 2900: 100,00 kr');
  });
});

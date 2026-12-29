import { describe, expect, it } from 'vitest';
import type { RecurringInvoice } from '../api';
import {
  channelUsesEmail,
  computeRecurringTotals,
  formatTemplateEstimate,
  insertPlaceholderToken,
  parseRecurringDocumentDiscount,
  parseRecurringPaymentTerms,
  recurringDeliveryPillLabel,
  recurringRunStatusLabel,
} from './recurring_helpers';

describe('recurring invoice UI helpers', () => {
  it('detects whether a delivery channel can use email', () => {
    expect(channelUsesEmail('auto')).toBe(true);
    expect(channelUsesEmail('epost')).toBe(true);
    expect(channelUsesEmail('ehf_og_epost')).toBe(true);
    expect(channelUsesEmail('ehf')).toBe(false);
    expect(channelUsesEmail('ingen')).toBe(false);
  });

  it('inserts placeholder tokens with tidy spacing at cursor', () => {
    expect(insertPlaceholderToken('', 0, 0, '{periode}')).toEqual({
      value: '{periode}',
      cursor: 9,
    });
    expect(insertPlaceholderToken('Driftsavtale', 12, 12, '{periode}')).toEqual({
      value: 'Driftsavtale {periode}',
      cursor: 22,
    });
    expect(insertPlaceholderToken('Avtale (for)', 11, 11, '{måned}')).toEqual({
      value: 'Avtale (for {måned})',
      cursor: 19,
    });
    expect(insertPlaceholderToken('Gjelder X.', 8, 9, '{kvartal}')).toEqual({
      value: 'Gjelder {kvartal}.',
      cursor: 17,
    });
  });

  it('computes net, document discount, VAT, and gross totals accurately', () => {
    const rateFor = (code: string) => (code === '3' ? 25 : 0);
    const res = computeRecurringTotals(
      [
        { quantity: '2', unit_price: '1000,00', discount_percent: '10', tax_code: '3' },
        { quantity: '1', unit_price: '200', discount_percent: '0', tax_code: '0' },
      ],
      'percent',
      '10',
      false,
      rateFor,
    );
    // Lines: 1800 (25% VAT) + 200 (0% VAT) = 2000; 10% doc discount = 200 -> net = 1800.
    // VAT on discounted 25% line: 1800 * 0.9 * 0.25 = 405.
    expect(res.lineTotal).toBeCloseTo(2000, 2);
    expect(res.discount).toBeCloseTo(200, 2);
    expect(res.net).toBeCloseTo(1800, 2);
    expect(res.vat).toBeCloseTo(405, 2);
    expect(res.gross).toBeCloseTo(2205, 2);
  });

  it('zeroes VAT under reverse charge', () => {
    const res = computeRecurringTotals(
      [{ quantity: '1', unit_price: '5000', tax_code: '3' }],
      'none',
      '',
      true,
      () => 25,
    );
    expect(res.net).toBeCloseTo(5000, 2);
    expect(res.vat).toBeCloseTo(0, 2);
    expect(res.gross).toBeCloseTo(5000, 2);
  });

  it('returns clear delivery pill and run status labels', () => {
    expect(recurringDeliveryPillLabel('manuell', 'auto')).toBe('Godkjenn først');
    expect(recurringDeliveryPillLabel('auto_utkast', 'auto')).toBe('Godkjenn først');
    expect(recurringDeliveryPillLabel('auto_send', 'epost')).toBe('Auto e-post');
    expect(recurringDeliveryPillLabel('auto_send', 'ehf_og_epost')).toBe('Auto EHF + e-post');
    expect(recurringRunStatusLabel('sendt')).toBe('Utstedt og sendt');
    expect(recurringRunStatusLabel('feilet')).toBe('Feilet');
  });

  it('validates recurring document discounts and payment terms cleanly', () => {
    expect(parseRecurringDocumentDiscount('percent', '12,5')).toEqual({
      ok: true,
      discountPercent: '12.5',
      discountAmount: '0.00',
    });
    expect(parseRecurringDocumentDiscount('amount', '1 250,50')).toEqual({
      ok: true,
      discountPercent: '0',
      discountAmount: '1250.50',
    });
    expect(parseRecurringDocumentDiscount('percent', 'abc').ok).toBe(false);
    expect(parseRecurringDocumentDiscount('amount', '-50').ok).toBe(false);
    expect(parseRecurringPaymentTerms('')).toEqual({ ok: true, days: 14 });
    expect(parseRecurringPaymentTerms('0')).toEqual({ ok: true, days: 0 });
    expect(parseRecurringPaymentTerms('30')).toEqual({ ok: true, days: 30 });
    expect(parseRecurringPaymentTerms('-5').ok).toBe(false);
    expect(parseRecurringPaymentTerms('400').ok).toBe(false);
    expect(parseRecurringPaymentTerms('14.5').ok).toBe(false);
  });

  it('formats template estimates with full 25% VAT and no negative zero', () => {
    const tpl = {
      currency_code: 'NOK',
      document_discount_percent: '0',
      document_discount_amount: '0.00',
      reverse_charge: false,
      lines: [{ description: 'Drift', quantity: '1', unit_price: '10000.00', discount_percent: '0', tax_code: '3', unit_code: 'MON' }],
    } as unknown as RecurringInvoice;
    expect(formatTemplateEstimate(tpl, (code) => (code === '3' ? 25 : 0)).replace(/\u00a0/g, ' ')).toBe(
      '12 500,00 kr',
    );
    const zeroTpl = {
      ...tpl,
      lines: [{ description: 'Null', quantity: '0', unit_price: '-100.00', discount_percent: '0', tax_code: '0', unit_code: 'EA' }],
    } as unknown as RecurringInvoice;
    expect(formatTemplateEstimate(zeroTpl, () => 0).replace(/\u00a0/g, ' ')).toBe('0,00 kr');
  });
});

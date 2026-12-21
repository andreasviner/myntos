import { describe, expect, it } from 'vitest';
import {
  channelUsesEmail,
  computeRecurringTotals,
  insertPlaceholderToken,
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
});

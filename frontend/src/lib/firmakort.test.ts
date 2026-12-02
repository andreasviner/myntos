import { describe, expect, it } from 'vitest';

import {
  cleanLastFour,
  formatForeignMeta,
  isRefundTransaction,
  issuerLabel,
  kortVoucherUrl,
  maskCardNumber,
  suggestBookingDefaults,
  txStatusLabel,
  txStatusTone,
} from './firmakort';

describe('firmakort helpers', () => {
  it('validates and masks last four card digits', () => {
    expect(cleanLastFour('4821')).toBe('4821');
    expect(cleanLastFour('**** 4821')).toBe('4821');
    expect(cleanLastFour('123')).toBeNull();
    expect(cleanLastFour('12345')).toBeNull();
    expect(maskCardNumber('4821')).toBe('•••• 4821');
  });

  it('maps issuer labels and transaction status badges cleanly', () => {
    expect(issuerLabel('eurocard')).toBe('Eurocard');
    expect(issuerLabel('pleo')).toBe('Pleo');
    expect(issuerLabel('mynt')).toBe('Mynt');
    expect(txStatusLabel('uavstemt')).toBe('Uavstemt');
    expect(txStatusLabel('bokfort')).toBe('Bokført');
    expect(txStatusTone('uavstemt')).toBe('warn');
    expect(txStatusTone('bokfort')).toBe('ok');
    expect(txStatusTone('ignorert')).toBe('muted');
  });

  it('detects refunds, formats foreign currency amounts, and builds KORT voucher links', () => {
    expect(isRefundTransaction({ amount: '-250.00' })).toBe(true);
    expect(isRefundTransaction({ amount: '1250.00' })).toBe(false);
    expect(formatForeignMeta({ currency: 'NOK', foreign_amount: null })).toBe('');
    expect(formatForeignMeta({ currency: 'USD', foreign_amount: '39.00' })).toBe('39,00 USD');
    expect(kortVoucherUrl('2026-0004')).toBe('/bilag/?journal=KORT&sok=2026-0004&aar=2026');
  });

  it('suggests Norwegian NS 4102 accounts and VAT codes by merchant and VAT status', () => {
    expect(
      suggestBookingDefaults(
        { merchant: 'OpenAI', description: 'ChatGPT Team', currency: 'USD' },
        true,
      ),
    ).toEqual({ expenseAccount: '6810', taxCode: '86' });

    expect(
      suggestBookingDefaults(
        { merchant: 'OpenAI', description: 'ChatGPT Team', currency: 'USD' },
        false,
      ),
    ).toEqual({ expenseAccount: '6810', taxCode: '0' });

    expect(
      suggestBookingDefaults(
        { merchant: 'Scandic Hotel', description: 'Overnatting', currency: 'NOK' },
        true,
      ),
    ).toEqual({ expenseAccount: '7140', taxCode: '13' });

    expect(
      suggestBookingDefaults(
        { merchant: 'Fremtind Service', description: 'AutoPASS bompenger', currency: 'NOK' },
        true,
      ),
    ).toEqual({ expenseAccount: '7000', taxCode: '0' });
  });
});

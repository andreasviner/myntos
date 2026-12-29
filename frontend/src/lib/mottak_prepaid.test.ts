import { describe, expect, it } from 'vitest';

import { describePrepaidInvoice } from './mottak_prepaid';

describe('describePrepaidInvoice', () => {
  it('flags partially prepaid e-invoices with prepaid amount and remaining payable amount', () => {
    const info = describePrepaidInvoice({
      gross_amount: '1250.00',
      prepaid_amount: '500.00',
      payable_amount: '750.00',
      currency: 'NOK',
    });
    expect(info.hasPrepaid).toBe(true);
    expect(info.isFullyPrepaid).toBe(false);
    expect(info.prepaidAmount).toBe('500.00');
    expect(info.payableAmount).toBe('750.00');
    expect(info.primaryLabel).toBe('Gjenstår å betale');
    expect(info.noticeText).toContain('Forhåndsbetalt');
    expect(info.noticeText).toContain('Gjenstår å betale');
  });

  it('derives remaining payable amount when payable_amount is omitted', () => {
    const info = describePrepaidInvoice({
      gross_amount: '1250.00',
      prepaid_amount: '1250.00',
      currency: 'NOK',
    });
    expect(info.hasPrepaid).toBe(true);
    expect(info.isFullyPrepaid).toBe(true);
    expect(info.payableAmount).toBe('0.00');
    expect(info.noticeText).toContain('Ikke betal denne fakturaen på nytt');
  });

  it('stays inactive when prepaid_amount is 0 or absent', () => {
    const info = describePrepaidInvoice({
      gross_amount: '1250.00',
      prepaid_amount: '0.00',
      payable_amount: '1250.00',
      currency: 'NOK',
    });
    expect(info.hasPrepaid).toBe(false);
    expect(info.isFullyPrepaid).toBe(false);
    expect(info.primaryLabel).toBe('Å betale');
    expect(info.noticeText).toBe('');
  });

  it('computes exact integer-øre differences without float rounding drift', () => {
    const info = describePrepaidInvoice({
      gross_amount: '19.99',
      prepaid_amount: '10.05',
      currency: 'NOK',
    });
    expect(info.hasPrepaid).toBe(true);
    expect(info.payableAmount).toBe('9.94');
    expect(info.prepaidAmount).toBe('10.05');
  });
});

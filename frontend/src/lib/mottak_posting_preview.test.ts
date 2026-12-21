import { describe, expect, it } from 'vitest';

import type { TaxCode } from './api';
import { formatPostingPreview } from './mottak_posting_preview';

const VAT_25: TaxCode = {
  code: '1',
  description: 'Inngående mva, høy sats (25 %)',
  rate_percent: '25',
  kind: 'inngaaende',
};

const VAT_0: TaxCode = {
  code: '0',
  description: 'Ingen mva',
  rate_percent: '0',
  kind: null,
};

const VAT_86: TaxCode = {
  code: '86',
  description: 'Tjenester kjøpt fra utlandet (25 %)',
  rate_percent: '25',
  kind: 'omvendt',
};

describe('formatPostingPreview', () => {
  it('shows net + VAT debit and accounts payable credit for an unpaid supplier invoice', () => {
    const out = formatPostingPreview({
      accountNumber: '6600',
      rawAmount: '1 250,00',
      taxCode: VAT_25,
      asSupplierInvoice: true,
      paymentMethod: 'bank',
      isCreditNote: false,
      isIncomeAccount: false,
    });
    expect(out).not.toBeNull();
    expect(out).toContain('Debet 6600');
    expect(out).toContain('1\u00a0000,00');
    expect(out).toContain('mva');
    expect(out).toContain('250,00');
    expect(out).toContain('Kredit 2400 Leverandørgjeld');
    expect(out).toContain('1\u00a0250,00');
  });

  it('omits VAT split for zero-VAT bookings and uses bank or cash when paid', () => {
    const out = formatPostingPreview({
      accountNumber: '5910',
      rawAmount: '500',
      taxCode: VAT_0,
      asSupplierInvoice: false,
      paymentMethod: 'kontant',
      isCreditNote: false,
      isIncomeAccount: false,
    });
    expect(out).not.toBeNull();
    expect(out).toContain('Debet 5910');
    expect(out).toContain('Kredit 1900 Kontant');
    expect(out).not.toContain('mva');
  });

  it('shows reverse-charge calculated VAT without reducing the gross expense line', () => {
    const out = formatPostingPreview({
      accountNumber: '6900',
      rawAmount: '1000',
      taxCode: VAT_86,
      asSupplierInvoice: false,
      paymentMethod: 'bank',
      isCreditNote: false,
      isIncomeAccount: false,
    });
    expect(out).not.toBeNull();
    expect(out).toContain('Debet 6900');
    expect(out).toContain('Kredit 1920 Bank');
    expect(out).toContain('Beregnet mva');
    expect(out).toContain('250,00');
  });

  it('flips debit and credit for credit notes and direct income accounts', () => {
    const creditNote = formatPostingPreview({
      accountNumber: '6600',
      rawAmount: '1250',
      taxCode: VAT_25,
      asSupplierInvoice: true,
      paymentMethod: 'bank',
      isCreditNote: true,
      isIncomeAccount: false,
    });
    expect(creditNote).toContain('Debet 2400 Leverandørgjeld');
    expect(creditNote).toContain('Kredit 6600');

    const income = formatPostingPreview({
      accountNumber: '3000',
      rawAmount: '1250',
      taxCode: VAT_25,
      asSupplierInvoice: false,
      paymentMethod: 'bank',
      isCreditNote: false,
      isIncomeAccount: true,
    });
    expect(income).toContain('Debet 1920 Bank');
    expect(income).toContain('Kredit 3000');
  });

  it('returns null when account or positive amount is missing', () => {
    expect(
      formatPostingPreview({
        accountNumber: null,
        rawAmount: '100',
        taxCode: VAT_25,
        asSupplierInvoice: false,
        paymentMethod: 'bank',
        isCreditNote: false,
        isIncomeAccount: false,
      }),
    ).toBeNull();
    expect(
      formatPostingPreview({
        accountNumber: '6600',
        rawAmount: '0',
        taxCode: VAT_25,
        asSupplierInvoice: false,
        paymentMethod: 'bank',
        isCreditNote: false,
        isIncomeAccount: false,
      }),
    ).toBeNull();
  });
});

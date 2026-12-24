import { describe, expect, it } from 'vitest';

import type { CompanyCatalogue, TaxCode } from './api';
import { formatCompositePostingPreview, formatPostingPreview } from './mottak_posting_preview';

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

const VAT_14: TaxCode = {
  code: '14',
  description: 'Mva betalt ved innførsel, høy sats (25 %)',
  rate_percent: '25',
  kind: 'inngaaende',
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

  it('books code 14 (vat-only border import VAT) directly to 2710 without splitting by 1.25', () => {
    const out = formatPostingPreview({
      accountNumber: '2710',
      rawAmount: '844.00',
      taxCode: VAT_14,
      asSupplierInvoice: false,
      paymentMethod: 'bank',
      isCreditNote: false,
      isIncomeAccount: false,
    });
    expect(out).not.toBeNull();
    expect(out).toContain('Debet 2710 Inngående mva');
    expect(out).toContain('844,00');
    expect(out).toContain('Kredit 1920 Bank');
  });
});

describe('formatCompositePostingPreview', () => {
  const catalogue: Pick<CompanyCatalogue, 'types'> = {
    types: [
      {
        code: 'mva_innforsel',
        label: 'Mva betalt ved innførsel (tollpass)',
        direction: 'ut',
        account_number: '2710',
        default_tax_code: '14',
        note: '',
        reverses: null,
        books_as: 'ut',
      },
      {
        code: 'varekjop',
        label: 'Varekjøp',
        direction: 'ut',
        account_number: '4000',
        default_tax_code: '1',
        note: '',
        reverses: null,
        books_as: 'ut',
      },
    ],
  };

  it('summarizes multi-line paid and unpaid composite bookings', () => {
    const paid = formatCompositePostingPreview(
      [
        { type_code: 'mva_innforsel', gross_amount: '844.00' },
        { type_code: 'varekjop', gross_amount: '280.00' },
      ],
      catalogue,
      { asSupplierInvoice: false, paymentMethod: 'bank' },
    );
    expect(paid?.replace(/\u00a0/g, ' ')).toBe(
      'Sammensatt bilag (2 linjer) · Kredit 1920 Bank (1 124,00 kr)',
    );

    const ap = formatCompositePostingPreview(
      [
        { type_code: 'mva_innforsel', gross_amount: '844.00' },
        { type_code: 'varekjop', gross_amount: '280.00' },
      ],
      catalogue,
      { asSupplierInvoice: true, paymentMethod: 'bank' },
    );
    expect(ap?.replace(/\u00a0/g, ' ')).toBe(
      '2 linjer · Kredit 2400 Leverandørgjeld (1 124,00 kr)',
    );

    const privateAs = formatCompositePostingPreview(
      [
        { type_code: 'mva_innforsel', gross_amount: '844.00' },
        { type_code: 'varekjop', gross_amount: '280.00' },
      ],
      catalogue,
      {
        asSupplierInvoice: false,
        paymentMethod: 'bank',
        paidPrivately: true,
        paidByRole: 'eier',
        organisationForm: 'AS',
      },
    );
    expect(privateAs?.replace(/\u00a0/g, ' ')).toBe(
      'Sammensatt bilag (2 linjer) · Kredit 2915 Kortsiktig gjeld til aksjonær (1 124,00 kr)',
    );
  });

  it('shows private outlay and credit card contra accounts in single-line previews', () => {
    const enkOutlay = formatPostingPreview({
      accountNumber: '6800',
      rawAmount: '1250',
      taxCode: VAT_25,
      asSupplierInvoice: false,
      paymentMethod: 'bank',
      paidPrivately: true,
      paidByRole: 'eier',
      organisationForm: 'ENK',
      isCreditNote: false,
      isIncomeAccount: false,
    });
    expect(enkOutlay).toContain('Debet 6800');
    expect(enkOutlay).toContain('Kredit 2060 Privatkonto');

    const card = formatPostingPreview({
      accountNumber: '6810',
      rawAmount: '500',
      taxCode: VAT_0,
      asSupplierInvoice: false,
      paymentMethod: 'kredittkort',
      isCreditNote: false,
      isIncomeAccount: false,
    });
    expect(card).toContain('Kredit 2385 Kredittkortgjeld');
  });
});

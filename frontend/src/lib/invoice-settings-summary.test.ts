import { describe, expect, it } from 'vitest';
import type { BankAccount } from './api';
import {
  invoiceEmailStyleSummaryBadge,
  invoiceKidSummaryBadge,
  invoiceLogoSummaryBadge,
  invoiceSeriesSummaryBadge,
  invoiceStyleSummaryBadge,
} from './invoice-settings-summary';

function makeAccount(overrides: Partial<BankAccount> = {}): BankAccount {
  return {
    id: 1,
    account: '15203491244',
    label: null,
    iban: null,
    bic: null,
    is_primary: true,
    ocr_enabled: false,
    ocr_kid_format: 'unik',
    ocr_kid_length: null,
    ocr_kid_modulus: 'mod10',
    ...overrides,
  };
}

describe('invoiceSeriesSummaryBadge', () => {
  it('returns an en dash when series is unavailable', () => {
    expect(invoiceSeriesSummaryBadge(null)).toEqual({ text: '–', active: false });
  });

  it('shows the upcoming invoice number', () => {
    expect(invoiceSeriesSummaryBadge({ next_document_number: '2026-0001' })).toEqual({
      text: 'Neste: 2026-0001',
      active: false,
    });
  });
});

describe('invoiceKidSummaryBadge', () => {
  it('reports when no bank account is registered', () => {
    expect(invoiceKidSummaryBadge({ bank_accounts: [] })).toEqual({
      text: 'Ingen bankkonto',
      active: false,
    });
  });

  it('reports fixed-length OCR settings on the primary account', () => {
    expect(
      invoiceKidSummaryBadge({
        bank_accounts: [
          makeAccount({
            ocr_enabled: true,
            ocr_kid_format: 'unik',
            ocr_kid_length: null,
            ocr_kid_modulus: 'mod10',
          }),
        ],
      }),
    ).toEqual({
      text: 'OCR aktiv · 10 siffer · MOD10',
      active: true,
    });
  });

  it('reports variable-length OCR settings without a fixed digit count', () => {
    expect(
      invoiceKidSummaryBadge({
        bank_accounts: [
          makeAccount({
            ocr_enabled: true,
            ocr_kid_format: 'faktura',
            ocr_kid_length: null,
            ocr_kid_modulus: 'mod11',
          }),
        ],
      }),
    ).toEqual({
      text: 'OCR aktiv · MOD11',
      active: true,
    });
  });

  it('reports secondary accounts when primary OCR is off', () => {
    expect(
      invoiceKidSummaryBadge({
        bank_accounts: [
          makeAccount({ id: 1, is_primary: true, ocr_enabled: false }),
          makeAccount({ id: 2, is_primary: false, ocr_enabled: true }),
        ],
      }),
    ).toEqual({
      text: 'OCR aktiv på 1 konto',
      active: true,
    });
  });

  it('reports OCR off when no account has OCR enabled and ignores foreign bank OCR flags', () => {
    expect(invoiceKidSummaryBadge({ bank_accounts: [makeAccount()] })).toEqual({
      text: 'OCR av',
      active: false,
    });
    expect(
      invoiceKidSummaryBadge({
        bank_accounts: [
          makeAccount({ id: 1, is_primary: true, ocr_enabled: false }),
          makeAccount({
            id: 2,
            is_primary: false,
            account_kind: 'utenlandsk_bank',
            ocr_enabled: true,
          }),
        ],
      }),
    ).toEqual({
      text: 'OCR av',
      active: false,
    });
  });
});

describe('invoiceLogoSummaryBadge', () => {
  it('distinguishes uploaded logos from empty state', () => {
    expect(invoiceLogoSummaryBadge({ has_logo: false })).toEqual({
      text: 'Ingen logo',
      active: false,
    });
    expect(invoiceLogoSummaryBadge({ has_logo: true })).toEqual({
      text: 'Lastet opp',
      active: true,
    });
  });
});

describe('invoiceStyleSummaryBadge', () => {
  it('shows only style when no logo is uploaded', () => {
    expect(
      invoiceStyleSummaryBadge({
        has_logo: false,
        invoice_pdf_style: 'standard',
        logo_layout: 'side_by_side',
      }),
    ).toEqual({ text: 'Standard', active: false });

    expect(
      invoiceStyleSummaryBadge({
        has_logo: false,
        invoice_pdf_style: 'moderne',
        logo_layout: 'side_by_side',
      }),
    ).toEqual({ text: 'Moderne', active: true });
  });

  it('combines style and logo header layout when a logo is uploaded', () => {
    expect(
      invoiceStyleSummaryBadge({
        has_logo: true,
        invoice_pdf_style: 'standard',
        logo_layout: 'side_by_side',
      }),
    ).toEqual({ text: 'Standard · Ved siden av navn', active: false });

    expect(
      invoiceStyleSummaryBadge({
        has_logo: true,
        invoice_pdf_style: 'standard',
        logo_layout: 'stacked',
      }),
    ).toEqual({ text: 'Standard · Over navn', active: true });
  });
});

describe('invoiceEmailStyleSummaryBadge', () => {
  it('inherits PDF style and logo layout when email overrides are unset', () => {
    expect(
      invoiceEmailStyleSummaryBadge({
        has_logo: true,
        invoice_pdf_style: 'moderne',
        invoice_email_style: null,
        logo_layout: 'stacked',
        email_logo_layout: null,
      }),
    ).toEqual({ text: 'Moderne · Over navn', active: true });

    expect(
      invoiceEmailStyleSummaryBadge({
        has_logo: false,
        invoice_pdf_style: 'standard',
        invoice_email_style: null,
        logo_layout: 'side_by_side',
        email_logo_layout: null,
      }),
    ).toEqual({ text: 'Standard', active: false });
  });

  it('prefers explicit email style and email logo layout over PDF defaults', () => {
    expect(
      invoiceEmailStyleSummaryBadge({
        has_logo: true,
        invoice_pdf_style: 'standard',
        invoice_email_style: 'kontrast',
        logo_layout: 'side_by_side',
        email_logo_layout: 'compact_name',
      }),
    ).toEqual({ text: 'Kontrast · Kun logo øverst', active: true });

    expect(
      invoiceEmailStyleSummaryBadge({
        has_logo: true,
        invoice_pdf_style: 'moderne',
        invoice_email_style: 'standard',
        logo_layout: 'stacked',
        email_logo_layout: 'top_right',
      }),
    ).toEqual({ text: 'Standard · Logo øverst til høyre', active: true });

    expect(
      invoiceEmailStyleSummaryBadge({
        has_logo: true,
        invoice_pdf_style: 'moderne',
        invoice_email_style: 'standard',
        logo_layout: 'stacked',
        email_logo_layout: 'none',
      }),
    ).toEqual({ text: 'Standard · Ingen logo', active: true });
  });
});

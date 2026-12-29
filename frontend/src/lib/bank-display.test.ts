import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  computeVisibleCount,
  formatLineDisplay,
  resolveSuggestionVisibility,
  shouldOpenImportByDefault,
} from './bank_page/line_display';
import { apiRelativeDownloadPath } from './bank_page/mottak_preview';
import { buildPdfImportRequestOptions } from './bank_page/pdf_import';
import {
  WrongCompanyError,
  fetchBankStatementFile,
  type Company,
  type PdfStatementPreview,
} from './api';
import { clearActiveCompany, setActiveCompany } from './tenant';

describe('formatLineDisplay', () => {
  it('promotes remittance to title when counterparty matches the active company name', () => {
    const out = formatLineDisplay(
      {
        counterparty_name: 'DIALGA AS',
        remittance: '*8144 27.10 EUR 158.78 Bambu Lab Store Kurs: 10.7079',
        kid: null,
        additional_info: null,
      },
      'Dialga AS',
      'Uten tekst fra banken',
    );
    expect(out.title).toBe('*8144 27.10 EUR 158.78 Bambu Lab Store Kurs: 10.7079');
    expect(out.metaParts).toEqual([]);
  });

  it('keeps counterparty as title for third parties and deduplicates identical remittance', () => {
    const out = formatLineDisplay(
      {
        counterparty_name: 'Andreas Edvardsen Lindeman',
        remittance: 'Andreas Edvardsen Lindeman',
        kid: null,
        additional_info: null,
      },
      'DIALGA AS',
      'Uten tekst fra banken',
    );
    expect(out.title).toBe('Andreas Edvardsen Lindeman');
    expect(out.metaParts).toEqual([]);
  });

  it('keeps distinct remittance, KID, and additional info in metadata for third parties', () => {
    const out = formatLineDisplay(
      {
        counterparty_name: 'Lindeman Technologies AS',
        remittance: 'Faktura 5',
        kid: '0000123456',
        additional_info: 'Betaling',
      },
      'DIALGA AS',
      'Uten tekst fra banken',
    );
    expect(out.title).toBe('Lindeman Technologies AS');
    expect(out.metaParts).toEqual(['Faktura 5', 'KID 0000123456', 'Betaling']);
  });

  it('falls back cleanly when all bank fields are empty', () => {
    const out = formatLineDisplay(
      { counterparty_name: null, remittance: null, kid: null, additional_info: null },
      'DIALGA AS',
      'Uten tekst fra banken',
    );
    expect(out.title).toBe('Uten tekst fra banken');
    expect(out.metaParts).toEqual([]);
  });

  it('falls back to company name when self-counterparty has no remittance or additional info', () => {
    const out = formatLineDisplay(
      { counterparty_name: 'DIALGA AS', remittance: null, kid: null, additional_info: null },
      'DIALGA AS',
      'Uten tekst fra banken',
    );
    expect(out.title).toBe('DIALGA AS');
    expect(out.metaParts).toEqual([]);
  });
});

describe('shouldOpenImportByDefault', () => {
  it('collapses manual import when PSD2 is connected and transactions/statements exist', () => {
    expect(shouldOpenImportByDefault(true, true)).toBe(false);
  });

  it('opens manual import when no PSD2 accounts are connected', () => {
    expect(shouldOpenImportByDefault(false, true)).toBe(true);
    expect(shouldOpenImportByDefault(false, false)).toBe(true);
  });

  it('opens manual import when PSD2 is connected but no lines or statements exist yet', () => {
    expect(shouldOpenImportByDefault(true, false)).toBe(true);
  });
});

describe('computeVisibleCount', () => {
  it('resets to initial size, steps by page increment, and expands to all loaded items', () => {
    expect(computeVisibleCount(30, 52, 10, 20, 'reset')).toBe(10);
    expect(computeVisibleCount(30, 52, 10, 20, 'keep')).toBe(30);
    expect(computeVisibleCount(10, 52, 10, 20, 'more')).toBe(30);
    expect(computeVisibleCount(10, 52, 10, 20, 'all')).toBe(52);
  });
});

describe('resolveSuggestionVisibility', () => {
  it('folds secondary suggestions when a bookable PSD2 payment already explains the line', () => {
    expect(
      resolveSuggestionVisibility({
        hasPsd2Bookable: true,
        hasKidInvoiceSettle: false,
        strongVoucherCount: 0,
        weakVoucherCount: 0,
        strongSupplierCount: 1,
        weakSupplierCount: 0,
        strongMottakCount: 0,
        weakMottakCount: 3,
      }),
    ).toEqual({ foldAllSecondaryUnderPsd2: true, foldWeakSuggestions: true });
  });

  it('folds weak suggestions when a strong voucher match is present', () => {
    expect(
      resolveSuggestionVisibility({
        hasPsd2Bookable: false,
        hasKidInvoiceSettle: false,
        strongVoucherCount: 1,
        weakVoucherCount: 1,
        strongSupplierCount: 0,
        weakSupplierCount: 0,
        strongMottakCount: 0,
        weakMottakCount: 0,
      }),
    ).toEqual({ foldAllSecondaryUnderPsd2: false, foldWeakSuggestions: true });
  });

  it('keeps weak suggestions directly visible when no strong match exists', () => {
    expect(
      resolveSuggestionVisibility({
        hasPsd2Bookable: false,
        hasKidInvoiceSettle: false,
        strongVoucherCount: 0,
        weakVoucherCount: 1,
        strongSupplierCount: 0,
        weakSupplierCount: 0,
        strongMottakCount: 0,
        weakMottakCount: 2,
      }),
    ).toEqual({ foldAllSecondaryUnderPsd2: false, foldWeakSuggestions: false });
  });

  it('folds weak suggestions when a strong subledger settlement match is present', () => {
    expect(
      resolveSuggestionVisibility({
        hasPsd2Bookable: false,
        hasKidInvoiceSettle: false,
        strongVoucherCount: 0,
        weakVoucherCount: 1,
        strongSupplierCount: 0,
        weakSupplierCount: 0,
        strongSubledgerCount: 1,
        strongMottakCount: 0,
        weakMottakCount: 1,
      }),
    ).toEqual({ foldAllSecondaryUnderPsd2: false, foldWeakSuggestions: true });
  });
});

describe('buildPdfImportRequestOptions (foreign-currency double-FX guard)', () => {
  const eurPreview: PdfStatementPreview = {
    company_id: 1,
    filename: 'eur-statement.pdf',
    detected_bank: 'Wise',
    account_number: null,
    suggested_bank_account_id: 7,
    from_date: '2026-10-01',
    to_date: '2026-10-31',
    period: { from_date: '2026-10-01', to_date: '2026-10-31' },
    currency: 'EUR',
    page_count: 1,
    total_rows: 2,
    new_rows: 2,
    known_rows: 0,
    overlap_skipped_rows: 0,
    existing_in_period_rows: 0,
    skipped_unbooked: 0,
    opening_balance: '11500.00',
    closing_balance: '12650.00',
    has_verified_balance: true,
    extraction_method: 'deterministic',
    already_imported: false,
    warnings: [],
    transactions: [
      {
        booking_date: '2026-10-10',
        value_date: null,
        direction: 'inn',
        amount: '1150.00',
        currency: 'NOK',
        original_currency: 'EUR',
        original_amount: '100.00',
        counterparty_name: 'Kunde AS',
        remittance: 'Faktura 1',
        kid: null,
        bank_reference: null,
        additional_info: null,
        status: 'ny',
      },
      {
        booking_date: '2026-10-12',
        value_date: null,
        direction: 'ut',
        amount: '230.00',
        currency: 'NOK',
        original_currency: 'EUR',
        original_amount: '20.00',
        counterparty_name: 'Gebyr',
        remittance: null,
        kid: null,
        bank_reference: null,
        additional_info: null,
        status: 'ny',
      },
    ],
  };

  it('omits NOK-converted preview balances when all rows are kept so backend applies FX once', () => {
    const opts = buildPdfImportRequestOptions(eurPreview, {
      bankAccountId: 7,
      excludedIndices: new Set(),
      skipExistingMatches: true,
      rawExchangeRate: '11,50',
    });
    expect(opts.transactions).toBeNull();
    expect(opts.opening_balance).toBeNull();
    expect(opts.closing_balance).toBeNull();
    expect(opts.exchange_rate).toBe('11.50');
  });

  it('tags kept preview rows as NOK, preserves original FX metadata, and clears exchange_rate when rows are excluded', () => {
    const opts = buildPdfImportRequestOptions(eurPreview, {
      bankAccountId: 7,
      excludedIndices: new Set([1]),
      skipExistingMatches: true,
      rawExchangeRate: '11,50',
    });
    expect(opts.opening_balance).toBeNull();
    expect(opts.closing_balance).toBeNull();
    expect(opts.exchange_rate).toBeNull();
    expect(opts.transactions).toHaveLength(1);
    expect(opts.transactions?.[0]?.amount).toBe('1150.00');
    expect(opts.transactions?.[0]?.currency).toBe('NOK');
    expect(opts.transactions?.[0]?.original_currency).toBe('EUR');
    expect(opts.transactions?.[0]?.original_amount).toBe('100.00');
  });

  it('omits original_currency and original_amount for native NOK preview rows', () => {
    const nokPreview: PdfStatementPreview = {
      ...eurPreview,
      currency: 'NOK',
      transactions: eurPreview.transactions.map((row) => ({
        ...row,
        currency: 'NOK',
        original_currency: null,
        original_amount: null,
      })),
    };
    const opts = buildPdfImportRequestOptions(nokPreview, {
      bankAccountId: 7,
      excludedIndices: new Set([1]),
      skipExistingMatches: true,
      rawExchangeRate: '',
    });
    expect(opts.transactions).toHaveLength(1);
    expect(opts.transactions?.[0]?.currency).toBe('NOK');
    expect(opts.transactions?.[0]?.original_currency).toBeUndefined();
    expect(opts.transactions?.[0]?.original_amount).toBeUndefined();
  });
});

describe('tenant-walled bank download helpers', () => {
  afterEach(() => {
    clearActiveCompany();
    vi.restoreAllMocks();
  });

  it('normalizes same-API download URLs to relative paths and rejects foreign origins', () => {
    expect(
      apiRelativeDownloadPath(
        'https://api.myntos.no/api/v1/companies/12/mottak/epost/5/fil',
        'https://api.myntos.no',
      ),
    ).toBe('/api/v1/companies/12/mottak/epost/5/fil');
    expect(apiRelativeDownloadPath('/api/v1/companies/12/peppol/innkommende/9/pdf', '')).toBe(
      '/api/v1/companies/12/peppol/innkommende/9/pdf',
    );
    expect(
      apiRelativeDownloadPath('https://evil.example/api/v1/companies/12/fil', 'https://api.myntos.no'),
    ).toBeNull();
    expect(apiRelativeDownloadPath('//evil.example/steal', 'https://api.myntos.no')).toBeNull();
  });

  it('enforces the company tenant wall and MIME sanitization on bank statement file downloads via requestBlob', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    setActiveCompany({ id: 12, name: 'Aktiv AS', verified_at: '2026-01-01T00:00:00Z' } as Company);
    await expect(fetchBankStatementFile(99, 4)).rejects.toBeInstanceOf(WrongCompanyError);
    expect(fetchSpy).not.toHaveBeenCalled();

    fetchSpy.mockResolvedValueOnce(
      new Response('<script>alert(1)</script>', {
        status: 200,
        headers: { 'Content-Type': 'text/html; charset=utf-8' },
      }),
    );
    const blob = await fetchBankStatementFile(12, 4);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(blob.type).toBe('application/octet-stream');
  });
});

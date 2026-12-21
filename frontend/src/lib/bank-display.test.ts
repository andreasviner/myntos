import { describe, expect, it } from 'vitest';
import {
  computeVisibleCount,
  formatLineDisplay,
  resolveSuggestionVisibility,
  shouldOpenImportByDefault,
} from './bank_page/line_display';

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
});

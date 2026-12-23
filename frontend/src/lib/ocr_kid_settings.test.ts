import { describe, expect, it } from 'vitest';

import type { BankAccount, Company } from './api';
import {
  buildKidPreviewRows,
  resolveInitialBankAccount,
  summarizeAccountKidSettings,
} from './ocr_kid_settings';

function makeAccount(overrides: Partial<BankAccount> = {}): BankAccount {
  return {
    id: 1,
    account: '15203491244',
    label: 'Driftskonto',
    iban: null,
    bic: null,
    is_primary: true,
    ocr_enabled: false,
    ocr_kid_format: 'dato_faktura',
    ocr_kid_length: null,
    ocr_kid_modulus: 'mod10',
    ...overrides,
  };
}

function makeCompany(bankAccounts: BankAccount[]): Company {
  return {
    id: 7,
    name: 'Testbedrift AS',
    orgnr: '999888777',
    is_private: false,
    vat_registered: true,
    vat_registered_from: null,
    in_foretaksregisteret: true,
    organisation_form: 'AS',
    vat_term_kind: 'standard',
    vat_term_months: 2,
    vat_meldinger_type: 'alminnelig',
    address_street: null,
    address_postal_code: null,
    address_city: null,
    bank_accounts: bankAccounts,
    verified: true,
    role: 'owner',
    permissions: ['organization:manage', 'ledger:read', 'ledger:write'],
    organization_id: 1,
    has_logo: false,
    logo_layout: 'standard',
    invoice_pdf_style: 'standard',
  } as unknown as Company;
}

describe('ocr_kid_settings helpers', () => {
  it('resolves preferred bank account, falling back to primary then first', () => {
    const primary = makeAccount({ id: 10, is_primary: true });
    const secondary = makeAccount({ id: 20, account: '15209988776', is_primary: false });
    const company = makeCompany([secondary, primary]);

    expect(resolveInitialBankAccount(company, 20)?.id).toBe(20);
    expect(resolveInitialBankAccount(company, 999)?.id).toBe(10);
    expect(resolveInitialBankAccount(company, null)?.id).toBe(10);
    expect(resolveInitialBankAccount(makeCompany([]), null)).toBeNull();
  });

  it('builds deduplicated preview rows honoring fixed length and upcoming invoice number', () => {
    const rows = buildKidPreviewRows({
      nextDocumentNumber: '42',
      issueDate: '2026-12-13',
      format: 'aar_faktura',
      length: 10,
      modulus: 'mod10',
    });

    // Next invoice 42 deduplicates against sample 42, leaving 2 distinct rows (42 and 1000).
    expect(rows).toHaveLength(2);
    expect(rows[0]!.label).toBe('Neste faktura (42)');
    expect(rows[0]!.length).toBe(10);
    expect(rows[0]!.kid.startsWith('202600042')).toBe(true);
    expect(rows[1]!.label).toBe('Faktura 1 000');
    expect(rows[1]!.length).toBe(10);
    expect(rows[1]!.kid.startsWith('202601000')).toBe(true);
  });

  it('summarizes account KID state clearly without em dashes', () => {
    const active = makeAccount({
      ocr_enabled: true,
      ocr_kid_format: 'aar_faktura',
      ocr_kid_length: 10,
      ocr_kid_modulus: 'mod10',
    });
    const text = summarizeAccountKidSettings(active);
    expect(text).toContain('1520.34.91244');
    expect(text).toContain('OCR aktiv');
    expect(text).toContain('10 siffer, MOD10');
    expect(text).not.toContain('\u2014');

    expect(summarizeAccountKidSettings(null)).toBe('Ingen bankkonto registrert ennå.');
  });
});

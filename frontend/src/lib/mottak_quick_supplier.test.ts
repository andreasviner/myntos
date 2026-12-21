import { describe, expect, it } from 'vitest';

import type { Party, RegisteredUnit } from './api';
import {
  findDuplicateSupplierByOrgnr,
  formatBrregStandingWarnings,
  formatBrregUnitNote,
  formatUnitAddressSummary,
  hasBrregStandingWarning,
  normalizeOrgnrDigits,
  resolveQuickSupplierCountry,
} from './mottak_quick_supplier';

function makeSupplier(overrides: Partial<Party>): Party {
  return {
    id: 1,
    party_type: 'leverandor',
    party_id: '20001',
    name: 'Eksempel Leverandør AS',
    orgnr: '912345678',
    address_line: null,
    postal_code: null,
    city: null,
    country: 'NO',
    balance_account_id: 2400,
    ...overrides,
  };
}

function makeUnit(overrides: Partial<RegisteredUnit>): RegisteredUnit {
  return {
    orgnr: '987654321',
    name: 'Nordisk Bygg AS',
    organisation_form: 'AS',
    organisation_form_description: 'Aksjeselskap',
    address_line: 'Storgata 12',
    postal_code: '0155',
    city: 'OSLO',
    registered_in_vat_register: true,
    registered_in_foretaksregisteret: true,
    bankrupt: false,
    under_liquidation: false,
    under_forced_liquidation: false,
    municipality: 'OSLO',
    municipality_number: '0301',
    country: 'NO',
    postal_address_line: null,
    postal_address_postal_code: null,
    postal_address_city: null,
    industry_code: null,
    industry_description: null,
    secondary_industries: [],
    website: null,
    phone: null,
    mobile: null,
    email: null,
    established_on: null,
    registered_on: null,
    registered_in_foretaksregisteret_on: null,
    registered_in_vat_register_on: null,
    last_submitted_annual_accounts: null,
    parent_orgnr: null,
    in_group: false,
    employees: null,
    language: null,
    sector_code: null,
    sector_description: null,
    capital: null,
    purpose: [],
    activity: [],
    former_names: [],
    registered_in_frivillighetsregisteret: false,
    registered_in_stiftelsesregisteret: false,
    is_subunit: false,
    ...overrides,
  };
}

describe('normalizeOrgnrDigits', () => {
  it('strips spaces, MVA suffix, and punctuation', () => {
    expect(normalizeOrgnrDigits('NO 912 345 678 MVA')).toBe('912345678');
    expect(normalizeOrgnrDigits('912.345.678')).toBe('912345678');
    expect(normalizeOrgnrDigits('  ')).toBe('');
  });
});

describe('findDuplicateSupplierByOrgnr', () => {
  it('matches an existing supplier regardless of formatting', () => {
    const suppliers = [
      makeSupplier({ id: 10, name: 'Uten orgnr', orgnr: null }),
      makeSupplier({ id: 11, name: 'Rørlegger AS', orgnr: '912 345 678' }),
    ];

    expect(findDuplicateSupplierByOrgnr(suppliers, '912345678')?.id).toBe(11);
    expect(findDuplicateSupplierByOrgnr(suppliers, 'NO 912 345 678 MVA')?.id).toBe(11);
    expect(findDuplicateSupplierByOrgnr(suppliers, '999999999')).toBeNull();
    expect(findDuplicateSupplierByOrgnr(suppliers, '91234')).toBeNull();
  });
});

describe('formatUnitAddressSummary', () => {
  it('formats street, postal code, and city cleanly when present', () => {
    expect(formatUnitAddressSummary(makeUnit({}))).toBe('Storgata 12, 0155 OSLO');
    expect(formatUnitAddressSummary(makeUnit({ address_line: null }))).toBe('0155 OSLO');
    expect(
      formatUnitAddressSummary(makeUnit({ address_line: null, postal_code: null, city: null })),
    ).toBe('');
  });
});

describe('formatBrregStandingWarnings', () => {
  it('flags bankrupt, liquidation, and deleted entities from Enhetsregisteret', () => {
    expect(hasBrregStandingWarning(makeUnit({}))).toBe(false);
    expect(formatBrregStandingWarnings(makeUnit({}))).toEqual([]);

    const bankrupt = makeUnit({ bankrupt: true, under_liquidation: true });
    expect(hasBrregStandingWarning(bankrupt)).toBe(true);
    expect(formatBrregStandingWarnings(bankrupt)).toEqual(['Registrert konkurs', 'Under avvikling']);
    expect(formatBrregUnitNote(bankrupt)).toContain('Registrert konkurs · Under avvikling');

    const deleted = makeUnit({ deleted_on: '2026-05-01' });
    expect(hasBrregStandingWarning(deleted)).toBe(true);
    expect(formatBrregStandingWarnings(deleted)[0]).toContain('Slettet i Enhetsregisteret');
  });
});

describe('formatBrregUnitNote', () => {
  it('includes both address and VAT registration status', () => {
    expect(formatBrregUnitNote(makeUnit({ registered_in_vat_register: true }))).toContain(
      'Storgata 12, 0155 OSLO · MVA-registrert',
    );
    expect(formatBrregUnitNote(makeUnit({ registered_in_vat_register: false }))).toContain(
      'Ikke i MVA-registeret',
    );
  });
});

describe('resolveQuickSupplierCountry', () => {
  it('returns valid ISO-2 codes and falls back to NO for display names or blanks', () => {
    expect(resolveQuickSupplierCountry(makeUnit({ country: 'NO' }))).toBe('NO');
    expect(resolveQuickSupplierCountry(makeUnit({ country: 'se' }))).toBe('SE');
    expect(resolveQuickSupplierCountry(makeUnit({ country: 'Norge' }))).toBe('NO');
    expect(resolveQuickSupplierCountry(makeUnit({ country: '' }))).toBe('NO');
    expect(resolveQuickSupplierCountry(makeUnit({ country: null }))).toBe('NO');
    expect(resolveQuickSupplierCountry(null)).toBe('NO');
  });
});

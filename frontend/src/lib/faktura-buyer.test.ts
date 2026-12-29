import { describe, expect, it } from 'vitest';
import type { Party, RegisteredUnit } from './api';
import {
  dedupeRegisterHits,
  evaluateBuyerCompleteness,
  filterSavedParties,
  formatBuyerAddressLine,
  formatBuyerOrgnr,
  summarizeAdvancedSettings,
} from './faktura-buyer';

function makeParty(overrides: Partial<Party> = {}): Party {
  return {
    id: 1,
    party_type: 'kunde',
    party_id: 'K-001',
    name: 'Bygg AS',
    orgnr: '923609016',
    address_line: 'Storgata 12',
    postal_code: '0155',
    city: 'Oslo',
    country: 'NO',
    default_buyer_reference: null,
    default_order_reference: null,
    reference_required: false,
    invoice_language: null,
    balance_account_id: 1500,
    ...overrides,
  };
}

function makeUnit(overrides: Partial<RegisteredUnit> = {}): RegisteredUnit {
  return {
    orgnr: '923609016',
    name: 'BYGG AS',
    organisation_form: 'AS',
    organisation_form_description: 'Aksjeselskap',
    address_line: 'Storgata 12',
    postal_code: '0155',
    city: 'Oslo',
    registered_in_vat_register: true,
    registered_in_foretaksregisteret: true,
    bankrupt: false,
    under_liquidation: false,
    under_forced_liquidation: false,
    municipality: 'Oslo',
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
    deleted_on: null,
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

describe('evaluateBuyerCompleteness', () => {
  it('returns empty state when no buyer fields are filled', () => {
    const res = evaluateBuyerCompleteness({
      partyId: null,
      name: '',
      orgnr: '',
      addressLine: '',
      postalCode: '',
      city: '',
      country: 'NO',
      isBusiness: true,
    });
    expect(res).toEqual({
      hasAnyData: false,
      complete: false,
      tone: 'empty',
      issueLabel: null,
    });
  });

  it('marks business with name and 9-digit orgnr as complete', () => {
    const res = evaluateBuyerCompleteness({
      partyId: null,
      name: 'Bygg AS',
      orgnr: '923 609 016',
      addressLine: 'Storgata 12',
      postalCode: '0155',
      city: 'Oslo',
      country: 'NO',
      isBusiness: true,
    });
    expect(res.complete).toBe(true);
    expect(res.tone).toBe('ok');
    expect(res.issueLabel).toBeNull();
  });

  it('marks private buyer with name and postal address as complete without orgnr', () => {
    const res = evaluateBuyerCompleteness({
      partyId: null,
      name: 'Kari Nordmann',
      orgnr: '',
      addressLine: 'Bakkeveien 4',
      postalCode: '7010',
      city: 'Trondheim',
      country: 'NO',
      isBusiness: false,
    });
    expect(res.complete).toBe(true);
    expect(res.tone).toBe('ok');
  });

  it('flags partial orgnr or missing address/orgnr as incomplete', () => {
    const partial = evaluateBuyerCompleteness({
      partyId: null,
      name: 'Bygg AS',
      orgnr: '92360',
      addressLine: '',
      postalCode: '',
      city: '',
      country: 'NO',
      isBusiness: true,
    });
    expect(partial.complete).toBe(false);
    expect(partial.tone).toBe('warn');
    expect(partial.issueLabel).toContain('9 siffer');

    const nameOnly = evaluateBuyerCompleteness({
      partyId: 5,
      name: 'Ufullstendig AS',
      orgnr: '',
      addressLine: '',
      postalCode: '',
      city: '',
      country: 'NO',
      isBusiness: true,
    });
    expect(nameOnly.complete).toBe(false);
    expect(nameOnly.tone).toBe('warn');
    expect(nameOnly.issueLabel).toContain('org.nr.');
  });

  it('flags deleted or bankrupt units even if fields are filled', () => {
    const deleted = evaluateBuyerCompleteness({
      partyId: null,
      name: 'Nedlagt AS',
      orgnr: '923609016',
      addressLine: 'Gate 1',
      postalCode: '0155',
      city: 'Oslo',
      country: 'NO',
      isBusiness: true,
      deletedOn: '2026-01-01',
    });
    expect(deleted.complete).toBe(false);
    expect(deleted.issueLabel).toContain('Slettet');
  });
});

describe('formatBuyerAddressLine & formatBuyerOrgnr', () => {
  it('formats street, postal code, city, and country cleanly', () => {
    expect(
      formatBuyerAddressLine({
        addressLine: 'Storgata 12',
        postalCode: '0155',
        city: 'Oslo',
        country: 'NO',
      }),
    ).toBe('Storgata 12, 0155 Oslo, Norge');
  });

  it('formats 9-digit orgnr with spaces', () => {
    expect(formatBuyerOrgnr('923609016')).toBe('923 609 016');
    expect(formatBuyerOrgnr('9236')).toBe('9236');
  });
});

describe('filterSavedParties & dedupeRegisterHits', () => {
  const parties = [
    makeParty({ id: 1, name: 'Nord Bygg AS', orgnr: '911111111', city: 'Bergen' }),
    makeParty({ id: 2, name: 'Byggmester Hansen AS', orgnr: '922222222', city: 'Oslo' }),
    makeParty({ id: 3, name: 'Fjord Elektro AS', orgnr: '933333333', city: 'Trondheim' }),
  ];

  it('ranks prefix matches ahead of substring matches', () => {
    const matches = filterSavedParties(parties, 'bygg');
    expect(matches.map((p) => p.id)).toEqual([2, 1]);
  });

  it('matches by orgnr digits and city', () => {
    expect(filterSavedParties(parties, '9333').map((p) => p.id)).toEqual([3]);
    expect(filterSavedParties(parties, 'bergen').map((p) => p.id)).toEqual([1]);
  });

  it('deduplicates Enhetsregisteret hits already saved as customers', () => {
    const units = [
      makeUnit({ orgnr: '922222222', name: 'BYGGMESTER HANSEN AS' }),
      makeUnit({ orgnr: '944444444', name: 'NYTT FIRMA AS' }),
    ];
    expect(dedupeRegisterHits(units, parties).map((u) => u.orgnr)).toEqual(['944444444']);
  });
});

describe('summarizeAdvancedSettings', () => {
  it('summarizes standard defaults quietly when nothing unusual is set', () => {
    const res = summarizeAdvancedSettings({
      deliveryPlace: 'Oslo',
      currencyCode: 'NOK',
      language: 'nb',
      discountMode: 'none',
      discountValue: '',
      kidEnabled: true,
      kidManual: false,
      isBusiness: true,
      reverseCharge: false,
      orderReference: '',
    });
    expect(res.defaultsText).toBe('Oslo · NOK · Norsk · KID');
    expect(res.activeChips).toEqual([]);
  });

  it('surfaces non-default choices as active chips', () => {
    const res = summarizeAdvancedSettings({
      deliveryPlace: 'Oslo',
      currencyCode: 'EUR',
      language: 'en',
      discountMode: 'percent',
      discountValue: '10',
      kidEnabled: false,
      kidManual: false,
      isBusiness: false,
      reverseCharge: true,
      orderReference: 'PO-42',
      pdfStyle: 'kontrast',
    });
    expect(res.activeChips).toEqual([
      'Privatperson',
      'Omvendt avgiftsplikt',
      'EUR',
      'Engelsk PDF',
      'Rabatt 10 %',
      'Uten KID',
      'PO PO-42',
      'Kontrast',
    ]);
  });

  it('ignores zero-formatted discounts and uses the invoice currency for foreign amount discounts', () => {
    const zeroPct = summarizeAdvancedSettings({
      deliveryPlace: 'Oslo',
      currencyCode: 'NOK',
      language: 'nb',
      discountMode: 'percent',
      discountValue: '0,00',
      kidEnabled: true,
      kidManual: false,
      isBusiness: true,
      reverseCharge: false,
      orderReference: '',
    });
    expect(zeroPct.activeChips).toEqual([]);

    const zeroAmt = summarizeAdvancedSettings({
      deliveryPlace: 'Oslo',
      currencyCode: 'NOK',
      language: 'nb',
      discountMode: 'amount',
      discountValue: '0.00',
      kidEnabled: true,
      kidManual: false,
      isBusiness: true,
      reverseCharge: false,
      orderReference: '',
    });
    expect(zeroAmt.activeChips).toEqual([]);

    const eurAmt = summarizeAdvancedSettings({
      deliveryPlace: 'Oslo',
      currencyCode: 'EUR',
      language: 'nb',
      discountMode: 'amount',
      discountValue: '50',
      kidEnabled: true,
      kidManual: false,
      isBusiness: true,
      reverseCharge: false,
      orderReference: '',
    });
    expect(eurAmt.activeChips).toContain('Rabatt 50 EUR');
  });
});

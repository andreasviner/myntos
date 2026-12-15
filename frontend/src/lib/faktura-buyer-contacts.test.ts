import { describe, expect, it } from 'vitest';
import type { PartyContact } from './api_erp';
import {
  formatContactChipMeta,
  matchesReferenceValue,
  sortPartyContacts,
} from './faktura/buyer_contacts';

function contact(overrides: Partial<PartyContact> = {}): PartyContact {
  return {
    id: 1,
    company_id: 10,
    party_id: 20,
    party_name: 'Bygg AS',
    party_type: 'kunde',
    full_name: 'Ola Nordmann',
    role_title: null,
    email: null,
    phone: null,
    is_primary: false,
    notes: null,
    created_at: '2026-12-01T10:00:00Z',
    ...overrides,
  };
}

describe('sortPartyContacts', () => {
  it('places primary contacts first and sorts the rest alphabetically in Norwegian', () => {
    const items = [
      contact({ id: 1, full_name: 'Åse Berg' }),
      contact({ id: 2, full_name: 'Kari Hansen', is_primary: true }),
      contact({ id: 3, full_name: 'Anders Bakke' }),
      contact({ id: 4, full_name: '   ' }),
    ];

    expect(sortPartyContacts(items).map((c) => c.full_name)).toEqual([
      'Kari Hansen',
      'Anders Bakke',
      'Åse Berg',
    ]);
  });
});

describe('formatContactChipMeta', () => {
  it('returns trimmed role title or null when absent', () => {
    expect(formatContactChipMeta(contact({ role_title: '  Prosjektleder  ' }))).toBe(
      'Prosjektleder',
    );
    expect(formatContactChipMeta(contact({ role_title: '   ' }))).toBeNull();
    expect(formatContactChipMeta(contact({ role_title: null }))).toBeNull();
  });
});

describe('matchesReferenceValue', () => {
  it('matches case-insensitively with surrounding whitespace ignored', () => {
    const c = contact({ full_name: 'Ola Nordmann' });
    expect(matchesReferenceValue(c, 'ola nordmann')).toBe(true);
    expect(matchesReferenceValue(c, '  Ola Nordmann  ')).toBe(true);
    expect(matchesReferenceValue(c, 'Ola Nordmann, avd. 2')).toBe(false);
    expect(matchesReferenceValue(c, '')).toBe(false);
  });
});

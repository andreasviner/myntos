import { describe, expect, it } from 'vitest';

import type { CompanyCatalogue } from './api';
import { normalizeFavoritesList } from './favorites';
import { allCatalogueDirectAccounts } from './mottak_account_picker';

describe('favorites navigation helpers (#46)', () => {
  it('filters unknown paths, deduplicates preserving order, and caps at 12', () => {
    const raw = [
      '/bank/',
      '/mva/',
      '/bank/',
      'https://evil.example/',
      '/not-a-real-route/',
      42,
      null,
      '  /timer/  ',
    ];
    expect(normalizeFavoritesList(raw)).toEqual(['/bank/', '/mva/', '/timer/']);

    const fifteen = [
      '/bank/',
      '/betalinger/',
      '/firmakort/',
      '/leverandorfaktura/',
      '/tilbud/',
      '/parter/',
      '/produkter/',
      '/timer/',
      '/reise/',
      '/bilag/',
      '/regnskap/',
      '/kontoplan/',
      '/mva/',
      '/lonn/',
      '/saft/',
    ];
    expect(normalizeFavoritesList(fifteen)).toHaveLength(12);
    expect(normalizeFavoritesList(fifteen)[11]).toBe('/kontoplan/');
  });
});

describe('allCatalogueDirectAccounts (#41, #42)', () => {
  const sampleCatalogue: CompanyCatalogue = {
    vat_registered: true,
    vat_registered_from: null,
    vat_registered_until: null,
    segments: [],
    types: [],
    tax_codes: [],
    max_attachment_bytes: 10_000_000,
    accounts: [
      { number: '6800', description: 'Kontorrekvisita', account_type: 'kostnad' },
      { number: '3000', description: 'Salgsinntekt, avgiftspliktig', account_type: 'inntekt' },
    ],
    standard_accounts: [
      { number: '8079', description: 'Annen finansinntekt', account_type: 'inntekt' },
      { number: '6800', description: 'Kontorrekvisita', account_type: 'kostnad' },
    ],
  };

  it('merges standard_accounts (e.g. 8079) without duplicating active accounts', () => {
    const merged = allCatalogueDirectAccounts(sampleCatalogue);
    expect(merged.map((a) => a.number)).toEqual(['6800', '3000', '8079']);
    expect(merged.find((a) => a.number === '8079')?.standard).toBe(true);
    expect(merged.find((a) => a.number === '6800')?.standard).toBeUndefined();
  });

  it('adds 1500 bridge on incoming bank lines and 2400 bridge on outgoing bank lines', () => {
    const incoming = allCatalogueDirectAccounts(sampleCatalogue, { bankDirection: 'inn' });
    expect(incoming[0]?.number).toBe('1500');
    expect(incoming.some((a) => a.number === '2400')).toBe(false);
    expect(incoming.some((a) => a.number === '8079')).toBe(true);

    const outgoing = allCatalogueDirectAccounts(sampleCatalogue, { bankDirection: 'ut' });
    expect(outgoing[0]?.number).toBe('2400');
    expect(outgoing.some((a) => a.number === '1500')).toBe(false);
    expect(outgoing.some((a) => a.number === '8079')).toBe(true);
  });

  it('returns empty list when catalogue is null', () => {
    expect(allCatalogueDirectAccounts(null)).toEqual([]);
  });
});

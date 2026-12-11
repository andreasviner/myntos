import { describe, expect, it } from 'vitest';

import {
  COMMON_COUNTRY_CODES,
  countryDisplayName,
  countryOptionLabel,
  listCountryOptions,
  normaliseCountryCode,
} from './countries';

describe('ISO 3166-1 alpha-2 country helpers', () => {
  it('normalises valid two-letter codes and rejects malformed values', () => {
    expect(normaliseCountryCode('no')).toBe('NO');
    expect(normaliseCountryCode(' de ')).toBe('DE');
    expect(normaliseCountryCode('SWE')).toBeNull();
    expect(normaliseCountryCode('12')).toBeNull();
    expect(normaliseCountryCode('')).toBeNull();
    expect(normaliseCountryCode(null)).toBeNull();
  });

  it('resolves Bokmål and English country names and formats option labels', () => {
    expect(countryDisplayName('NO', 'nb')).toBe('Norge');
    expect(countryDisplayName('DE', 'nb')).toBe('Tyskland');
    expect(countryDisplayName('DE', 'en')).toBe('Germany');
    expect(countryOptionLabel('SE', 'nb')).toBe('Sverige (SE)');
    expect(countryOptionLabel('SE', 'en')).toBe('Sweden (SE)');
  });

  it('lists Norway first with no duplicate or non-country codes', () => {
    const { common, other } = listCountryOptions('nb');
    expect(common[0]?.code).toBe('NO');
    expect(common.length).toBe(COMMON_COUNTRY_CODES.length);

    const allCodes = [...common, ...other].map((item) => item.code);
    expect(new Set(allCodes).size).toBe(allCodes.length);
    expect(allCodes).not.toContain('EU');
    expect(allCodes).not.toContain('ZZ');
    expect(allCodes).toContain('JP');
  });
});

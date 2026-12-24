import { describe, expect, it } from 'vitest';

import rawYrkeskoder from './data/yrkeskoder.json';
import {
  LEGACY_DEFAULT_OCCUPATION_CODE,
  formatOccupationLabel,
  occupationName,
  parseOccupations,
  searchOccupations,
} from './yrkeskoder';

describe('SSB Klass 145 STYRK-98 occupation catalog helpers', () => {
  const catalog = parseOccupations(rawYrkeskoder);

  it('loads the real STYRK-98 catalog containing daglig leder codes and legacy 1120105', () => {
    expect(catalog.length).toBeGreaterThan(4000);
    expect(occupationName(catalog, '1310101')).toMatch(/daglig leder/i);
    expect(occupationName(catalog, '1210203')).toMatch(/daglig leder/i);
    expect(occupationName(catalog, LEGACY_DEFAULT_OCCUPATION_CODE)).toMatch(/fylkesmann/i);
  });

  it('ranks exact code, code prefix, name prefix, word start, and substring matches', () => {
    const byCode = searchOccupations(catalog, '1310101', 5);
    expect(byCode[0]?.code).toBe('1310101');

    const byName = searchOccupations(catalog, 'daglig leder', 15);
    expect(byName.length).toBeGreaterThan(0);
    expect(byName.every((o) => o.name.toLowerCase().includes('daglig'))).toBe(true);
    expect(byName.some((o) => o.code === '1310101' || o.code === '1210203')).toBe(true);

    expect(searchOccupations(catalog, '   ')).toEqual([]);
    expect(searchOccupations(catalog, 'zzznonexistentoccupationzzz')).toEqual([]);
  });

  it('formats labels cleanly both before and after catalog load', () => {
    expect(formatOccupationLabel(null, catalog)).toBe('');
    expect(formatOccupationLabel('', catalog)).toBe('');
    expect(formatOccupationLabel('1310101', null)).toBe('1310101');
    expect(formatOccupationLabel('1310101', catalog)).toContain('1310101');
    expect(formatOccupationLabel('1310101', catalog)).toMatch(/daglig leder/i);
    expect(formatOccupationLabel('9999999', catalog)).toBe('9999999');
  });
});

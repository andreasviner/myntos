import { describe, expect, it } from 'vitest';

import {
  normalizeNorwegianDecimal,
  parseNorwegianAmount,
  parseNorwegianNumber,
} from './number_parse';

describe('parseNorwegianAmount', () => {
  it('reads Norwegian thousands-dot grouping without shrinking amounts by 1000x', () => {
    expect(parseNorwegianAmount('100.000')).toBe('100000');
    expect(parseNorwegianAmount('1.500')).toBe('1500');
    expect(parseNorwegianAmount('1.500', { decimals: 4 })).toBe('1500');
    expect(parseNorwegianAmount('25.000')).toBe('25000');
    expect(parseNorwegianAmount('1.250.000')).toBe('1250000');
    expect(parseNorwegianAmount('10.000.000')).toBe('10000000');
    expect(parseNorwegianAmount('-100.000')).toBe('-100000');
    expect(parseNorwegianAmount('−1.500')).toBe('-1500');
  });

  it('handles mixed dot and comma separators in both Norwegian and English styles', () => {
    expect(parseNorwegianAmount('100.000,50')).toBe('100000.50');
    expect(parseNorwegianAmount('1.250.000,75')).toBe('1250000.75');
    expect(parseNorwegianAmount('100,000.50')).toBe('100000.50');
    expect(parseNorwegianAmount('1,250,000.75')).toBe('1250000.75');
    expect(parseNorwegianAmount('1,000,000')).toBe('1000000');
  });

  it('strips spaces, NBSP, narrow NBSP, and optional kr/NOK currency tokens', () => {
    expect(parseNorwegianAmount('100 000')).toBe('100000');
    expect(parseNorwegianAmount('100\u00a0000,50 kr')).toBe('100000.50');
    expect(parseNorwegianAmount('NOK 1.500')).toBe('1500');
    expect(parseNorwegianAmount('NOK -1.500')).toBe('-1500');
    expect(parseNorwegianAmount('-NOK\u00a01,234.50')).toBe('-1234.50');
    expect(parseNorwegianAmount('\u2212kr 500,50')).toBe('-500.50');
    expect(parseNorwegianAmount('kr. 25.000,00')).toBe('25000.00');
    expect(parseNorwegianAmount('1\u202f234,56')).toBe('1234.56');
  });

  it('preserves genuine decimal dots (1-2 decimals, 4+ decimals, leading zero, or exchange rates)', () => {
    expect(parseNorwegianAmount('1.5')).toBe('1.5');
    expect(parseNorwegianAmount('1.50')).toBe('1.50');
    expect(parseNorwegianAmount('0.500', { decimals: 4 })).toBe('0.500');
    expect(parseNorwegianAmount('0.125', { decimals: 4 })).toBe('0.125');
    expect(parseNorwegianAmount('10.5234', { decimals: 6 })).toBe('10.5234');
    expect(parseNorwegianAmount('11.452', { decimals: 6, allowThousandsDot: false })).toBe('11.452');
    expect(parseNorwegianAmount('2.375', { decimals: 6, allowThousandsDot: false })).toBe('2.375');
    expect(parseNorwegianAmount('1000.500', { decimals: 4 })).toBe('1000.500');
  });

  it('handles English locale decimals without turning 2.375 into 2375', () => {
    expect(parseNorwegianAmount('2.375', { decimals: 4, locale: 'en' })).toBe('2.375');
    expect(parseNorwegianAmount('1.500', { decimals: 4, locale: 'en' })).toBe('1.500');
    // When limited to 2 decimals in English mode, 2.375 is rejected instead of becoming 2375.
    expect(parseNorwegianAmount('2.375', { decimals: 2, locale: 'en' })).toBeNull();
    // English thousands comma still works cleanly.
    expect(parseNorwegianAmount('1,500', { decimals: 2, locale: 'en' })).toBe('1500');
    expect(parseNorwegianAmount('45,000', { decimals: 2, locale: 'en' })).toBe('45000');
    expect(parseNorwegianAmount('1,234.56', { decimals: 2, locale: 'en' })).toBe('1234.56');
    // Unambiguous multi-dot Norwegian thousands remain supported.
    expect(parseNorwegianAmount('1.250.000', { decimals: 2, locale: 'en' })).toBe('1250000');
  });

  it('handles Norwegian thousands dots (45.000, 1.500) without silently converting 2.375 to 2375', () => {
    expect(parseNorwegianAmount('45.000', { locale: 'nb' })).toBe('45000');
    expect(parseNorwegianAmount('1.500', { locale: 'nb' })).toBe('1500');
    expect(parseNorwegianAmount('2.375', { decimals: 4, locale: 'nb' })).toBe('2.375');
    expect(parseNorwegianAmount('2.375', { decimals: 2, locale: 'nb' })).toBeNull();
    expect(parseNorwegianAmount('12 500 kr', { locale: 'nb' })).toBe('12500');
    expect(parseNorwegianAmount('12 500,50 kr', { locale: 'nb' })).toBe('12500.50');
    expect(parseNorwegianAmount('12 500 eur', { locale: 'nb' })).toBeNull();
    expect(parseNorwegianAmount('tolv tusen', { locale: 'nb' })).toBeNull();
  });

  it('respects document.documentElement.dataset.lang when locale is omitted', () => {
    const prevDoc = (globalThis as { document?: unknown }).document;
    const mockDoc = { documentElement: { dataset: { lang: 'en' as string } } };
    (globalThis as { document?: unknown }).document = mockDoc;
    try {
      expect(parseNorwegianAmount('2.375', { decimals: 4 })).toBe('2.375');
      expect(parseNorwegianAmount('2.375', { decimals: 2 })).toBeNull();
      mockDoc.documentElement.dataset.lang = 'nb';
      expect(parseNorwegianAmount('45.000', { decimals: 2 })).toBe('45000');
    } finally {
      if (prevDoc === undefined) delete (globalThis as { document?: unknown }).document;
      else (globalThis as { document?: unknown }).document = prevDoc;
    }
  });

  it('rejects malformed input and respects decimal precision limits', () => {
    expect(parseNorwegianAmount('')).toBeNull();
    expect(parseNorwegianAmount('   ')).toBeNull();
    expect(parseNorwegianAmount('  ', { emptyAsZero: true })).toBe('0');
    expect(parseNorwegianAmount('12a')).toBeNull();
    expect(parseNorwegianAmount('1,2,3')).toBeNull();
    expect(parseNorwegianAmount('1.2.3')).toBeNull();
    expect(parseNorwegianAmount('1,005', { decimals: 2 })).toBeNull();
    expect(parseNorwegianAmount('1..000,50')).toBeNull();
    expect(parseNorwegianAmount('100.00,50')).toBeNull();
    expect(parseNorwegianAmount('12.34,50')).toBeNull();
    expect(parseNorwegianAmount('1000.000,50')).toBeNull();
    expect(parseNorwegianAmount('0.500,50')).toBeNull();
    expect(parseNorwegianAmount('0,500.50')).toBeNull();
    expect(parseNorwegianAmount('1,2.50')).toBeNull();
    expect(parseNorwegianAmount('-NOK -500')).toBeNull();
    expect(parseNorwegianAmount('--500')).toBeNull();
    expect(parseNorwegianAmount('kr', { emptyAsZero: true })).toBeNull();
    expect(parseNorwegianAmount('-NOK', { emptyAsZero: true })).toBeNull();
    expect(parseNorwegianAmount('.500')).toBeNull();
  });
});

describe('normalizeNorwegianDecimal & parseNorwegianNumber', () => {
  it('normalizes valid Norwegian amounts and preserves empty strings', () => {
    expect(normalizeNorwegianDecimal('')).toBe('');
    expect(normalizeNorwegianDecimal('100.000')).toBe('100000');
    expect(normalizeNorwegianDecimal('1.500,50')).toBe('1500.50');
    expect(normalizeNorwegianDecimal('650.000 kr')).toBe('650000');
    expect(normalizeNorwegianDecimal('11.452', { allowThousandsDot: false })).toBe('11.452');
  });

  it('returns finite numbers for previews and null for invalid text', () => {
    expect(parseNorwegianNumber('100.000')).toBe(100000);
    expect(parseNorwegianNumber('1.500')).toBe(1500);
    expect(parseNorwegianNumber('1.500,25')).toBe(1500.25);
    expect(parseNorwegianNumber('abc')).toBeNull();
  });
});

import { describe, expect, it } from 'vitest';

import { parseNorwegianDecimal, parsePositiveAmount, parsePositiveKm } from './number_parse';

describe('parsePositiveKm', () => {
  it('parses Norwegian thousands dots and spaces without shrinking by 1000x', () => {
    expect(parsePositiveKm('1.200', 'nb')).toBe('1200');
    expect(parsePositiveKm('1 200', 'nb')).toBe('1200');
    expect(parsePositiveKm('1\u00a0200', 'nb')).toBe('1200');
    expect(parsePositiveKm('1.200,5', 'nb')).toBe('1200.5');
    expect(parsePositiveKm('1 200,5', 'nb')).toBe('1200.5');
    expect(parsePositiveKm('1.200 km', 'nb')).toBe('1200');
    expect(parsePositiveKm('12,5', 'nb')).toBe('12.5');
    expect(parsePositiveKm('12.5', 'nb')).toBe('12.5');
    expect(parsePositiveKm('1.000.000', 'nb')).toBe('1000000');
  });

  it('handles English thousands commas and decimals cleanly', () => {
    expect(parsePositiveKm('1,200', 'en')).toBe('1200');
    expect(parsePositiveKm('1,200.5', 'en')).toBe('1200.5');
    expect(parsePositiveKm('12.5', 'en')).toBe('12.5');
  });

  it('rejects zero, negative, ambiguous 3-decimal, or non-numeric km values', () => {
    expect(parsePositiveKm('0', 'nb')).toBeNull();
    expect(parsePositiveKm('0,00', 'nb')).toBeNull();
    expect(parsePositiveKm('-50', 'nb')).toBeNull();
    expect(parsePositiveKm('', 'nb')).toBeNull();
    expect(parsePositiveKm('abc', 'nb')).toBeNull();
    expect(parsePositiveKm('1.234', 'nb')).toBeNull();
    expect(parsePositiveKm('1.234', 'en')).toBeNull();
  });
});

describe('parsePositiveAmount', () => {
  it('parses Norwegian and English currency amounts accurately', () => {
    expect(parsePositiveAmount('1.200', 'nb')).toBe('1200');
    expect(parsePositiveAmount('1 200,50 kr', 'nb')).toBe('1200.50');
    expect(parsePositiveAmount('NOK 1.200,50', 'nb')).toBe('1200.50');
    expect(parsePositiveAmount('12,5', 'nb')).toBe('12.5');
    expect(parsePositiveAmount('1,200.50', 'en')).toBe('1200.50');
    expect(parsePositiveAmount('0', 'nb')).toBeNull();
    expect(parsePositiveAmount('-100', 'nb')).toBeNull();
    expect(parsePositiveAmount('12 500 eur', 'nb')).toBeNull();
  });
});

describe('parseNorwegianDecimal', () => {
  it('supports negative values when called directly and rejects malformed input', () => {
    expect(parseNorwegianDecimal('-1.500,25', { locale: 'nb' })).toBe('-1500.25');
    expect(parseNorwegianDecimal('1.2.3', { locale: 'nb' })).toBeNull();
    expect(parseNorwegianDecimal('1,2,3', { locale: 'nb' })).toBeNull();
    expect(parseNorwegianDecimal('1.2,50', { locale: 'nb' })).toBeNull();
    expect(parseNorwegianDecimal('1,2.50', { locale: 'en' })).toBeNull();
    expect(parsePositiveAmount('1.2,50', 'nb')).toBeNull();
    expect(parsePositiveKm('1,2.50', 'en')).toBeNull();
  });
});

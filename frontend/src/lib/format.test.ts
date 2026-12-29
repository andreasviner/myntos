import { afterEach, describe, expect, it } from 'vitest';

import {
  companyFileSlug,
  companyOrgnrLabel,
  fileSize,
  formatDecimalDisplay,
  formatDecimalInput,
  formatExchangeRateValue,
  formatIban,
  formatPriceInput,
  isoDate,
  isoDateDotted,
  isoToUtcDayMs,
  kontonummer,
  kroner,
  orgnummer,
} from './format';
import { LANG_STORAGE_KEY } from './i18n';

describe('format helpers', () => {
  describe('isoDate', () => {
    it('formats plain ISO dates in Norwegian locale without timezone shift', () => {
      const formatted = isoDate('2026-03-14');
      expect(formatted).toContain('14');
      expect(formatted).toContain('2026');
      expect(formatted.toLowerCase()).toContain('mar');
    });

    it('extracts and formats the leading date from ISO datetime timestamps', () => {
      const utc = isoDate('2026-11-30T01:22:34.123456Z');
      expect(utc).toBe(isoDate('2026-11-30'));

      const offset = isoDate('2026-03-14T23:59:59+02:00');
      expect(offset).toBe(isoDate('2026-03-14'));
    });

    it('handles leap day correctly and rejects impossible calendar dates', () => {
      expect(isoDate('2024-02-29')).toContain('29');
      expect(isoDate('2026-02-29')).toBe('2026-02-29');
      expect(isoDate('2026-02-30')).toBe('2026-02-30');
      expect(isoDate('2026-13-01')).toBe('2026-13-01');
      expect(isoDate('2026-00-10')).toBe('2026-00-10');
      expect(isoDate('2026-04-31')).toBe('2026-04-31');
    });

    it('returns unparseable input unchanged without throwing', () => {
      expect(isoDate('')).toBe('');
      expect(isoDate('not-a-date')).toBe('not-a-date');
      expect(isoDate('2026-03-xx')).toBe('2026-03-xx');
      expect(isoDate('14.03.2026')).toBe('14.03.2026');
      expect(isoDate('2026-03-14foo')).toBe('2026-03-14foo');
    });
  });

  describe('other formatters', () => {
    it('formats kroner, kontonummer, orgnummer and fileSize', () => {
      expect(kroner('1234.50')).toContain('234,50');
      expect(kroner('-0.00')).toBe(kroner('0.00'));
      expect(kroner('invalid')).toBe('invalid kr');
      expect(isoDateDotted('2026-03-14')).toBe('14.03.2026');
      expect(isoDateDotted('2026-03-14T12:34:56Z')).toBe('14.03.2026');
      expect(isoDateDotted('2026-02-30')).toBe('2026-02-30');
      expect(isoDateDotted('2026-03-14foo')).toBe('2026-03-14foo');
      expect(isoDateDotted('not-a-date')).toBe('not-a-date');
      expect(isoToUtcDayMs('2026-03-14T12:34:56Z')).toBe(isoToUtcDayMs('2026-03-14'));
      expect(kontonummer('15062033158')).toBe('1506.20.33158');
      expect(kontonummer('DE89370400440532013000')).toBe('DE89 3704 0044 0532 0130 00');
      expect(kontonummer('1234')).toBe('1234');
      expect(formatIban('no9386011117947')).toBe('NO93 8601 1117 947');
      expect(formatIban('not-iban')).toBe('not-iban');
      expect(orgnummer('938193045')).toBe('938 193 045');
      expect(orgnummer('123')).toBe('123');
      expect(orgnummer(null)).toBe('');
      expect(orgnummer(undefined)).toBe('');
      expect(companyOrgnrLabel('938193045')).toBe('Org.nr. 938 193 045');
      expect(companyOrgnrLabel(null)).toBe('Privatperson (uten org.nr.)');
      expect(companyFileSlug({ id: 42, orgnr: '938193045' })).toBe('938193045');
      expect(companyFileSlug({ id: 42, orgnr: null })).toBe('privat-42');
      expect(fileSize(512)).toBe('512 B');
      expect(fileSize(2048)).toBe('2 kB');
      expect(fileSize(1.5 * 1024 * 1024)).toBe('1,5 MB');
    });

    it('formats kroner and dates in English locale when English is active', () => {
      const store = new Map([[LANG_STORAGE_KEY, 'en']]);
      (globalThis as unknown as { window?: unknown }).window = {
        localStorage: {
          getItem: (k: string) => store.get(k) ?? null,
          setItem: (k: string, v: string) => store.set(k, v),
          removeItem: (k: string) => store.delete(k),
        },
      };
      try {
        expect(kroner('1234.50')).toContain('1,234.50');
        expect(kroner('-0.00')).toBe(kroner('0.00'));
        expect(kroner('invalid')).toBe('NOK invalid');
        const date = isoDate('2026-05-14');
        expect(date).toContain('14');
        expect(date).toContain('May');
        expect(date).toContain('2026');
      } finally {
        delete (globalThis as unknown as { window?: unknown }).window;
      }
    });
  });

  describe('decimal formatters', () => {
    it('strips PostgreSQL Numeric trailing zeros in Norwegian locale without float math', () => {
      expect(formatDecimalInput('1.000')).toBe('1');
      expect(formatDecimalInput('0.000')).toBe('0');
      expect(formatDecimalInput('-0.000')).toBe('0');
      expect(formatDecimalInput('25.000000')).toBe('25');
      expect(formatDecimalInput('12.5000')).toBe('12,5');
      expect(formatDecimalInput('11.110000')).toBe('11,11');
      expect(formatDecimalInput('0.250000')).toBe('0,25');
      expect(formatDecimalInput('1250.000')).toBe('1250');
      expect(formatDecimalInput('')).toBe('');
      expect(formatDecimalInput(null)).toBe('');
      expect(formatDecimalInput(undefined)).toBe('');
    });

    it('formats unit prices with clean integers, two-digit øre, and full sub-øre precision', () => {
      expect(formatPriceInput('10.0000')).toBe('10');
      expect(formatPriceInput('1250.0000')).toBe('1250');
      expect(formatPriceInput('0.0000')).toBe('0');
      expect(formatPriceInput('10.5000')).toBe('10,50');
      expect(formatPriceInput('10.0500')).toBe('10,05');
      expect(formatPriceInput('10.5625')).toBe('10,5625');
      expect(formatPriceInput('0.4500')).toBe('0,45');
    });

    it('formats grouped display decimals and 4+ decimal exchange rates cleanly', () => {
      expect(formatDecimalDisplay('1250.500')).toBe('1\u00a0250,5');
      expect(formatDecimalDisplay('25.000000')).toBe('25');
      expect(formatExchangeRateValue('1.00000000')).toBe('1');
      expect(formatExchangeRateValue('11.42500000')).toBe('11,4250');
      expect(formatExchangeRateValue('11.42567800')).toBe('11,425678');
    });

    it('uses dot decimal and comma grouping when English is active', () => {
      const store = new Map([[LANG_STORAGE_KEY, 'en']]);
      (globalThis as unknown as { window?: unknown }).window = {
        localStorage: {
          getItem: (k: string) => store.get(k) ?? null,
          setItem: (k: string, v: string) => store.set(k, v),
          removeItem: (k: string) => store.delete(k),
        },
      };
      try {
        expect(formatDecimalInput('12.5000')).toBe('12.5');
        expect(formatPriceInput('10.5000')).toBe('10.50');
        expect(formatDecimalDisplay('1250.500')).toBe('1,250.5');
        expect(formatExchangeRateValue('11.42500000')).toBe('11.4250');
      } finally {
        delete (globalThis as unknown as { window?: unknown }).window;
      }
    });
  });
});

afterEach(() => {
  delete (globalThis as unknown as { window?: unknown }).window;
});

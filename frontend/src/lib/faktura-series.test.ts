import { afterEach, describe, expect, it, vi } from 'vitest';

import type { InvoiceNumberSeries } from './api';
import {
  clampSeriesDigits,
  formatInvoicePreview,
  modeBounds,
  normalizeDocumentPrefix,
  validateSeriesInput,
  validateSeriesPrefix,
} from './faktura-series';

function makeSeries(overrides: Partial<InvoiceNumberSeries> = {}): InvoiceNumberSeries {
  return {
    number_format: 'year_sequence',
    sequence_digits: 4,
    year_digits: 4,
    year_separator: '-',
    sequential_digits: 1,
    current_year: 2026,
    next_number: 1,
    next_document_number: '2026-0001',
    next_payment_reference: '20261211202600013',
    minimum_next_number: 1,
    highest_issued_number: null,
    sequential_next_number: 29,
    sequential_minimum_next_number: 29,
    sequential_highest_issued: 28,
    year_next_number: 1,
    year_minimum_next_number: 1,
    year_highest_issued: null,
    issued_count: 28,
    ...overrides,
  };
}

describe('formatInvoicePreview', () => {
  it('formats yearly numbers with configurable digits and optional hyphen', () => {
    expect(formatInvoicePreview('year_sequence', 1, 2026)).toBe('2026-0001');
    expect(formatInvoicePreview('year_sequence', 29, 2026)).toBe('2026-0029');
    expect(formatInvoicePreview('year_sequence', 10000, 2026)).toBe('2026-10000');
    expect(formatInvoicePreview('year_sequence', 7, 2026, { digits: 3, separator: '-' })).toBe(
      '2026-007',
    );
    expect(formatInvoicePreview('year_sequence', 7, 2026, { digits: 4, separator: '' })).toBe(
      '20260007',
    );
    expect(formatInvoicePreview('year_sequence', 7, 2026, { digits: 6, separator: '' })).toBe(
      '2026000007',
    );
  });

  it('formats sequential numbers plain or zero-padded', () => {
    expect(formatInvoicePreview('sequential', 1, 2026)).toBe('1');
    expect(formatInvoicePreview('sequential', 1051, 2026)).toBe('1051');
    expect(formatInvoicePreview('sequential', 1, 2026, { digits: 4 })).toBe('0001');
    expect(formatInvoicePreview('sequential', 1051, 2026, { digits: 5 })).toBe('01051');
  });

  it('clamps digit counts to mode bounds', () => {
    expect(clampSeriesDigits('year_sequence', 1)).toBe(2);
    expect(clampSeriesDigits('year_sequence', 9)).toBe(6);
    expect(clampSeriesDigits('sequential', 0)).toBe(1);
    expect(clampSeriesDigits('sequential', 8)).toBe(6);
  });
});

describe('modeBounds', () => {
  it('picks the matching counter, digits, separator, and minimum for each format', () => {
    const series = makeSeries({ year_digits: 3, year_separator: '', sequential_digits: 5 });
    expect(modeBounds(series, 'year_sequence')).toEqual({
      nextNumber: 1,
      minimumNextNumber: 1,
      highestIssued: null,
      digits: 3,
      separator: '',
    });
    expect(modeBounds(series, 'sequential')).toEqual({
      nextNumber: 29,
      minimumNextNumber: 29,
      highestIssued: 28,
      digits: 5,
      separator: '',
    });
  });
});

describe('validateSeriesInput', () => {
  it('accepts integers at or above the minimum', () => {
    expect(validateSeriesInput('1', 1, 'year_sequence', 2026)).toEqual({ ok: true, value: 1 });
    expect(validateSeriesInput('29', 29, 'sequential', 2026)).toEqual({ ok: true, value: 29 });
  });

  it('rejects non-integers, out-of-range values, and moving backwards', () => {
    expect(validateSeriesInput('', 1, 'year_sequence', 2026).ok).toBe(false);
    expect(validateSeriesInput('12.5', 1, 'year_sequence', 2026).ok).toBe(false);
    expect(validateSeriesInput('1000000000', 1, 'sequential', 2026).ok).toBe(false);

    const backYear = validateSeriesInput('3', 5, 'year_sequence', 2026, {
      digits: 3,
      separator: '',
    });
    expect(backYear.ok).toBe(false);
    if (!backYear.ok) expect(backYear.message).toContain('2026005');

    const backSeq = validateSeriesInput('28', 29, 'sequential', 2026);
    expect(backSeq.ok).toBe(false);
    if (!backSeq.ok) expect(backSeq.message).toContain('29');

    const backSeqPadded = validateSeriesInput('28', 29, 'sequential', 2026, { digits: 4 });
    expect(backSeqPadded.ok).toBe(false);
    if (!backSeqPadded.ok) expect(backSeqPadded.message).toContain('0029');

    const huge = validateSeriesInput('99999999999999999999', 1, 'sequential', 2026);
    expect(huge).toEqual({ ok: false, message: 'Fakturanummeret er for høyt.' });

    const zeros = validateSeriesInput('000', 1, 'sequential', 2026);
    expect(zeros).toEqual({ ok: false, message: 'Oppgi et heltall på minst 1.' });
  });
});

describe('invoice prefix normalization, validation, and preview', () => {
  it('formats yearly and sequential previews with optional prefixes', () => {
    expect(
      formatInvoicePreview('year_sequence', 1, 2026, { digits: 4, separator: '-', prefix: 'inv-' }),
    ).toBe('INV-2026-0001');
    expect(formatInvoicePreview('sequential', 1001, 2026, { digits: 1, prefix: 'FAK-' })).toBe(
      'FAK-1001',
    );
    expect(normalizeDocumentPrefix('  b2b- ')).toBe('B2B-');
  });

  it('validates allowed alphanumeric prefixes and refuses invalid or TEST- prefixes', () => {
    expect(validateSeriesPrefix('')).toEqual({ ok: true, value: '' });
    expect(validateSeriesPrefix('inv-')).toEqual({ ok: true, value: 'INV-' });
    expect(validateSeriesPrefix('B2B2-')).toEqual({ ok: true, value: 'B2B2-' });
    expect(validateSeriesPrefix('FAK')).toEqual({ ok: true, value: 'FAK' });
    expect(validateSeriesPrefix('123-').ok).toBe(false);
    expect(validateSeriesPrefix('TOOLONGPREFIX-').ok).toBe(false);
    expect(validateSeriesPrefix('TEST-').ok).toBe(false);
    expect(validateSeriesPrefix('test').ok).toBe(false);
  });

  it('localizes prefix and series validation messages when English is active', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    const badPrefix = validateSeriesPrefix('123-');
    expect(badPrefix.ok).toBe(false);
    if (!badPrefix.ok) expect(badPrefix.message).toContain('Prefix must be 1 to 8');

    const reserved = validateSeriesPrefix('TEST-');
    expect(reserved.ok).toBe(false);
    if (!reserved.ok) expect(reserved.message).toContain('reserved for test companies');

    const back = validateSeriesInput('2', 5, 'year_sequence', 2026);
    expect(back.ok).toBe(false);
    if (!back.ok) expect(back.message).toContain('cannot move backwards');
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

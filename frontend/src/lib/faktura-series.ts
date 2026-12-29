/**
 * Pure helpers for invoice number series configuration (yearly reset and sequential).
 *
 * Kept free of DOM and network calls so formatting, digit padding, separator
 * choices, bounds selection, and § 5-1-3 client validation are directly
 * unit-tested under Vitest.
 */

import type { InvoiceNumberFormat, InvoiceNumberSeries, InvoiceYearSeparator } from './api';
import { t } from './i18n';

const MAX_SERIES_NUMBER = 999_999_999;
const DOCUMENT_PREFIX_RE = /^[A-Z][A-Z0-9]{0,7}-?$/;

export const YEAR_DIGIT_OPTIONS = [2, 3, 4, 5, 6] as const;
export const SEQUENTIAL_DIGIT_OPTIONS = [1, 2, 3, 4, 5, 6] as const;

export interface SeriesFormatOptions {
  digits?: number;
  separator?: InvoiceYearSeparator;
  prefix?: string;
}

/** Trim and uppercase an optional invoice prefix for display/preview. */
export function normalizeDocumentPrefix(raw: string | undefined | null): string {
  return (raw ?? '').trim().toUpperCase();
}

/** Validate an optional alphanumeric invoice prefix matching backend `normalize_document_prefix`. */
export function validateSeriesPrefix(
  raw: string,
): { ok: true; value: string } | { ok: false; message: string } {
  const cleaned = normalizeDocumentPrefix(raw);
  if (cleaned === '') return { ok: true, value: '' };
  if (!DOCUMENT_PREFIX_RE.test(cleaned)) {
    return {
      ok: false,
      message: t(
        'Prefiks må bestå av 1 til 8 bokstaver eller tall (A–Z, 0–9), starte med en bokstav, og kan valgfritt avsluttes med bindestrek (f.eks. «INV-» eller «FAK-»).',
        'Prefix must be 1 to 8 letters or digits (A–Z, 0–9), start with a letter, and may optionally end with a hyphen (e.g. "INV-" or "FAK-").',
      ),
    };
  }
  if (cleaned === 'TEST' || cleaned === 'TEST-') {
    return {
      ok: false,
      message: t(
        'Prefikset «TEST-» er reservert for testregnskap.',
        'The "TEST-" prefix is reserved for test companies.',
      ),
    };
  }
  return { ok: true, value: cleaned };
}

export interface ModeSeriesBounds {
  nextNumber: number;
  minimumNextNumber: number;
  highestIssued: number | null;
  digits: number;
  separator: InvoiceYearSeparator;
}

/** Clamp a digit-width setting to the valid range for ``format``. */
export function clampSeriesDigits(format: InvoiceNumberFormat, digits: number | undefined): number {
  const min = format === 'year_sequence' ? 2 : 1;
  const fallback = format === 'year_sequence' ? 4 : 1;
  if (digits === undefined || !Number.isInteger(digits)) return fallback;
  return Math.min(6, Math.max(min, digits));
}

/** Format a sequence integer as it will appear on an issued invoice or credit note. */
export function formatInvoicePreview(
  format: InvoiceNumberFormat,
  sequence: number,
  year: number,
  options: SeriesFormatOptions = {},
): string {
  const safe = Number.isInteger(sequence) && sequence >= 1 ? sequence : 1;
  const digits = clampSeriesDigits(format, options.digits);
  const prefix = normalizeDocumentPrefix(options.prefix);
  const core =
    format === 'year_sequence'
      ? `${year}${options.separator === '' ? '' : '-'}${String(safe).padStart(digits, '0')}`
      : digits > 1
        ? String(safe).padStart(digits, '0')
        : String(safe);
  return `${prefix}${core}`;
}

/** Extract the active counter, digit preferences, and § 5-1-3 floor for ``format``. */
export function modeBounds(
  series: InvoiceNumberSeries,
  format: InvoiceNumberFormat,
): ModeSeriesBounds {
  if (format === 'year_sequence') {
    return {
      nextNumber: series.year_next_number,
      minimumNextNumber: series.year_minimum_next_number,
      highestIssued: series.year_highest_issued,
      digits: clampSeriesDigits('year_sequence', series.year_digits),
      separator: series.year_separator === '' ? '' : '-',
    };
  }
  return {
    nextNumber: series.sequential_next_number,
    minimumNextNumber: series.sequential_minimum_next_number,
    highestIssued: series.sequential_highest_issued,
    digits: clampSeriesDigits('sequential', series.sequential_digits),
    separator: series.year_separator === '' ? '' : '-',
  };
}

/** Parse and validate a user-entered next sequence number against the § 5-1-3 floor. */
export function validateSeriesInput(
  raw: string,
  minimumNextNumber: number,
  format: InvoiceNumberFormat,
  year: number,
  options: SeriesFormatOptions = {},
): { ok: true; value: number } | { ok: false; message: string } {
  const trimmed = raw.trim();
  if (!trimmed || !/^\d+$/.test(trimmed)) {
    return { ok: false, message: t('Oppgi et heltall på minst 1.', 'Enter a whole number of at least 1.') };
  }
  if (/^0+$/.test(trimmed)) {
    return { ok: false, message: t('Oppgi et heltall på minst 1.', 'Enter a whole number of at least 1.') };
  }
  const value = Number(trimmed);
  if (!Number.isSafeInteger(value) || value > MAX_SERIES_NUMBER) {
    return { ok: false, message: t('Fakturanummeret er for høyt.', 'The invoice number is too high.') };
  }
  if (value < minimumNextNumber) {
    const formattedMin = formatInvoicePreview(format, minimumNextNumber, year, options);
    return {
      ok: false,
      message:
        format === 'year_sequence'
          ? t(
              `Fakturaserien for ${year} kan ikke gå bakover. Minste tillatte nummer er ${minimumNextNumber} (${formattedMin}).`,
              `The invoice series for ${year} cannot move backwards. The lowest allowed number is ${minimumNextNumber} (${formattedMin}).`,
            )
          : formattedMin === String(minimumNextNumber)
            ? t(
                `Fakturaserien kan ikke gå bakover. Minste tillatte nummer er ${minimumNextNumber}.`,
                `The invoice series cannot move backwards. The lowest allowed number is ${minimumNextNumber}.`,
              )
            : t(
                `Fakturaserien kan ikke gå bakover. Minste tillatte nummer er ${minimumNextNumber} (${formattedMin}).`,
                `The invoice series cannot move backwards. The lowest allowed number is ${minimumNextNumber} (${formattedMin}).`,
              ),
    };
  }
  return { ok: true, value };
}

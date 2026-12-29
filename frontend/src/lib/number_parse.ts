/**
 * Canonical Norwegian amount and decimal parser.
 *
 * Text in, canonical decimal string out; never routes monetary amounts through
 * IEEE-754 floats when building API payloads.
 *
 * Handles Norwegian thousands grouping with spaces, NBSP, or dots ("100.000",
 * "1.500", "1.250.000", "100.000,50", "100 000,50 kr", "NOK 1.500") alongside
 * standard decimal dots ("1.5", "1.50", "0.125", "10.5234") and English
 * spreadsheet figures ("1,234.56", "1,000,000").
 */

import { isEnglish, t } from './i18n';

const WHITESPACE_RE = /[\s\u00a0\u2009\u202f]+/g;
const LEADING_CURRENCY_RE = /^(?:nok|kr\.?)/i;
const TRAILING_CURRENCY_RE = /(?:nok|kr\.?)$/i;
const THOUSANDS_DOT_MULTI_RE = /^[1-9]\d{0,2}(\.\d{3}){2,}$/;
// Single-dot Norwegian thousands grouping is only unambiguous for round
// hundreds/thousands (e.g. "1.500", "25.000", "100.000"). Non-round values
// such as "2.375" or "1.234" stay decimals (accepted when decimals >= 3, or
// rejected as invalid when decimals <= 2 so they never silently multiply by 1000).
const THOUSANDS_DOT_SINGLE_RE = /^[1-9]\d{0,2}\.\d00$/;
const THOUSANDS_COMMA_MULTI_RE = /^[1-9]\d{0,2}(,\d{3}){2,}$/;
const THOUSANDS_COMMA_SINGLE_RE = /^[1-9]\d{0,2},\d{3}$/;
const MIXED_NB_INT_RE = /^[1-9]\d{0,2}(\.\d{3})+$/;
const MIXED_EN_INT_RE = /^[1-9]\d{0,2}(,\d{3})+$/;

export interface ParseNorwegianAmountOptions {
  /** Maximum decimal places allowed (default 2 for NOK money). */
  decimals?: number;
  /** Whether an empty/whitespace-only string returns `'0'` instead of `null` (default `false`). */
  emptyAsZero?: boolean;
  /**
   * Treat a single dot followed by exactly 3 digits and a non-zero 1–3 digit
   * integer prefix (e.g. `"100.000"`, `"1.500"`) as Norwegian thousands grouping
   * rather than 3 fractional decimals (default `true` in Norwegian mode).
   *
   * Ignored for single dots in English mode (`locale: 'en'`), where `.` is always
   * the decimal mark (e.g. `"2.375"` stays `"2.375"`). Set to `false` in both
   * languages for fields where 3-decimal values are common (exchange rates like
   * `11.452`, share par values like `2.375`).
   */
  allowThousandsDot?: boolean;
  /**
   * Strip optional leading/trailing currency tokens (`kr`, `kr.`, `NOK`).
   * Default `true`; set to `false` when callers want strict numeric-only input.
   */
  stripCurrency?: boolean;
  /**
   * Explicit UI locale override (`'nb'` or `'en'`). Defaults to the active UI
   * language (`isEnglish() ? 'en' : 'nb'`).
   */
  locale?: 'nb' | 'en';
}

/**
 * Parse a user-typed Norwegian or English numeric string into a canonical
 * backend decimal string (dot decimal, no thousands separators), or `null`
 * when the input is malformed or exceeds `decimals`.
 */
export function parseNorwegianAmount(
  raw: string | null | undefined,
  options: ParseNorwegianAmountOptions = {},
): string | null {
  const decimals = options.decimals ?? 2;
  const emptyAsZero = options.emptyAsZero ?? false;
  const allowThousandsDot = options.allowThousandsDot ?? true;
  const stripCurrency = options.stripCurrency ?? true;
  const effectiveLocale = options.locale ?? (isEnglish() ? 'en' : 'nb');

  if (raw === null || raw === undefined) return emptyAsZero ? '0' : null;

  let text = raw.replace(WHITESPACE_RE, '').replace(/\u2212/g, '-');
  if (text === '') return emptyAsZero ? '0' : null;

  let negative = false;
  let hasSign = false;
  if (text.startsWith('-')) {
    negative = true;
    hasSign = true;
    text = text.slice(1);
  } else if (text.startsWith('+')) {
    hasSign = true;
    text = text.slice(1);
  }

  // Strip optional leading or trailing NOK / kr / kr. currency tokens (including
  // pasted signed formats like "-NOK 1,234.50", "−kr 500", or "NOK -1.500").
  if (stripCurrency) {
    const hadLeadingCurrency = LEADING_CURRENCY_RE.test(text);
    text = text.replace(LEADING_CURRENCY_RE, '').replace(TRAILING_CURRENCY_RE, '');
    if (text === '') return null;
    if (hadLeadingCurrency && !hasSign) {
      if (text.startsWith('-')) {
        negative = true;
        hasSign = true;
        text = text.slice(1);
      } else if (text.startsWith('+')) {
        hasSign = true;
        text = text.slice(1);
      }
    }
  }
  if (text === '') return null;

  const hasDot = text.includes('.');
  const hasComma = text.includes(',');

  if (hasDot && hasComma) {
    const lastComma = text.lastIndexOf(',');
    const lastDot = text.lastIndexOf('.');
    if (lastComma > lastDot) {
      // Norwegian / European format: "100.000,50" or "1.250.000,50"
      if (text.indexOf(',') !== lastComma) return null;
      const [intPart = '', fracPart = ''] = text.split(',');
      if (!MIXED_NB_INT_RE.test(intPart)) return null;
      text = `${intPart.replaceAll('.', '')}.${fracPart}`;
    } else {
      // English format: "100,000.50" or "1,250,000.50"
      if (text.indexOf('.') !== lastDot) return null;
      const [intPart = '', fracPart = ''] = text.split('.');
      if (!MIXED_EN_INT_RE.test(intPart)) return null;
      text = `${intPart.replaceAll(',', '')}.${fracPart}`;
    }
  } else if (hasComma) {
    const firstComma = text.indexOf(',');
    const lastComma = text.lastIndexOf(',');
    if (firstComma !== lastComma) {
      // Multiple commas: accept English thousands grouping like "1,000,000", reject "1,2,3".
      if (!THOUSANDS_COMMA_MULTI_RE.test(text)) return null;
      text = text.replaceAll(',', '');
    } else if (
      allowThousandsDot &&
      effectiveLocale === 'en' &&
      THOUSANDS_COMMA_SINGLE_RE.test(text)
    ) {
      // In English mode, a single comma with 3 trailing digits ("1,500", "45,000")
      // is English thousands grouping.
      text = text.replace(',', '');
    } else {
      text = text.replace(',', '.');
    }
  } else if (hasDot) {
    const firstDot = text.indexOf('.');
    const lastDot = text.lastIndexOf('.');
    if (firstDot !== lastDot) {
      // Multiple dots: accept Norwegian thousands grouping like "1.250.000", reject "1.2.3".
      if (!THOUSANDS_DOT_MULTI_RE.test(text)) return null;
      text = text.replaceAll('.', '');
    } else if (
      allowThousandsDot &&
      effectiveLocale !== 'en' &&
      THOUSANDS_DOT_SINGLE_RE.test(text)
    ) {
      // In Norwegian mode, treat a single dot with round 3-digit grouping and a
      // non-zero leading group ("100.000", "45.000", "1.500") as thousands grouping.
      // Non-round values like "2.375" keep their decimal dot (never silently turned
      // into 2375). In English mode (or when allowThousandsDot is false, e.g. FX
      // rates and share par values), every single dot stays a decimal mark.
      text = text.replace('.', '');
    }
  }

  const validPattern =
    decimals <= 0 ? /^\d+$/ : new RegExp(`^\\d+(?:\\.\\d{1,${decimals}})?$`);
  if (!validPattern.test(text)) return null;

  return negative ? `-${text}` : text;
}

/**
 * Normalise a user-typed numeric input for API payloads where empty strings
 * remain empty and malformed non-numeric text (e.g. "abc") passes through
 * unchanged so server-side validation returns its standard field error.
 */
export function normalizeNorwegianDecimal(
  raw: string | null | undefined,
  options: Omit<ParseNorwegianAmountOptions, 'emptyAsZero'> = {},
): string {
  const trimmed = (raw ?? '').trim();
  if (trimmed === '') return '';
  const parsed = parseNorwegianAmount(trimmed, {
    decimals: options.decimals ?? 6,
    allowThousandsDot: options.allowThousandsDot ?? true,
    stripCurrency: options.stripCurrency ?? true,
    ...(options.locale !== undefined ? { locale: options.locale } : {}),
    emptyAsZero: false,
  });
  if (parsed !== null) return parsed;
  return trimmed.replace(WHITESPACE_RE, '').replace(',', '.');
}

/**
 * Parse a user-typed numeric input into a finite JS number for local UI
 * previews and calculations (never use floats as authoritative API money values).
 */
export function parseNorwegianNumber(
  raw: string | null | undefined,
  options: Omit<ParseNorwegianAmountOptions, 'emptyAsZero'> = {},
): number | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: options.decimals ?? 8,
    allowThousandsDot: options.allowThousandsDot ?? true,
    stripCurrency: options.stripCurrency ?? true,
    ...(options.locale !== undefined ? { locale: options.locale } : {}),
    emptyAsZero: false,
  });
  if (parsed === null) return null;
  const num = Number(parsed);
  return Number.isFinite(num) ? num : null;
}

export type FormDecimalResult =
  | { ok: true; value: string }
  | { ok: false; error: string };

export type OptionalFormDecimalResult =
  | { ok: true; value: string | null }
  | { ok: false; error: string };

export interface FormDecimalOptions extends Omit<ParseNorwegianAmountOptions, 'emptyAsZero'> {
  /** When true, an empty input resolves to `zeroValue` (default `'0.00'`). */
  emptyAsZero?: boolean;
  /** Canonical string returned for blank inputs when `emptyAsZero` is true. */
  zeroValue?: string;
}

/**
 * Parse a numeric form field using `parseNorwegianAmount` without ever silently
 * turning unreadable input (such as "abc" or "12 500 eur") into `'0.00'`.
 */
export function parseFormDecimalField(
  raw: string | null | undefined,
  fieldLabelNb: string,
  fieldLabelEn: string,
  options: FormDecimalOptions = {},
): FormDecimalResult {
  const trimmed = (raw ?? '').trim();
  if (trimmed === '') {
    if (options.emptyAsZero) {
      return { ok: true, value: options.zeroValue ?? '0.00' };
    }
    return {
      ok: false,
      error: t(
        `Oppgi et gyldig tall for ${fieldLabelNb}.`,
        `Enter a valid number for ${fieldLabelEn}.`,
      ),
    };
  }
  const parsed = parseNorwegianAmount(trimmed, {
    decimals: options.decimals ?? 2,
    allowThousandsDot: options.allowThousandsDot ?? true,
    stripCurrency: options.stripCurrency ?? true,
    ...(options.locale !== undefined ? { locale: options.locale } : {}),
    emptyAsZero: false,
  });
  if (parsed === null) {
    return {
      ok: false,
      error: t(
        `Ugyldig tall i «${fieldLabelNb}». Skriv inn et tall, for eksempel 12 500 eller 12 500,50.`,
        `Invalid number in "${fieldLabelEn}". Enter a number, for example 12,500 or 12,500.50.`,
      ),
    };
  }
  return { ok: true, value: parsed };
}

/**
 * Parse an optional numeric form field: blank -> `null`, valid number -> canonical
 * decimal string, unreadable non-empty text -> validation error.
 */
export function parseOptionalFormDecimalField(
  raw: string | null | undefined,
  fieldLabelNb: string,
  fieldLabelEn: string,
  options: Omit<FormDecimalOptions, 'emptyAsZero' | 'zeroValue'> = {},
): OptionalFormDecimalResult {
  const trimmed = (raw ?? '').trim();
  if (trimmed === '') return { ok: true, value: null };
  return parseFormDecimalField(trimmed, fieldLabelNb, fieldLabelEn, {
    ...options,
    emptyAsZero: false,
  });
}

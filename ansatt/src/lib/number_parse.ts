/**
 * Canonical Norwegian and English decimal parser for employee portal inputs.
 *
 * Mirrors `frontend/src/lib/number_parse.ts` so typing Norwegian thousands
 * separators such as `"1.200"` or `"1 200,5"` into expense amounts or mileage
 * fields parses as `1200` / `1200.5` instead of silently turning `"1.200"` km
 * into `1.2` km.
 */

import { isEnglish } from './i18n';

const WHITESPACE_RE = /[\s\u00a0\u2009\u202f]+/g;
const LEADING_CURRENCY_RE = /^(?:nok|kr\.?)/i;
const TRAILING_CURRENCY_RE = /(?:nok|kr\.?)$/i;
const TRAILING_KM_RE = /km\.?$/i;
const THOUSANDS_DOT_MULTI_RE = /^[1-9]\d{0,2}(\.\d{3}){2,}$/;
// Single-dot Norwegian thousands grouping is only unambiguous for round
// hundreds/thousands (e.g. "1.200", "1.500", "25.000", "100.000"). Non-round
// 3-decimal figures such as "2.375" stay decimals (rejected when decimals <= 2
// so they never silently multiply or divide by 1000).
const THOUSANDS_DOT_SINGLE_RE = /^[1-9]\d{0,2}\.\d00$/;
const THOUSANDS_COMMA_MULTI_RE = /^[1-9]\d{0,2}(,\d{3}){2,}$/;
const THOUSANDS_COMMA_SINGLE_RE = /^[1-9]\d{0,2},\d{3}$/;

export interface ParseDecimalOptions {
  /** Maximum decimal places allowed (default 2). */
  decimals?: number;
  /** Strip optional leading/trailing `kr`, `kr.`, `NOK` currency tokens (default `true`). */
  stripCurrency?: boolean;
  /** Strip optional trailing `km` unit token (default `false`). */
  stripKm?: boolean;
  /** Explicit locale override (`'nb'` or `'en'`). Defaults to the active UI language. */
  locale?: 'nb' | 'en';
}

/**
 * Parse a user-typed Norwegian or English numeric string into a canonical
 * backend decimal string (dot decimal, no thousands separators), or `null`
 * when malformed or exceeding `decimals`.
 */
export function parseNorwegianDecimal(
  raw: string | null | undefined,
  options: ParseDecimalOptions = {},
): string | null {
  const decimals = options.decimals ?? 2;
  const stripCurrency = options.stripCurrency ?? true;
  const stripKm = options.stripKm ?? false;
  const effectiveLocale = options.locale ?? (isEnglish() ? 'en' : 'nb');

  if (raw === null || raw === undefined) return null;

  let text = raw.replace(WHITESPACE_RE, '').replace(/\u2212/g, '-');
  if (text === '') return null;

  if (stripCurrency) {
    text = text.replace(LEADING_CURRENCY_RE, '').replace(TRAILING_CURRENCY_RE, '');
    if (text === '') return null;
  }
  if (stripKm) {
    text = text.replace(TRAILING_KM_RE, '');
    if (text === '') return null;
  }

  let negative = false;
  if (text.startsWith('-')) {
    negative = true;
    text = text.slice(1);
  } else if (text.startsWith('+')) {
    text = text.slice(1);
  }
  if (text === '') return null;

  const hasDot = text.includes('.');
  const hasComma = text.includes(',');

  if (hasDot && hasComma) {
    const lastComma = text.lastIndexOf(',');
    const lastDot = text.lastIndexOf('.');
    if (lastComma > lastDot) {
      if (text.indexOf(',') !== lastComma) return null;
      const [intPart = '', fracPart = ''] = text.split(',');
      if (intPart === '' || intPart.startsWith('.') || intPart.endsWith('.') || intPart.includes('..')) {
        return null;
      }
      text = `${intPart.replaceAll('.', '')}.${fracPart}`;
    } else {
      if (text.indexOf('.') !== lastDot) return null;
      const [intPart = '', fracPart = ''] = text.split('.');
      if (intPart === '' || intPart.startsWith(',') || intPart.endsWith(',') || intPart.includes(',,')) {
        return null;
      }
      text = `${intPart.replaceAll(',', '')}.${fracPart}`;
    }
  } else if (hasComma) {
    const firstComma = text.indexOf(',');
    const lastComma = text.lastIndexOf(',');
    if (firstComma !== lastComma) {
      if (!THOUSANDS_COMMA_MULTI_RE.test(text)) return null;
      text = text.replaceAll(',', '');
    } else if (effectiveLocale === 'en' && THOUSANDS_COMMA_SINGLE_RE.test(text)) {
      text = text.replace(',', '');
    } else {
      text = text.replace(',', '.');
    }
  } else if (hasDot) {
    const firstDot = text.indexOf('.');
    const lastDot = text.lastIndexOf('.');
    if (firstDot !== lastDot) {
      if (!THOUSANDS_DOT_MULTI_RE.test(text)) return null;
      text = text.replaceAll('.', '');
    } else if (effectiveLocale !== 'en' && THOUSANDS_DOT_SINGLE_RE.test(text)) {
      text = text.replace('.', '');
    }
  }

  const validPattern =
    decimals <= 0 ? /^\d+$/ : new RegExp(`^\\d+(?:\\.\\d{1,${decimals}})?$`);
  if (!validPattern.test(text)) return null;

  return negative ? `-${text}` : text;
}

function isStrictlyPositiveDecimal(canonical: string): boolean {
  if (canonical.startsWith('-')) return false;
  return /[1-9]/.test(canonical);
}

/** Parse a strictly positive NOK expense amount (up to 2 decimals) or return `null`. */
export function parsePositiveAmount(
  raw: string | null | undefined,
  locale?: 'nb' | 'en',
): string | null {
  const parsed = parseNorwegianDecimal(raw, {
    decimals: 2,
    stripCurrency: true,
    ...(locale !== undefined ? { locale } : {}),
  });
  if (parsed === null || !isStrictlyPositiveDecimal(parsed)) return null;
  return parsed;
}

/** Parse a strictly positive mileage distance in km (up to 2 decimals) or return `null`. */
export function parsePositiveKm(
  raw: string | null | undefined,
  locale?: 'nb' | 'en',
): string | null {
  const parsed = parseNorwegianDecimal(raw, {
    decimals: 2,
    stripCurrency: false,
    stripKm: true,
    ...(locale !== undefined ? { locale } : {}),
  });
  if (parsed === null || !isStrictlyPositiveDecimal(parsed)) return null;
  return parsed;
}

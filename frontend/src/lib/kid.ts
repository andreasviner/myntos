/**
 * Client-side preview and bank-agreement guidance for Norwegian OCR/KID settings.
 *
 * Mirrors `backend/src/myntos/domain/faktura/kid.py` so the KID settings modal
 * (`/faktura/`, `/betalinger/`), the live OCR setup card (`/kid-og-ocr/`), and
 * the bank account editor (`/organisasjon/#selskap`) share one source of truth
 * for live KID examples and bank OCR order-form instructions (DNB, SpareBank 1,
 * Nordea, Nets / Mastercard Payment Services).
 */

import type { OcrKidFormat, OcrKidModulus } from './api';
import { osloToday } from './format';
import { t } from './i18n';

export const KID_DATE_LENGTH = 8;
export const KID_YEAR_LENGTH = 4;
export const KID_MIN_FIXED_LENGTH = 4;
export const KID_MIN_YEAR_LENGTH = KID_YEAR_LENGTH + 2;
export const KID_MIN_OPAQUE_LENGTH = 8;
export const KID_DEFAULT_OPAQUE_LENGTH = 10;
export const KID_MIN_DATE_LENGTH = KID_DATE_LENGTH + 2;
export const KID_MAX_LENGTH = 25;

export interface KidPreviewOptions {
  issueDate?: string;
  format?: OcrKidFormat;
  length?: number | null;
  modulus?: OcrKidModulus;
  prefix?: string;
}

export interface OcrBankFormSpec {
  modulusLabel: string;
  kidLengthsLabel: string;
  requireKidLabel: string;
  hint: string;
  warning: string | null;
}

export interface ExistingKidAnalysis {
  samples: string[];
  invalidTokens: string[];
  lengths: number[];
  mod10MatchesAll: boolean;
  mod11MatchesAll: boolean;
  detectedModulus: OcrKidModulus | null;
  suggested: {
    format: OcrKidFormat;
    length: number | null;
    modulus: OcrKidModulus;
  } | null;
  status: 'empty' | 'invalid' | 'ambiguous' | 'matched';
  summary: string;
}

export function normalizeKidFormat(raw?: string | null): OcrKidFormat {
  if (raw === 'dato_faktura') return 'dato_faktura';
  if (raw === 'faktura') return 'faktura';
  if (raw === 'aar_faktura') return 'aar_faktura';
  return 'unik';
}

export function normalizeKidModulus(raw?: string | null): OcrKidModulus {
  return raw === 'mod11' ? 'mod11' : 'mod10';
}

export function minKidLengthForFormat(format: OcrKidFormat): number {
  if (format === 'dato_faktura') return KID_MIN_DATE_LENGTH;
  if (format === 'aar_faktura') return KID_MIN_YEAR_LENGTH;
  if (format === 'unik') return KID_MIN_OPAQUE_LENGTH;
  return KID_MIN_FIXED_LENGTH;
}

export function effectiveKidLength(format: OcrKidFormat, length?: number | null): number | null {
  if (format === 'unik') {
    const minLen = KID_MIN_OPAQUE_LENGTH;
    if (length !== null && length !== undefined && Number.isInteger(length)) {
      return Math.min(KID_MAX_LENGTH, Math.max(minLen, length));
    }
    return KID_DEFAULT_OPAQUE_LENGTH;
  }
  if (length !== null && length !== undefined && Number.isInteger(length)) {
    return Math.min(KID_MAX_LENGTH, Math.max(minKidLengthForFormat(format), length));
  }
  return null;
}

export function hasCustomKidSettings(konto: {
  ocr_kid_format?: OcrKidFormat | null;
  ocr_kid_length?: number | null;
  ocr_kid_modulus?: OcrKidModulus | null;
}): boolean {
  const format = normalizeKidFormat(konto.ocr_kid_format);
  const modulus = normalizeKidModulus(konto.ocr_kid_modulus);
  const isDefaultUnikLength =
    konto.ocr_kid_length == null || konto.ocr_kid_length === KID_DEFAULT_OPAQUE_LENGTH;
  return format !== 'unik' || !isDefaultUnikLength || modulus !== 'mod10';
}

export function mod10CheckDigit(base: string): string {
  if (!/^\d*$/.test(base)) {
    throw new RangeError('KID base must contain ASCII digits only');
  }
  let total = 0;
  for (let pos = 0; pos < base.length; pos += 1) {
    const digit = Number(base[base.length - 1 - pos]);
    const prod = digit * (pos % 2 === 0 ? 2 : 1);
    total += prod > 9 ? prod - 9 : prod;
  }
  return String((10 - (total % 10)) % 10);
}

export function mod11CheckDigit(base: string): string | null {
  if (base === '' || !/^\d+$/.test(base)) return null;
  let total = 0;
  for (let pos = 0; pos < base.length; pos += 1) {
    const digit = Number(base[base.length - 1 - pos]);
    total += digit * ((pos % 6) + 2);
  }
  const rem = total % 11;
  if (rem === 0) return '0';
  if (rem === 1) return null;
  return String(11 - rem);
}

function completeMod11(base: string, fixedLength: number | null, prefixLen: number): string {
  const initial = mod11CheckDigit(base);
  if (initial !== null) return base + initial;

  if (fixedLength !== null) {
    const tail = base.slice(prefixLen);
    if (tail.startsWith('0')) {
      const cand = `${base.slice(0, prefixLen)}9${tail.slice(1)}`;
      const check = mod11CheckDigit(cand);
      if (check !== null) return cand + check;
    }
    for (let pos = prefixLen; pos < base.length; pos += 1) {
      for (const rep of '9876543210') {
        if (rep === base[pos]) continue;
        const cand = `${base.slice(0, pos)}${rep}${base.slice(pos + 1)}`;
        const check = mod11CheckDigit(cand);
        if (check !== null) return cand + check;
      }
    }
    for (const rep of '9876543210') {
      if (rep === base[0]) continue;
      const cand = `${rep}${base.slice(1)}`;
      const check = mod11CheckDigit(cand);
      if (check !== null) return cand + check;
    }
  } else if (prefixLen > 0) {
    const prefix = base.slice(0, prefixLen);
    const tail = base.slice(prefixLen);
    for (let sepLen = 1; sepLen < Math.max(2, KID_MAX_LENGTH - base.length); sepLen += 1) {
      const cand = `${prefix}${'0'.repeat(sepLen)}${tail}`;
      if (cand.length >= KID_MAX_LENGTH) break;
      const check = mod11CheckDigit(cand);
      if (check !== null) return cand + check;
    }
    for (const marker of '123456789') {
      const cand = `${prefix}0${marker}${tail}`;
      if (cand.length < KID_MAX_LENGTH) {
        const check = mod11CheckDigit(cand);
        if (check !== null) return cand + check;
      }
    }
    // At KID_MAX_LENGTH - 2..KID_MAX_LENGTH - 1 where separator digits do not
    // fit, adjust a digit in tail (then prefix) matching backend `_complete_mod11`.
    for (let pos = prefixLen; pos < base.length; pos += 1) {
      for (const rep of '9876543210') {
        if (rep === base[pos]) continue;
        const cand = `${base.slice(0, pos)}${rep}${base.slice(pos + 1)}`;
        const check = mod11CheckDigit(cand);
        if (check !== null) return cand + check;
      }
    }
    for (const rep of '9876543210') {
      if (rep === base[0]) continue;
      const cand = `${rep}${base.slice(1)}`;
      const check = mod11CheckDigit(cand);
      if (check !== null) return cand + check;
    }
  } else {
    for (const marker of '123456789') {
      const cand = `0${marker}${base}`;
      if (cand.length < KID_MAX_LENGTH) {
        const check = mod11CheckDigit(cand);
        if (check !== null) return cand + check;
      }
    }
    for (const rep of '1234567890') {
      if (rep === base[0]) continue;
      const cand = `${rep}${base.slice(1)}`;
      const check = mod11CheckDigit(cand);
      if (check !== null) return cand + check;
    }
  }

  return base + mod10CheckDigit(base);
}

function fnv1a32(text: string): number {
  const bytes = new TextEncoder().encode(text);
  let h = 0x811c9dc5;
  for (const byte of bytes) {
    h ^= byte;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h;
}

/**
 * Deterministic non-pattern preview sample matching backend `_preview_opaque_kid`.
 * Issued invoices always generate fresh CSPRNG values on the server via `secrets`.
 */
function buildOpaqueKidPreview(
  documentNumber: string,
  datePrefix: string,
  length: number,
  modulus: OcrKidModulus,
): string {
  const payloadLen = length - 1;
  const seedPrefix = `${documentNumber}|${datePrefix}|${length}|${modulus}`;
  let base = `1${'0'.repeat(payloadLen - 1)}`;
  for (let attempt = 0; attempt < 64; attempt += 1) {
    let state = fnv1a32(`${seedPrefix}|${attempt}`);
    let digits = '';
    for (let idx = 0; idx < payloadLen; idx += 1) {
      state = (state + 0x6d2b79f5) >>> 0;
      let m = state;
      m = Math.imul(m ^ (m >>> 15), m | 1) >>> 0;
      m = (m ^ ((m + (Math.imul(m ^ (m >>> 7), m | 61) >>> 0)) >>> 0)) >>> 0;
      const val = (m ^ (m >>> 14)) >>> 0;
      digits += idx === 0 ? String(1 + (val % 9)) : String(val % 10);
    }
    base = digits;
    if (modulus === 'mod11') {
      const check = mod11CheckDigit(base);
      if (check !== null) return base + check;
    } else {
      return base + mod10CheckDigit(base);
    }
  }
  return base + mod10CheckDigit(base);
}

const TEST_PREFIX_RE = /^\s*TEST-/;
const PREFIX_BEFORE_YEAR = /^[A-Za-z][A-Za-z0-9]{0,7}?(?=(?:19|20)\d{2}-\d+$)/;
const PREFIX_WITH_HYPHEN = /^[A-Za-z][A-Za-z0-9]{0,7}-/;
const PREFIX_ALPHA = /^[A-Za-z]{1,8}(?=\d)/;

/**
 * Strip an optional leading `TEST-` and/or custom prefix like `INV-`, `INV`, or
 * `B2B1` so digits inside an alphanumeric prefix never leak into numeric KID
 * bases, while preserving 4-digit years in non-hyphen yearly numbers such as
 * `INV2026-0001`. Mirrors backend `myntos.domain.faktura.kid._strip_alphanumeric_prefix`.
 */
export function stripAlphanumericPrefix(documentNumber: string, prefix = ''): string {
  const core = documentNumber.replace(TEST_PREFIX_RE, '').trim();
  const cleanPrefix = prefix.trim();
  if (cleanPrefix && core.toUpperCase().startsWith(cleanPrefix.toUpperCase())) {
    const candidate = core.slice(cleanPrefix.length);
    if (/\d/.test(candidate)) return candidate;
  }
  if (core && !/^\d/.test(core)) {
    for (const pattern of [PREFIX_BEFORE_YEAR, PREFIX_WITH_HYPHEN, PREFIX_ALPHA]) {
      const match = pattern.exec(core);
      if (match !== null) {
        const candidate = core.slice(match[0].length);
        if (/\d/.test(candidate)) return candidate;
      }
    }
  }
  return core || documentNumber;
}

/** Build a live preview KID matching backend `myntos.domain.faktura.kid.build()`. */
export function buildKidPreview(documentNumber: string, opts: KidPreviewOptions = {}): string {
  const format = normalizeKidFormat(opts.format);
  const modulus = normalizeKidModulus(opts.modulus);
  const minLen = minKidLengthForFormat(format);
  const length =
    opts.length !== null && opts.length !== undefined && Number.isInteger(opts.length)
      ? Math.min(KID_MAX_LENGTH, Math.max(minLen, opts.length))
      : null;

  const todayIso = osloToday();
  const cleanDate = (opts.issueDate || todayIso).replace(/\D+/g, '');
  const fallbackDate = todayIso.replace(/-/g, '');
  const datePrefix = cleanDate.length >= KID_DATE_LENGTH ? cleanDate.slice(0, KID_DATE_LENGTH) : fallbackDate;

  if (format === 'unik') {
    const targetLen = effectiveKidLength('unik', length) ?? KID_DEFAULT_OPAQUE_LENGTH;
    return buildOpaqueKidPreview(documentNumber, datePrefix, targetLen, modulus);
  }

  const coreNumber = stripAlphanumericPrefix(documentNumber, opts.prefix ?? '');
  const digitsOnly = coreNumber.replace(/\D+/g, '').replace(/^0+/, '') || '0';

  let base: string;
  let prefixLen = 0;

  if (format === 'dato_faktura') {
    prefixLen = KID_DATE_LENGTH;
    if (length === null) {
      const maxNumDigits = KID_MAX_LENGTH - 1 - KID_DATE_LENGTH;
      base = `${datePrefix}${digitsOnly.slice(-maxNumDigits)}`;
    } else {
      const numWidth = length - 1 - KID_DATE_LENGTH;
      base = `${datePrefix}${digitsOnly.slice(-numWidth).padStart(numWidth, '0')}`;
    }
  } else if (format === 'aar_faktura') {
    const yearPrefix = datePrefix.slice(0, KID_YEAR_LENGTH);
    const yearSepMatch = new RegExp(
      `^\\s*(?:[A-Za-z][A-Za-z0-9]{0,7})?${yearPrefix}\\D+(\\d+)\\s*$`,
    ).exec(coreNumber);
    let yearNumber: string;
    const trimmedCore = coreNumber.trim();
    if (yearSepMatch !== null) {
      yearNumber = yearSepMatch[1]!.replace(/^0+/, '') || '0';
    } else if (
      /^\d+$/.test(trimmedCore) &&
      trimmedCore.length >= 6 &&
      trimmedCore.startsWith(yearPrefix)
    ) {
      yearNumber = trimmedCore.slice(yearPrefix.length).replace(/^0+/, '') || '0';
    } else {
      yearNumber = digitsOnly;
    }
    prefixLen = KID_YEAR_LENGTH;
    if (length === null) {
      const maxNumDigits = KID_MAX_LENGTH - 1 - KID_YEAR_LENGTH;
      base = `${yearPrefix}${yearNumber.slice(-maxNumDigits)}`;
    } else {
      const numWidth = length - 1 - KID_YEAR_LENGTH;
      base = `${yearPrefix}${yearNumber.slice(-numWidth).padStart(numWidth, '0')}`;
    }
  } else if (length === null) {
    const maxNumDigits = KID_MAX_LENGTH - 1;
    base = digitsOnly.slice(-maxNumDigits).padStart(KID_MIN_FIXED_LENGTH - 1, '0');
  } else {
    const numWidth = length - 1;
    base = digitsOnly.slice(-numWidth).padStart(numWidth, '0');
  }

  return modulus === 'mod11'
    ? completeMod11(base, length, prefixLen)
    : `${base}${mod10CheckDigit(base)}`;
}

/** Compact badge shown on bank account rows under `/organisasjon/#selskap`. */
export function formatOcrSummaryBadge(konto: {
  ocr_kid_format?: OcrKidFormat;
  ocr_kid_length?: number | null;
  ocr_kid_modulus?: OcrKidModulus;
}): string {
  const format = normalizeKidFormat(konto.ocr_kid_format);
  const modLabel = normalizeKidModulus(konto.ocr_kid_modulus) === 'mod11' ? 'MOD11' : 'MOD10';
  const len = effectiveKidLength(format, konto.ocr_kid_length);
  if (typeof len === 'number' && len >= KID_MIN_FIXED_LENGTH) {
    return t(
      `OCR-avtale (KID · ${len} siffer · ${modLabel})`,
      `OCR agreement (KID · ${len} digits · ${modLabel})`,
    );
  }
  return t(`OCR-avtale (KID · ${modLabel})`, `OCR agreement (KID · ${modLabel})`);
}

/** Short phrase describing how automatic KIDs are composed on `/faktura/`. */
export function describeKidRule(opts: {
  format?: OcrKidFormat;
  length?: number | null;
  modulus?: OcrKidModulus;
}): string {
  const format = normalizeKidFormat(opts.format);
  const modLabel = normalizeKidModulus(opts.modulus) === 'mod11' ? 'MOD11' : 'MOD10';
  const len = effectiveKidLength(format, opts.length);
  const hasLen = typeof len === 'number' && len >= KID_MIN_FIXED_LENGTH;

  if (format === 'unik') {
    const eff = len ?? KID_DEFAULT_OPAQUE_LENGTH;
    return t(
      `unikt referansenummer uten mønster og kontrollsiffer (${eff} siffer, ${modLabel})`,
      `unique non-pattern reference and check digit (${eff} digits, ${modLabel})`,
    );
  }

  if (format === 'faktura') {
    if (hasLen) {
      return t(
        `fakturanummer og kontrollsiffer (${len} siffer, ${modLabel})`,
        `invoice number and check digit (${len} digits, ${modLabel})`,
      );
    }
    return t(
      `fakturanummer og kontrollsiffer (${modLabel})`,
      `invoice number and check digit (${modLabel})`,
    );
  }

  if (format === 'aar_faktura') {
    if (hasLen) {
      return t(
        `år, fakturanummer og kontrollsiffer (${len} siffer, ${modLabel})`,
        `year, invoice number, and check digit (${len} digits, ${modLabel})`,
      );
    }
    return t(
      `år, fakturanummer og kontrollsiffer (${modLabel})`,
      `year, invoice number, and check digit (${modLabel})`,
    );
  }

  if (hasLen) {
    return t(
      `dato, fakturanummer og kontrollsiffer (${len} siffer, ${modLabel})`,
      `date, invoice number, and check digit (${len} digits, ${modLabel})`,
    );
  }
  return t(
    `dato, fakturanummer og kontrollsiffer (${modLabel})`,
    `date, invoice number, and check digit (${modLabel})`,
  );
}

/** Structured bank-form setup values and cautions matching the chosen KID config. */
export function ocrBankFormSpec(opts: {
  format?: OcrKidFormat;
  length?: number | null;
  modulus?: OcrKidModulus;
}): OcrBankFormSpec {
  const format = normalizeKidFormat(opts.format);
  const modNum = normalizeKidModulus(opts.modulus) === 'mod11' ? '11' : '10';
  const len = effectiveKidLength(format, opts.length);

  let kidLengthsLabel: string;
  let hint: string;

  if (len !== null) {
    kidLengthsLabel = t(
      `KID 1 lengde = ${len} (la KID 2 og KID 3 stå tomme)`,
      `KID 1 length = ${len} (leave KID 2 and KID 3 blank)`,
    );
    hint = t(
      `I banken (f.eks. DNB): velg Modulus ${modNum} og KID 1 lengde = ${len}. Alle nye fakturaer får nøyaktig ${len} siffer. Sett «Må alle betalinger ha KID?» til Nei.`,
      `In your bank (e.g. DNB): choose Modulus ${modNum} and KID 1 length = ${len}. Every new invoice will have exactly ${len} digits. Set "Require KID on all payments" to No.`,
    );
  } else if (format === 'dato_faktura') {
    kidLengthsLabel = t(
      'KID 1 = 10, KID 2 = 11, KID 3 = 12 (faktura 1–999)',
      'KID 1 = 10, KID 2 = 11, KID 3 = 12 (invoices 1–999)',
    );
    hint = t(
      `I banken (f.eks. DNB): velg Modulus ${modNum} og KID-lengde 10, 11 og 12 (dekker faktura 1–999), eller velg en fast lengde over (f.eks. 12 eller 15 siffer). Sett «Må alle betalinger ha KID?» til Nei.`,
      `In your bank (e.g. DNB): choose Modulus ${modNum} and KID lengths 10, 11, and 12 (covers invoices 1–999), or choose a fixed length above (e.g. 12 or 15 digits). Set "Require KID on all payments" to No.`,
    );
  } else if (format === 'aar_faktura') {
    kidLengthsLabel = t(
      'KID 1 = 6, KID 2 = 7, KID 3 = 8 (faktura 1–999)',
      'KID 1 = 6, KID 2 = 7, KID 3 = 8 (invoices 1–999)',
    );
    hint = t(
      `I banken (f.eks. DNB): velg Modulus ${modNum} og KID-lengde 6, 7 og 8 (dekker faktura 1–999), eller velg fast 10 siffer over (dekker opptil 99 999 fakturaer i året). Sett «Må alle betalinger ha KID?» til Nei.`,
      `In your bank (e.g. DNB): choose Modulus ${modNum} and KID lengths 6, 7, and 8 (covers invoices 1–999), or choose fixed 10 digits above (covers up to 99,999 invoices per year). Set "Require KID on all payments" to No.`,
    );
  } else {
    kidLengthsLabel = t(
      'Lengdene fakturanumrene dine bruker (minst 4 siffer)',
      'The lengths your invoice numbers use (at least 4 digits)',
    );
    hint = t(
      `I banken (f.eks. DNB): velg Modulus ${modNum} og KID-lengdene fakturanumrene dine bruker (minst 4 siffer), eller velg en fast lengde over (f.eks. 10 siffer). Sett «Må alle betalinger ha KID?» til Nei.`,
      `In your bank (e.g. DNB): choose Modulus ${modNum} and the KID lengths your invoice numbers use (at least 4 digits), or pick a fixed length above (e.g. 10 digits). Set "Require KID on all payments" to No.`,
    );
  }

  let warning: string | null = null;
  if (format === 'dato_faktura' && len === 10) {
    warning = t(
      'Fast lengde 10 med dato foran gir bare plass til ett fakturasiffer (1–9). Velg 12–15 siffer, «År + fakturanummer» (fast 10 siffer) eller «Kun fakturanummer» hvis du sender mer enn 9 fakturaer.',
      'Fixed length 10 with a full date prefix only fits one invoice digit (1–9). Pick 12–15 digits, "Year + invoice number" (fixed 10 digits), or "Invoice number only" if you issue more than 9 invoices.',
    );
  } else if (format === 'dato_faktura' && len === 11) {
    warning = t(
      'Fast lengde 11 med dato foran gir plass til to fakturasiffer (1–99). Velg 12–15 siffer, «År + fakturanummer» eller «Kun fakturanummer» hvis du planlegger mer enn 99 fakturaer.',
      'Fixed length 11 with a full date prefix fits two invoice digits (1–99). Pick 12–15 digits, "Year + invoice number", or "Invoice number only" if you plan to issue more than 99 invoices.',
    );
  } else if (format === 'aar_faktura' && len === 6) {
    warning = t(
      'Fast lengde 6 med årstall foran gir bare plass til ett fakturasiffer (1–9). Velg fast 10 siffer for opptil 99 999 fakturaer i året.',
      'Fixed length 6 with a year prefix only fits one invoice digit (1–9). Pick fixed 10 digits for up to 99,999 invoices per year.',
    );
  } else if (format === 'aar_faktura' && len === 7) {
    warning = t(
      'Fast lengde 7 med årstall foran gir plass til to fakturasiffer (1–99). Velg fast 10 siffer for opptil 99 999 fakturaer i året.',
      'Fixed length 7 with a year prefix fits two invoice digits (1–99). Pick fixed 10 digits for up to 99,999 invoices per year.',
    );
  }

  return {
    modulusLabel: t(`Modulus ${modNum}`, `Modulus ${modNum}`),
    kidLengthsLabel,
    requireKidLabel: t('Nei (tillat vanlige innbetalinger uten KID)', 'No (allow ordinary transfers without KID)'),
    hint,
    warning,
  };
}

/** Practical bank-form guidance shown inside the per-account OCR settings panel. */
export function ocrBankGuide(opts: {
  format?: OcrKidFormat;
  length?: number | null;
  modulus?: OcrKidModulus;
}): { hint: string; warning: string | null } {
  const spec = ocrBankFormSpec(opts);
  return { hint: spec.hint, warning: spec.warning };
}

/**
 * Inspect one or more existing KID numbers from a previous invoicing program
 * (e.g. Fiken, Tripletex, Conta, PowerOffice) to infer the bank OCR agreement's
 * digit length(s) and check-digit modulus (MOD10 vs MOD11).
 *
 * Never guesses between MOD10 and MOD11 when every supplied sample satisfies
 * both algorithms: instead asks for one additional old KID so the user does
 * not configure the wrong modulus against an active bank OCR contract.
 */
export function analyzeExistingKids(
  rawInput: string,
  currentFormat: OcrKidFormat = 'unik',
): ExistingKidAnalysis {
  const tokens = rawInput
    .split(/[\s,;]+/)
    .map((part) => part.replace(/^["'«»()[\]]+|["'«»()[\].,:]+$/g, '').trim())
    .filter((part) => part !== '');

  if (tokens.length === 0) {
    return {
      samples: [],
      invalidTokens: [],
      lengths: [],
      mod10MatchesAll: false,
      mod11MatchesAll: false,
      detectedModulus: null,
      suggested: null,
      status: 'empty',
      summary: '',
    };
  }

  const samples: string[] = [];
  const invalidTokens: string[] = [];
  for (const token of tokens) {
    if (/^\d+$/.test(token) && token.length >= KID_MIN_FIXED_LENGTH && token.length <= KID_MAX_LENGTH) {
      samples.push(token);
    } else {
      invalidTokens.push(token);
    }
  }

  if (samples.length === 0) {
    return {
      samples: [],
      invalidTokens,
      lengths: [],
      mod10MatchesAll: false,
      mod11MatchesAll: false,
      detectedModulus: null,
      suggested: null,
      status: 'invalid',
      summary: t(
        'Skriv inn en gyldig KID på 4–25 siffer (kun tall).',
        'Enter a valid KID of 4–25 digits (numbers only).',
      ),
    };
  }

  const lengths = Array.from(new Set(samples.map((k) => k.length))).sort((a, b) => a - b);
  const fixedLen = lengths.length === 1 ? lengths[0]! : null;
  const mod10MatchesAll = samples.every((k) => mod10CheckDigit(k.slice(0, -1)) === k.slice(-1));
  const mod11MatchesAll = samples.every((k) => mod11CheckDigit(k.slice(0, -1)) === k.slice(-1));

  if (!mod10MatchesAll && !mod11MatchesAll) {
    return {
      samples,
      invalidTokens,
      lengths,
      mod10MatchesAll,
      mod11MatchesAll,
      detectedModulus: null,
      suggested: null,
      status: 'invalid',
      summary: t(
        'Kontrollsifferet stemmer ikke med verken Modulus 10 eller Modulus 11. Sjekk at hele KID-nummeret ble limt inn uten skrivefeil.',
        'The check digit does not match either Modulus 10 or Modulus 11. Check that the entire KID number was pasted without typos.',
      ),
    };
  }

  if (mod10MatchesAll && mod11MatchesAll) {
    const lenDescNb =
      fixedLen !== null ? `${fixedLen} siffer` : `lengde ${lengths.join(' / ')} siffer`;
    const lenDescEn =
      fixedLen !== null ? `${fixedLen} digits` : `lengths ${lengths.join(' / ')} digits`;
    return {
      samples,
      invalidTokens,
      lengths,
      mod10MatchesAll,
      mod11MatchesAll,
      detectedModulus: null,
      suggested: null,
      status: 'ambiguous',
      summary: t(
        `${lenDescNb}, men kontrollsifferet passer både Modulus 10 og Modulus 11. Lim inn en gammel KID til for å skille dem sikkert, eller sjekk OCR-avtalen i nettbanken.`,
        `${lenDescEn}, but the check digit matches both Modulus 10 and Modulus 11. Paste one more old KID to tell them apart reliably, or check your bank OCR agreement.`,
      ),
    };
  }

  const detectedModulus: OcrKidModulus = mod10MatchesAll ? 'mod10' : 'mod11';
  const modLabel = detectedModulus === 'mod11' ? 'Modulus 11' : 'Modulus 10';
  const normalizedCurrent = normalizeKidFormat(currentFormat);

  let suggestedFormat: OcrKidFormat;
  if (fixedLen === null) {
    suggestedFormat = normalizedCurrent === 'unik' ? 'faktura' : normalizedCurrent;
  } else if (fixedLen >= minKidLengthForFormat(normalizedCurrent)) {
    suggestedFormat = normalizedCurrent;
  } else if (fixedLen >= KID_MIN_OPAQUE_LENGTH) {
    suggestedFormat = 'unik';
  } else {
    suggestedFormat = 'faktura';
  }

  let summary: string;
  if (fixedLen !== null) {
    const shortNote =
      fixedLen < KID_MIN_OPAQUE_LENGTH && suggestedFormat === 'faktura'
        ? t(
            ' KID-stil settes til «Kun fakturanummer» fordi avtalen bruker færre enn 8 siffer.',
            ' KID style is set to "Invoice number only" because the agreement uses fewer than 8 digits.',
          )
        : '';
    summary =
      t(
        `Gjenkjent fra tidligere KID: fast ${fixedLen} siffer og ${modLabel}.`,
        `Detected from previous KID: fixed ${fixedLen} digits and ${modLabel}.`,
      ) + shortNote;
  } else {
    summary = t(
      `Gjenkjent fra tidligere KID: flere lengder (${lengths.join(', ')} siffer) og ${modLabel}. Kontroller i nettbanken hvilke lengder OCR-avtalen godtar.`,
      `Detected from previous KID: multiple lengths (${lengths.join(', ')} digits) and ${modLabel}. Verify in your online bank which lengths your OCR agreement allows.`,
    );
  }

  return {
    samples,
    invalidTokens,
    lengths,
    mod10MatchesAll,
    mod11MatchesAll,
    detectedModulus,
    suggested: {
      format: suggestedFormat,
      length: fixedLen,
      modulus: detectedModulus,
    },
    status: 'matched',
    summary,
  };
}

/**
 * Norwegian formatting for money and dates.
 *
 * Amounts arrive from the API as decimal *strings* and are only turned into
 * numbers here, at the last possible moment, purely to be displayed. Nothing in
 * this file ever computes with them: a ledger total recalculated in JavaScript
 * would be a second source of truth, and a float one at that.
 */

import { isEnglish } from './i18n';

const KRONER_NB = new Intl.NumberFormat('nb-NO', {
  style: 'currency',
  currency: 'NOK',
  minimumFractionDigits: 2,
});

const KRONER_EN = new Intl.NumberFormat('en-GB', {
  style: 'currency',
  currency: 'NOK',
  minimumFractionDigits: 2,
});

const DATE_NB = new Intl.DateTimeFormat('nb-NO', { day: '2-digit', month: 'short', year: 'numeric' });
const DATE_EN = new Intl.DateTimeFormat('en-GB', { day: '2-digit', month: 'short', year: 'numeric' });
const OSLO_DAY = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Europe/Oslo',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const ISO_DATE_PREFIX = /^(\d{4})-(\d{2})-(\d{2})/;

interface IsoCalendarDate {
  year: number;
  month: number;
  day: number;
  yearStr: string;
  monthStr: string;
  dayStr: string;
  date: Date;
}

function parseIsoCalendarDate(value: string): IsoCalendarDate | null {
  const trimmed = value.trim();
  const match = ISO_DATE_PREFIX.exec(trimmed);
  if (match === null) return null;
  const rest = trimmed.slice(match[0].length);
  if (rest !== '' && !/^[T\s]/.test(rest)) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (
    !Number.isFinite(year) ||
    !Number.isFinite(month) ||
    !Number.isFinite(day) ||
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > 31
  ) {
    return null;
  }
  const date = new Date(year, month - 1, day);
  if (
    !Number.isFinite(date.getTime()) ||
    date.getFullYear() !== year ||
    date.getMonth() !== month - 1 ||
    date.getDate() !== day
  ) {
    return null;
  }
  return {
    year,
    month,
    day,
    yearStr: match[1]!,
    monthStr: match[2]!,
    dayStr: match[3]!,
    date,
  };
}

/** Format an ISO `YYYY-MM-DD` date (or ISO datetime) as `DD.MM.YYYY` (passing through unexpected inputs). */
export function isoDateDotted(iso: string): string {
  const parsed = parseIsoCalendarDate(iso);
  if (parsed === null) return iso;
  return `${parsed.dayStr}.${parsed.monthStr}.${parsed.yearStr}`;
}

/** Parse an ISO `YYYY-MM-DD` date (or ISO datetime) string to UTC midnight epoch milliseconds. */
export function isoToUtcDayMs(iso: string): number {
  const match = ISO_DATE_PREFIX.exec(iso.trim());
  if (match !== null) {
    return Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  }
  const [year, month, day] = iso.split('-').map(Number);
  return Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1);
}

/** Normalise search text or query tokens for case/width-insensitive matching. */
export function normaliseSearchText(value: string): string {
  return value.trim().toLowerCase().normalize('NFKC');
}

const PLAIN_DECIMAL = /^([+-]?)(\d+)(?:[.,](\d+))?$/;

export interface DecimalFormatOptions {
  /** Add locale thousands grouping (`1 250,5` in nb / `1,250.5` in en). Default false (safe for inputs). */
  group?: boolean;
  /** Minimum fraction digits to keep when a fractional part is non-zero (e.g. 2 for øre, 4 for FX rates). */
  minFractionDigitsIfNonInteger?: number;
}

/**
 * Strip redundant trailing decimal zeros from a backend decimal string without
 * float conversion (`"1.000"` -> `"1"`, `"25.000000"` -> `"25"`, `"2.500"` ->
 * `"2,5"`, `"-0.000"` -> `"0"`). Uses `,` in Norwegian and `.` in English.
 */
export function formatDecimalInput(
  value: string | null | undefined,
  options: DecimalFormatOptions = {},
): string {
  if (value === null || value === undefined) return '';
  const trimmed = value.trim();
  if (trimmed === '') return '';
  const en = isEnglish();
  const decSep = en ? '.' : ',';
  const match = PLAIN_DECIMAL.exec(trimmed);
  if (match === null) {
    return en ? trimmed.replace(',', '.') : trimmed.replace('.', ',');
  }
  const hasNonZero = /[1-9]/.test(trimmed);
  const sign = match[1] === '-' && hasNonZero ? '-' : '';
  const intRaw = match[2].replace(/^0+(?=\d)/, '');
  const intFormatted = options.group
    ? intRaw.replace(/\B(?=(\d{3})+(?!\d))/g, en ? ',' : '\u00a0')
    : intRaw;
  let frac = (match[3] ?? '').replace(/0+$/, '');
  const minFrac = options.minFractionDigitsIfNonInteger ?? 0;
  if (frac !== '' && frac.length < minFrac) {
    frac = frac.padEnd(minFrac, '0');
  }
  return frac === '' ? `${sign}${intFormatted}` : `${sign}${intFormatted}${decSep}${frac}`;
}

/**
 * Format a unit price or money input (`Numeric(38, 4)` / `Numeric(38, 2)`):
 * drops redundant trailing zeros on whole amounts (`"10.0000"` -> `"10"`),
 * keeps two øre digits on fractional amounts (`"10.5000"` -> `"10,50"`), and
 * preserves sub-øre precision (`"12.3456"` -> `"12,3456"`).
 */
export function formatPriceInput(value: string | null | undefined): string {
  return formatDecimalInput(value, { minFractionDigitsIfNonInteger: 2 });
}

/**
 * Format a decimal value for display with locale thousands separators and no
 * redundant trailing zeros (`"1250.500"` -> `"1 250,5"`, `"25.000000"` -> `"25"`).
 */
export function formatDecimalDisplay(value: string | null | undefined): string {
  return formatDecimalInput(value, { group: true });
}

/**
 * Format an exchange rate (`Numeric(18, 8)` / `Numeric(14, 6)`) without noisy
 * trailing zeros: whole numbers render cleanly (`"1.00000000"` -> `"1"`), and
 * fractional rates keep at least 4 decimals (`"11.42500000"` -> `"11,4250"`,
 * `"11.42567800"` -> `"11,425678"`).
 */
export function formatExchangeRateValue(value: string | null | undefined): string {
  return formatDecimalInput(value, { minFractionDigitsIfNonInteger: 4 });
}

export function kroner(amount: string): string {
  const value = Number(amount);
  const en = isEnglish();
  if (!Number.isFinite(value)) return en ? `NOK ${amount}` : `${amount} kr`;
  return (en ? KRONER_EN : KRONER_NB).format(value === 0 ? 0 : value);
}

/** Format an amount as NOK via `kroner()` or `<CCY> <amount>` for foreign currencies. */
export function formatCurrencyAmount(amount: string, currency = 'NOK'): string {
  const ccy = currency.toUpperCase();
  return ccy === 'NOK' ? kroner(amount) : `${ccy} ${amount}`;
}

/**
 * Formats an ISO date (`2026-03-14`) or ISO datetime (`2026-03-14T12:34:56Z`)
 * without letting the timezone shift it. Returns `value` unchanged if it does
 * not start with a valid calendar date.
 */
export function isoDate(value: string): string {
  const parsed = parseIsoCalendarDate(value);
  if (parsed === null) return value;
  return (isEnglish() ? DATE_EN : DATE_NB).format(parsed.date);
}

/** Today as `yyyy-mm-dd`, in the browser's own calendar. */
export function todayIso(): string {
  const now = new Date();
  const month = `${now.getMonth() + 1}`.padStart(2, '0');
  const day = `${now.getDate()}`.padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

/**
 * Today in Norway (`Europe/Oslo`) as `YYYY-MM-DD`.
 *
 * Avoids `Date#toISOString().slice(0, 10)` (UTC), which shows yesterday's date
 * (and on 1 January, the previous year) during the first 1 to 2 hours after
 * midnight in Norway.
 */
export function osloToday(now: Date = new Date()): string {
  const parts = Object.fromEntries(OSLO_DAY.formatToParts(now).map((part) => [part.type, part.value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

/**
 * A Norwegian account number as it is read: `1506.20.33158`.
 *
 * Stored and sent as eleven bare digits, so the grouping is presentation only, and
 * it is the same grouping the invoice PDF uses. Anything that is not eleven
 * digits comes back untouched: a value stored before the format was enforced
 * should be shown as it is rather than cut into a shape it does not have.
 */
export function kontonummer(value: string): string {
  const cleaned = value.trim().replace(/[\s.-]+/g, '');
  if (!/^\d{11}$/.test(cleaned)) {
    const upper = cleaned.toUpperCase();
    if (/^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$/.test(upper)) {
      return formatIban(upper);
    }
    return value;
  }
  return `${cleaned.slice(0, 4)}.${cleaned.slice(4, 6)}.${cleaned.slice(6)}`;
}

/**
 * Format an ISO 13616 IBAN in groups of four characters for display.
 * Returns `value` unchanged if it does not match basic IBAN shape.
 */
export function formatIban(value: string): string {
  const cleaned = value.trim().replace(/[\s.-]+/g, '').toUpperCase();
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$/.test(cleaned)) return value;
  return cleaned.replace(/(.{4})(?=.)/g, '$1 ');
}

/**
 * An organisasjonsnummer as it is read and printed: `938 193 045`.
 *
 * Nine bare digits everywhere else (that is what is stored, sent and filed),
 * so this is presentation only, and it is the grouping Enhetsregisteret and
 * Altinn both use. Anything that is not nine digits comes back untouched
 * rather than cut into a shape it does not have.
 */
export function orgnummer(value: string | null | undefined): string {
  if (!value) return '';
  const digits = value.replace(/\D+/g, '');
  if (digits.length !== 9) return value;
  return `${digits.slice(0, 3)} ${digits.slice(3, 6)} ${digits.slice(6)}`;
}

/**
 * Subtitle line for a company header: `Org.nr. 938 193 045` for businesses,
 * or `Privatperson (uten org.nr.)` for private individuals without an orgnr.
 */
export function companyOrgnrLabel(orgnr: string | null | undefined): string {
  if (!orgnr) return 'Privatperson (uten org.nr.)';
  return `Org.nr. ${orgnummer(orgnr)}`;
}

/** Safe filename identifier: 9-digit orgnr when present, else `privat-<id>`. */
export function companyFileSlug(company: { id: number; orgnr: string | null | undefined }): string {
  const digits = (company.orgnr ?? '').replace(/\D+/g, '');
  if (digits.length === 9) return digits;
  return `privat-${company.id}`;
}

export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} kB`;
  const mb = (bytes / (1024 * 1024)).toFixed(1);
  return `${isEnglish() ? mb : mb.replace('.', ',')} MB`;
}

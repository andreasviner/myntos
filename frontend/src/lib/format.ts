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

const ISO_DATE_PREFIX = /^(\d{4})-(\d{2})-(\d{2})/;

export function kroner(amount: string): string {
  const value = Number(amount);
  const en = isEnglish();
  if (!Number.isFinite(value)) return en ? `NOK ${amount}` : `${amount} kr`;
  return (en ? KRONER_EN : KRONER_NB).format(value);
}

/**
 * Formats an ISO date (`2026-03-14`) or ISO datetime (`2026-03-14T12:34:56Z`)
 * without letting the timezone shift it. Returns `value` unchanged if it does
 * not start with a valid calendar date.
 */
export function isoDate(value: string): string {
  const match = ISO_DATE_PREFIX.exec(value.trim());
  if (match === null) return value;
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
    return value;
  }
  const date = new Date(year, month - 1, day);
  if (
    !Number.isFinite(date.getTime()) ||
    date.getFullYear() !== year ||
    date.getMonth() !== month - 1 ||
    date.getDate() !== day
  ) {
    return value;
  }
  return (isEnglish() ? DATE_EN : DATE_NB).format(date);
}

/** Today as `yyyy-mm-dd`, in the browser's own calendar. */
export function todayIso(): string {
  const now = new Date();
  const month = `${now.getMonth() + 1}`.padStart(2, '0');
  const day = `${now.getDate()}`.padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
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
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

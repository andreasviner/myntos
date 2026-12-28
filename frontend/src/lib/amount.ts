/**
 * Turning an amount a person typed into the decimal string the API reads.
 *
 * Text in, text out: nothing here makes a number of it, for the reason
 * lib/format.ts gives. A float would round 0.1 + 0.2, and an opening balance
 * that is an øre out does not post. The backend parses the string as a
 * Decimal and is the one that decides whether it balances.
 *
 * Norwegian input is the case that matters: «1 234,56» with a space or a
 * no-break space between the thousands and a comma before the øre. A dot as
 * the decimal mark is accepted too, because that is what a pasted figure from
 * an English spreadsheet looks like. What cannot be read returns null rather
 * than a guess, and the page says which field it was.
 */

import { parseNorwegianAmount } from './number_parse';

/**
 * `decimals` is 2 for money. A count of feed in kilos, or a value per kilo
 * from the takseringsregler (0,45 kr), is not money and may need more; the
 * backend still says how many it accepts.
 */
export function normaliseAmount(raw: string, decimals = 2): string | null {
  return parseNorwegianAmount(raw, {
    decimals,
    emptyAsZero: true,
    allowThousandsDot: true,
    stripCurrency: true,
  });
}

/**
 * Parse a decimal string (Norwegian or English format) into exact integer øre
 * (BigInt), returning `null` when empty, unparseable, or > 2 decimals.
 */
export function parseDecimalToOreBigInt(
  raw: string,
  options: { emptyAsZero?: boolean } = {},
): bigint | null {
  if (!options.emptyAsZero && raw.trim() === '') return null;
  const norm = normaliseAmount(raw, 2);
  if (norm === null) return null;
  const negative = norm.startsWith('-');
  const unsigned = negative ? norm.slice(1) : norm;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const fracPadded = (fracPart + '00').slice(0, 2);
  const magnitude = BigInt(wholePart || '0') * 100n + BigInt(fracPadded);
  return negative && magnitude !== 0n ? -magnitude : magnitude;
}

/** Parse a decimal string into exact integer øre (BigInt), falling back to `0n`. */
export function parseOreBigInt(raw: string): bigint {
  return parseDecimalToOreBigInt(raw, { emptyAsZero: true }) ?? 0n;
}

/** Format exact integer øre (BigInt) as a canonical 2-decimal string (`"1234.50"`). */
export function formatOreBigInt(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const cents = (abs % 100n).toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole.toString()}.${cents}`;
}

/**
 * Parse a decimal string into exact safe-integer øre (`number`), returning
 * `null` when empty, unparseable, > 2 decimals, or outside `MAX_SAFE_INTEGER`.
 */
export function parseDecimalToOreNumber(raw: string): number | null {
  const ore = parseDecimalToOreBigInt(raw, { emptyAsZero: false });
  if (ore === null) return null;
  const asNum = Number(ore);
  return Number.isSafeInteger(asNum) ? asNum : null;
}

/** Format exact integer øre (`number`) as a canonical 2-decimal string (`"1234.50"`). */
export function formatOreNumber(ore: number): string {
  const rounded = Math.round(ore);
  const negative = rounded < 0;
  const abs = Math.abs(rounded);
  const whole = Math.floor(abs / 100);
  const cents = String(abs % 100).padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${cents}`;
}

const ZERO_DECIMAL_RE = /^[-+]?0+(?:\.0+)?$/;

/**
 * Exact string check for zero decimal amounts (`"0"`, `"0.00"`, `"-0.00"`),
 * avoiding floating-point conversion.
 */
export function isZeroDecimal(
  amount: string | null | undefined,
  options: { emptyIsZero?: boolean } = {},
): boolean {
  if (amount === undefined || amount === null || amount === '') {
    return options.emptyIsZero === true;
  }
  return ZERO_DECIMAL_RE.test(amount.trim());
}

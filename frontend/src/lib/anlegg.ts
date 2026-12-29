/**
 * Pure helpers for the /anlegg/ workspace: accounting depreciation method labels,
 * Norwegian month names, temporary difference classification, and write-down validation.
 */

import { normaliseAmount, parseDecimalToOreBigInt } from './amount';
import type { AccountingDepreciationMethod } from './api';

export const NORWEGIAN_MONTHS: readonly { month: number; label: string }[] = [
  { month: 1, label: 'Januar' },
  { month: 2, label: 'Februar' },
  { month: 3, label: 'Mars' },
  { month: 4, label: 'April' },
  { month: 5, label: 'Mai' },
  { month: 6, label: 'Juni' },
  { month: 7, label: 'Juli' },
  { month: 8, label: 'August' },
  { month: 9, label: 'September' },
  { month: 10, label: 'Oktober' },
  { month: 11, label: 'November' },
  { month: 12, label: 'Desember' },
];

export function accountingMethodLabel(
  method: AccountingDepreciationMethod,
  usefulLifeMonths: number | null,
): string {
  if (method === 'linear_monthly') {
    return usefulLifeMonths !== null
      ? `Lineær månedlig (${usefulLifeMonths} mnd)`
      : 'Lineær månedlig';
  }
  return 'Skattemessig saldo';
}

export function monthName(month: number): string {
  return NORWEGIAN_MONTHS.find((entry) => entry.month === month)?.label ?? String(month);
}

/**
 * Format a fractional depreciation rate string (`"0.14"`, `"0.20"`, `"0.30"`)
 * as Norwegian percent (`"14 %"`, `"20 %"`, `"30 %"`) via exact decimal shift,
 * avoiding IEEE-754 drift (such as `0.14 * 100 === 14.000000000000002`).
 */
export function formatRatePercent(rate: string | null): string {
  if (rate === null) return '';
  const cleaned = rate.trim();
  if (cleaned === '') return '';
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (match === null) return `${cleaned} %`;
  const sign = match[1] ?? '';
  const whole = match[2] ?? '0';
  const frac = (match[3] ?? '').padEnd(2, '0');
  const intPart = (whole + frac.slice(0, 2)).replace(/^0+(?=\d)/, '');
  const decPart = frac.slice(2).replace(/0+$/, '');
  const isZero = intPart === '0' && decPart === '';
  const prefix = isZero ? '' : sign;
  return decPart === '' ? `${prefix}${intPart} %` : `${prefix}${intPart},${decPart} %`;
}

/**
 * Describe a temporary difference (accounting value minus tax value) in plain Norwegian.
 * Positive = taxable temporary difference (deferred tax liability basis).
 * Negative = deductible temporary difference (deferred tax asset basis).
 */
export function describeTemporaryDifference(differenceDecimal: string): {
  kind: 'liability' | 'asset' | 'none';
  label: string;
} {
  const ore = parseDecimalToOreBigInt(differenceDecimal);
  if (ore === null || ore === 0n) {
    return { kind: 'none', label: 'Ingen midlertidig forskjell' };
  }
  if (ore > 0n) {
    return { kind: 'liability', label: 'Skattepliktig forskjell (grunnlag for utsatt skatt)' };
  }
  return { kind: 'asset', label: 'Fradragsberettiget forskjell (grunnlag for utsatt skattefordel)' };
}

export interface WritedownDraftValidation {
  error: string | null;
  amount: string | null;
  reason: string;
}

export function validateWritedownDraft(input: {
  eventDate: string;
  amount: string;
  reason: string;
}): WritedownDraftValidation {
  if (input.eventDate.trim() === '') {
    return { error: 'Oppgi dato for nedskrivningen.', amount: null, reason: '' };
  }
  const normalised = normaliseAmount(input.amount);
  const ore = normalised === null ? null : parseDecimalToOreBigInt(normalised);
  if (normalised === null || ore === null || ore <= 0n) {
    return {
      error: 'Oppgi et gyldig nedskrivningsbeløp større enn null.',
      amount: null,
      reason: '',
    };
  }
  const cleanedReason = input.reason.trim();
  if (cleanedReason === '') {
    return {
      error: 'Oppgi en skriftlig årsak til verdifallet (regnskapsloven § 5-3).',
      amount: null,
      reason: '',
    };
  }
  return { error: null, amount: normalised, reason: cleanedReason };
}

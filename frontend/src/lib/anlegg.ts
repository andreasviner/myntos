/**
 * Pure helpers for the /anlegg/ workspace: accounting depreciation method labels,
 * Norwegian month names, temporary difference classification, and write-down validation.
 */

import { normaliseAmount } from './amount';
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
 * Describe a temporary difference (accounting value minus tax value) in plain Norwegian.
 * Positive = taxable temporary difference (deferred tax liability basis).
 * Negative = deductible temporary difference (deferred tax asset basis).
 */
export function describeTemporaryDifference(differenceDecimal: string): {
  kind: 'liability' | 'asset' | 'none';
  label: string;
} {
  const numeric = Number(differenceDecimal);
  if (!Number.isFinite(numeric) || Math.abs(numeric) < 0.005) {
    return { kind: 'none', label: 'Ingen midlertidig forskjell' };
  }
  if (numeric > 0) {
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
  if (normalised === null || Number(normalised) <= 0) {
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

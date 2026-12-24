/**
 * Pure helpers for the /bank/ workspace: bank rules, multi-invoice settlement
 * tallies, and bank-line-to-composite balance checks.
 *
 * Every amount calculation works in integer øre parsed from decimal strings so
 * the UI matches the backend's exact Decimal arithmetic without float drift.
 * The backend remains the authority when posting; these helpers keep the live
 * difference indicator honest before the user submits.
 */

import { normaliseAmount } from './amount';
import type { BankRule, BankRuleDirection, Direction, UnmatchedBankVoucher } from './api';

/**
 * Parse a decimal string (Norwegian or English format) into exact integer øre.
 * Returns null on empty, non-numeric, or more than 2 decimal places.
 */
export function toOre(raw: string): number | null {
  if (raw.trim() === '') return null;
  const normalised = normaliseAmount(raw, 2);
  if (normalised === null) return null;
  const negative = normalised.startsWith('-');
  const unsigned = negative ? normalised.slice(1) : normalised;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const padded = (fracPart + '00').slice(0, 2);
  const whole = Number.parseInt(wholePart, 10);
  const cents = Number.parseInt(padded, 10);
  if (!Number.isSafeInteger(whole) || !Number.isSafeInteger(cents)) return null;
  const magnitude = whole * 100 + cents;
  if (!Number.isSafeInteger(magnitude)) return null;
  return negative && magnitude !== 0 ? -magnitude : magnitude;
}

/**
 * Format exact integer øre as a dot-decimal string suitable for the API
 * (e.g. `125050 -> "1250.50"`, `-50 -> "-0.50"`).
 */
export function fromOre(ore: number): string {
  const negative = ore < 0;
  const abs = Math.abs(ore);
  const whole = Math.floor(abs / 100);
  const cents = String(abs % 100).padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${cents}`;
}

/**
 * Format integer øre for Norwegian input fields with a comma decimal mark
 * (e.g. `125050 -> "1250,50"`).
 */
export function toInputAmount(ore: number): string {
  return fromOre(ore).replace('.', ',');
}

export interface AllocationRowInput {
  /** User-entered or pre-filled amount string for one selected invoice. */
  amount: string;
  /** Current open balance of that invoice as a decimal string. */
  outstanding: string;
}

export interface AllocationSummary {
  targetOre: number;
  allocatedOre: number;
  /** Positive means more remains to allocate; negative means over-allocated. */
  remainingOre: number;
  allocatedDecimal: string;
  remainingDecimal: string;
  /** True when at least one row is valid, none exceed outstanding, and the sum equals target. */
  isExact: boolean;
  /** True when at least one valid row is selected and a positive remainder can be booked as overpayment. */
  canBookOverpayment: boolean;
  /** True when ready to submit (either exact sum or valid customer overpayment enabled). */
  canSubmit: boolean;
  /** True when any selected row has an invalid, non-positive, or over-outstanding amount. */
  hasInvalid: boolean;
  /** Count of rows whose amount exceeds that invoice's open balance. */
  overOutstandingCount: number;
}

/**
 * Summarise a 1-to-many invoice allocation draft against the bank line amount.
 * Used to drive the live «Fordelt / Gjenstår» readout and submit button state.
 */
export function summariseAllocations(
  targetAmount: string,
  rows: readonly AllocationRowInput[],
  options?: { allowOverpayment?: boolean },
): AllocationSummary {
  const targetOre = toOre(targetAmount) ?? 0;
  let allocatedOre = 0;
  let hasInvalid = false;
  let overOutstandingCount = 0;

  for (const row of rows) {
    const amountOre = toOre(row.amount);
    const openOre = toOre(row.outstanding);
    if (amountOre === null || amountOre <= 0) {
      hasInvalid = true;
      continue;
    }
    allocatedOre += amountOre;
    if (openOre !== null && amountOre > openOre) {
      hasInvalid = true;
      overOutstandingCount += 1;
    }
  }

  const remainingOre = targetOre - allocatedOre;
  const isExact = rows.length > 0 && !hasInvalid && remainingOre === 0;
  const canBookOverpayment = rows.length > 0 && !hasInvalid && remainingOre > 0;
  const canSubmit = isExact || (Boolean(options?.allowOverpayment) && canBookOverpayment);

  return {
    targetOre,
    allocatedOre,
    remainingOre,
    allocatedDecimal: fromOre(allocatedOre),
    remainingDecimal: fromOre(remainingOre),
    isExact,
    canBookOverpayment,
    canSubmit,
    hasInvalid,
    overOutstandingCount,
  };
}

/**
 * Suggest the default allocation when a user ticks an invoice in the 1-to-many
 * dialog: the lesser of that invoice's open balance and what still remains of
 * the bank line, or the full open balance if nothing remains.
 */
export function suggestAllocation(outstanding: string, remainingOre: number): string {
  const openOre = toOre(outstanding);
  if (openOre === null || openOre <= 0) return '';
  if (remainingOre > 0 && remainingOre < openOre) {
    return toInputAmount(remainingOre);
  }
  return toInputAmount(openOre);
}

export interface CompositeLineInput {
  /** Cash direction of the chosen category: `inn` increases bank, `ut` decreases bank. */
  direction: Direction | null;
  /** User-entered gross amount string. */
  grossAmount: string;
}

export interface CompositeSummary {
  /** Signed cash impact expected by the bank line (+amount for inn, -amount for ut). */
  targetSignedOre: number;
  /** Net signed cash impact of the entered composite lines. */
  netSignedOre: number;
  /** `targetSignedOre - netSignedOre`; zero means the split matches the bank line to the øre. */
  diffOre: number;
  netDecimal: string;
  diffDecimal: string;
  /** True when at least 2 valid lines are entered and their net equals the bank line exactly. */
  isExact: boolean;
  hasInvalid: boolean;
}

/**
 * Compare the net signed cash effect of composite entry lines against a bank line.
 *
 * A farm settlement (e.g. milk delivery +12 500 kr minus feed -5 000 kr and levy
 * -100 kr = +7 400 kr) mixes `inn` and `ut` lines; only the net has to match the
 * bank statement line to the exact øre.
 */
export function summariseComposite(
  targetAmount: string,
  targetDirection: Direction,
  lines: readonly CompositeLineInput[],
): CompositeSummary {
  const magnitude = toOre(targetAmount) ?? 0;
  const targetSignedOre = targetDirection === 'inn' ? magnitude : -magnitude;
  let netSignedOre = 0;
  let hasInvalid = false;

  for (const line of lines) {
    const ore = toOre(line.grossAmount);
    if (line.direction === null || ore === null || ore <= 0) {
      hasInvalid = true;
      continue;
    }
    netSignedOre += line.direction === 'inn' ? ore : -ore;
  }

  const diffOre = targetSignedOre - netSignedOre;
  const isExact = lines.length >= 2 && !hasInvalid && diffOre === 0;

  return {
    targetSignedOre,
    netSignedOre,
    diffOre,
    netDecimal: fromOre(netSignedOre),
    diffDecimal: fromOre(diffOre),
    isExact,
    hasInvalid,
  };
}

export interface MultiVoucherMatchSummary {
  targetOre: number;
  selectedOre: number;
  /** `targetOre - selectedOre`; zero means the selected vouchers equal the bank line to the øre. */
  remainingOre: number;
  selectedDecimal: string;
  remainingDecimal: string;
  selectedCount: number;
  /** True when at least 1 valid voucher is selected and their exact sum equals the bank line. */
  isExact: boolean;
}

/**
 * Summarise a single- or multi-voucher match selection against one bank statement line.
 * Works in exact integer øre to mirror the backend's Decimal equality check.
 */
export function summariseVoucherMatch(
  targetAmount: string,
  selectedAmounts: readonly string[],
): MultiVoucherMatchSummary {
  const targetOre = toOre(targetAmount) ?? 0;
  let selectedOre = 0;
  let validCount = 0;
  for (const amount of selectedAmounts) {
    const ore = toOre(amount);
    if (ore === null || ore <= 0) continue;
    selectedOre += ore;
    validCount += 1;
  }
  const remainingOre = targetOre - selectedOre;
  return {
    targetOre,
    selectedOre,
    remainingOre,
    selectedDecimal: fromOre(selectedOre),
    remainingDecimal: fromOre(remainingOre),
    selectedCount: validCount,
    isExact: validCount >= 1 && remainingOre === 0,
  };
}

/**
 * Filter unmatched bank vouchers by a free-text query (matching voucher no,
 * description, counterparty, ISO/Norwegian date, account, or amount) and place
 * exact-amount matches first while preserving server ordering within each group.
 */
export function filterAndSortVoucherCandidates(
  candidates: readonly UnmatchedBankVoucher[],
  targetAmount: string,
  query: string,
): UnmatchedBankVoucher[] {
  const targetOre = toOre(targetAmount);
  const needle = query.trim().toLowerCase();
  const compactNeedle = needle.replace(/\s+/g, '');

  const filtered =
    needle === ''
      ? [...candidates]
      : candidates.filter((candidate) => {
          const [yyyy, mm, dd] = candidate.occurred_on.split('-');
          const norwegianDate = dd && mm && yyyy ? `${dd}.${mm}.${yyyy}` : '';
          const commaAmount = candidate.amount.replace('.', ',');
          const haystack = [
            candidate.voucher_no,
            candidate.description,
            candidate.party_name ?? '',
            candidate.occurred_on,
            norwegianDate,
            candidate.bank_account,
            candidate.amount,
            commaAmount,
          ]
            .join(' ')
            .toLowerCase();
          return (
            haystack.includes(needle) ||
            haystack.replace(/\s+/g, '').includes(compactNeedle)
          );
        });

  if (targetOre === null) return filtered;
  const exact: UnmatchedBankVoucher[] = [];
  const rest: UnmatchedBankVoucher[] = [];
  for (const candidate of filtered) {
    if (toOre(candidate.amount) === targetOre) {
      exact.push(candidate);
    } else {
      rest.push(candidate);
    }
  }
  return [...exact, ...rest];
}

/** Human-readable Norwegian label for a bank rule's direction filter. */
export function ruleDirectionLabel(direction: BankRuleDirection): string {
  switch (direction) {
    case 'inn':
      return 'Inn på konto';
    case 'ut':
      return 'Ut fra konto';
    case 'begge':
      return 'Inn og ut';
  }
}

/** Build a short, readable description of the matching filters on a bank rule. */
export function ruleCriteriaParts(
  rule: Pick<BankRule, 'direction' | 'match_text' | 'match_counterparty' | 'min_amount' | 'max_amount'>,
  formatAmount: (value: string) => string,
): string[] {
  const parts: string[] = [ruleDirectionLabel(rule.direction)];
  if (rule.match_text) parts.push(`tekst inneholder «${rule.match_text}»`);
  if (rule.match_counterparty) parts.push(`motpart inneholder «${rule.match_counterparty}»`);
  if (rule.min_amount !== null && rule.max_amount !== null) {
    parts.push(`beløp ${formatAmount(rule.min_amount)} til ${formatAmount(rule.max_amount)}`);
  } else if (rule.min_amount !== null) {
    parts.push(`minst ${formatAmount(rule.min_amount)}`);
  } else if (rule.max_amount !== null) {
    parts.push(`høyst ${formatAmount(rule.max_amount)}`);
  }
  return parts;
}

export interface RuleDraftValidation {
  error: string | null;
  minAmount: string | null;
  maxAmount: string | null;
}

/**
 * Validate a bank rule form before submitting to the backend.
 * Mirrors the backend's rule invariants so users get immediate feedback.
 */
export function validateRuleDraft(input: {
  name: string;
  matchText: string;
  matchCounterparty: string;
  minAmount: string;
  maxAmount: string;
  typeCode: string;
  typeDirection: Direction | null;
  ruleDirection: BankRuleDirection;
}): RuleDraftValidation {
  if (input.name.trim() === '') {
    return { error: 'Gi bankregelen et navn.', minAmount: null, maxAmount: null };
  }
  if (input.matchText.trim() === '' && input.matchCounterparty.trim() === '') {
    return {
      error: 'Fyll inn minst tekstfilter eller motpart, så regelen ikke treffer alle linjer.',
      minAmount: null,
      maxAmount: null,
    };
  }
  if (input.typeCode === '') {
    return { error: 'Velg hvilken kategori regelen skal foreslå.', minAmount: null, maxAmount: null };
  }
  if (
    input.ruleDirection !== 'begge' &&
    input.typeDirection !== null &&
    input.typeDirection !== input.ruleDirection
  ) {
    return {
      error: 'Kategorien går motsatt vei av retningen på regelen.',
      minAmount: null,
      maxAmount: null,
    };
  }

  let minOre: number | null = null;
  let maxOre: number | null = null;
  if (input.minAmount.trim() !== '') {
    minOre = toOre(input.minAmount);
    if (minOre === null || minOre < 0) {
      return { error: 'Minstebeløpet må være et gyldig tall (0 eller høyere).', minAmount: null, maxAmount: null };
    }
  }
  if (input.maxAmount.trim() !== '') {
    maxOre = toOre(input.maxAmount);
    if (maxOre === null || maxOre < 0) {
      return { error: 'Maksbeløpet må være et gyldig tall (0 eller høyere).', minAmount: null, maxAmount: null };
    }
  }
  if (minOre !== null && maxOre !== null && minOre > maxOre) {
    return {
      error: 'Minstebeløpet kan ikke være større enn maksbeløpet.',
      minAmount: null,
      maxAmount: null,
    };
  }

  return {
    error: null,
    minAmount: minOre === null ? null : fromOre(minOre),
    maxAmount: maxOre === null ? null : fromOre(maxOre),
  };
}

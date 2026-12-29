/**
 * Pure helpers for the /bank/ workspace: bank rules, multi-invoice settlement
 * tallies, and bank-line-to-composite balance checks.
 *
 * Every amount calculation works in integer øre parsed from decimal strings so
 * the UI matches the backend's exact Decimal arithmetic without float drift.
 * The backend remains the authority when posting; these helpers keep the live
 * difference indicator honest before the user submits.
 */

import {
  formatOreBigInt,
  formatOreNumber,
  parseDecimalToOreBigInt,
  parseDecimalToOreNumber,
} from './amount';
import type { BankRuleDirection, Direction, UnmatchedBankVoucher } from './api';

/**
 * Parse a decimal string (Norwegian or English format) into exact integer øre.
 * Returns null on empty, non-numeric, or more than 2 decimal places.
 */
export function toOre(raw: string): number | null {
  return parseDecimalToOreNumber(raw);
}

/**
 * Format exact integer øre as a dot-decimal string suitable for the API
 * (e.g. `125050 -> "1250.50"`, `-50 -> "-0.50"`).
 */
export function fromOre(ore: number): string {
  return formatOreNumber(ore);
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

export const BLOCKED_OVERPAYMENT_ACCOUNTS: ReadonlySet<string> = new Set([
  '1500', // Kundefordringer (subledger control)
  '1900', // Kontanter
  '1920', // Bankinnskudd
  '2050', // Annen egenkapital (locked)
  '2060', // Privatkonto (locked)
  '2080', // Udekket tap (locked)
  '2385', // Kredittkortgjeld (credit card liability, never a customer overpayment account)
  '2400', // Leverandørgjeld (subledger control)
  '2500', // Betalbar skatt (locked)
  '2740', // Oppgjørskonto mva (locked)
  '8300', // Betalbar skatt kostnad (locked)
  '8320', // Endring utsatt skatt (locked)
  '8800', // Årsresultat (locked)
  '8960', // Overføring annen egenkapital (locked)
  '8990', // Udekket tap disponering (locked)
]);

/**
 * Whether an NS 4102 account may be offered as a customer overpayment remainder
 * account in the multi-invoice dialog, mirroring backend `_resolve_overpayment_account`
 * and excluding bank/deposit accounts, VAT accounts, locked closing accounts, and
 * credit-card liability (`2385`).
 */
export function isEligibleOverpaymentAccount(
  accountNumber: string,
  bankGlNumbers: ReadonlySet<string>,
): boolean {
  const num = accountNumber.trim();
  if (num === '') return false;
  if (BLOCKED_OVERPAYMENT_ACCOUNTS.has(num)) return false;
  if (bankGlNumbers.has(num)) return false;
  if (num.startsWith('192') || num.startsWith('195') || num.startsWith('196') || num.startsWith('27')) {
    return false;
  }
  return true;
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
  const parsedTarget = parseDecimalToOreBigInt(targetAmount, { emptyAsZero: false });
  const targetInvalid = parsedTarget === null || parsedTarget <= 0n;
  const targetOreBig = parsedTarget ?? 0n;
  let allocatedOreBig = 0n;
  let hasInvalid = targetInvalid;
  let overOutstandingCount = 0;

  for (const row of rows) {
    const amountOre = parseDecimalToOreBigInt(row.amount, { emptyAsZero: false });
    const openOre = parseDecimalToOreBigInt(row.outstanding, { emptyAsZero: false });
    if (amountOre === null || amountOre <= 0n) {
      hasInvalid = true;
      continue;
    }
    allocatedOreBig += amountOre;
    if (openOre === null || openOre <= 0n) {
      hasInvalid = true;
    } else if (amountOre > openOre) {
      hasInvalid = true;
      overOutstandingCount += 1;
    }
  }

  const remainingOreBig = targetOreBig - allocatedOreBig;
  const isExact = rows.length > 0 && !hasInvalid && remainingOreBig === 0n;
  const canBookOverpayment = rows.length > 0 && !hasInvalid && remainingOreBig > 0n;
  const canSubmit = isExact || (Boolean(options?.allowOverpayment) && canBookOverpayment);

  return {
    targetOre: Number(targetOreBig),
    allocatedOre: Number(allocatedOreBig),
    remainingOre: Number(remainingOreBig),
    allocatedDecimal: formatOreBigInt(allocatedOreBig),
    remainingDecimal: formatOreBigInt(remainingOreBig),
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
  const parsedTarget = parseDecimalToOreBigInt(targetAmount, { emptyAsZero: false });
  const targetInvalid = parsedTarget === null || parsedTarget <= 0n;
  const magnitude = parsedTarget ?? 0n;
  const targetSignedOreBig = targetDirection === 'inn' ? magnitude : -magnitude;
  let netSignedOreBig = 0n;
  let hasInvalid = targetInvalid;

  for (const line of lines) {
    const ore = parseDecimalToOreBigInt(line.grossAmount, { emptyAsZero: false });
    if (line.direction === null || ore === null || ore <= 0n) {
      hasInvalid = true;
      continue;
    }
    netSignedOreBig += line.direction === 'inn' ? ore : -ore;
  }

  const diffOreBig = targetSignedOreBig - netSignedOreBig;
  const isExact = lines.length >= 2 && !hasInvalid && diffOreBig === 0n;

  return {
    targetSignedOre: Number(targetSignedOreBig),
    netSignedOre: Number(netSignedOreBig),
    diffOre: Number(diffOreBig),
    netDecimal: formatOreBigInt(netSignedOreBig),
    diffDecimal: formatOreBigInt(diffOreBig),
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
  const parsedTarget = parseDecimalToOreBigInt(targetAmount, { emptyAsZero: false });
  const targetInvalid = parsedTarget === null || parsedTarget <= 0n;
  const targetOreBig = parsedTarget ?? 0n;
  let selectedOreBig = 0n;
  let validCount = 0;
  let hasInvalid = targetInvalid;
  for (const amount of selectedAmounts) {
    const ore = parseDecimalToOreBigInt(amount, { emptyAsZero: false });
    if (ore === null || ore <= 0n) {
      hasInvalid = true;
      continue;
    }
    selectedOreBig += ore;
    validCount += 1;
  }
  const remainingOreBig = targetOreBig - selectedOreBig;
  return {
    targetOre: Number(targetOreBig),
    selectedOre: Number(selectedOreBig),
    remainingOre: Number(remainingOreBig),
    selectedDecimal: formatOreBigInt(selectedOreBig),
    remainingDecimal: formatOreBigInt(remainingOreBig),
    selectedCount: validCount,
    isExact: validCount >= 1 && !hasInvalid && remainingOreBig === 0n,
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

/**
 * Pure presentation and eligibility helpers for loans and AS dividends (/laan/).
 *
 * Kept free of DOM and network access so labels, account defaults, voucher URLs,
 * and state transitions can be unit-tested directly with Vitest.
 */

import { formatOreBigInt, parseDecimalToOreBigInt } from './amount';
import type {
  CompanyLoan,
  DividendDecision,
  DividendKind,
  DividendStatus,
  LedgerAccount,
  LoanEvent,
  LoanEventType,
  LoanInterestSettlement,
  LoanStatus,
  LoanType,
  RepaymentType,
} from './api';
import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

export interface LiabilityAccountOption {
  number: string;
  description: string;
  autoCreate: boolean;
}

export type InterestAccountOption = LiabilityAccountOption;

const STANDARD_LOAN_ACCOUNTS: ReadonlyArray<{ number: string; description: string }> = [
  { number: '2220', description: 'Gjeld til kredittinstitusjoner' },
  { number: '2240', description: 'Pantelån' },
  { number: '2255', description: 'Gjeld til eiere og styremedlemmer' },
  { number: '2290', description: 'Annen langsiktig gjeld' },
  { number: '2380', description: 'Kortsiktig gjeld til kredittinstitusjoner' },
  { number: '2915', description: 'Kortsiktig gjeld til eiere og styremedlemmer' },
];

const STANDARD_INTEREST_ACCOUNTS: ReadonlyArray<{ number: string; description: string }> = [
  { number: '8150', description: 'Rentekostnad' },
  { number: '8159', description: 'Annen rentekostnad' },
  { number: '8130', description: 'Rentekostnad til foretak i samme konsern' },
];

const FORBIDDEN_LOAN_ACCOUNTS = new Set([
  '1500',
  '2400',
  '2500',
  '2600',
  '2700',
  '2710',
  '2740',
  '2770',
  '2780',
  '2800',
  '2900',
  '2910',
  '2930',
  '2940',
  '2950',
  '2960',
  '2970',
]);

export function defaultLiabilityAccountFor(loanType: LoanType): string {
  switch (loanType) {
    case 'banklan':
      return '2220';
    case 'aksjonaerlan':
      return '2255';
    case 'annet':
      return '2290';
  }
}

export function defaultRepaymentTypeFor(loanType: LoanType): RepaymentType {
  return loanType === 'aksjonaerlan' ? 'fleksibelt' : 'annuitet';
}

export function isFlexibleLoan(loan: Pick<CompanyLoan, 'repayment_type'>): boolean {
  return loan.repayment_type === 'fleksibelt';
}

export function loanTypeLabel(type: LoanType): string {
  switch (type) {
    case 'banklan':
      return 'Banklån';
    case 'aksjonaerlan':
      return 'Aksjonærlån';
    case 'annet':
      return 'Annet lån';
  }
}

export function repaymentTypeLabel(type: RepaymentType): string {
  switch (type) {
    case 'annuitet':
      return 'Annuitetslån';
    case 'serie':
      return 'Serielån';
    case 'avdragsfritt':
      return 'Avdragsfritt';
    case 'fleksibelt':
      return 'Fleksibelt lån';
  }
}

export function loanStatusLabel(status: LoanStatus): string {
  switch (status) {
    case 'aktiv':
      return 'Aktivt';
    case 'nedbetalt':
      return 'Nedbetalt';
    case 'avsluttet':
      return 'Avsluttet';
  }
}

export function loanStatusTone(status: LoanStatus): 'ok' | 'warn' | 'muted' {
  switch (status) {
    case 'nedbetalt':
      return 'ok';
    case 'aktiv':
      return 'warn';
    case 'avsluttet':
      return 'muted';
  }
}

export function loanEventTypeLabel(
  type: LoanEventType,
  settlementMode?: LoanInterestSettlement,
): string {
  switch (type) {
    case 'utbetaling':
      return 'Utbetaling';
    case 'utvidelse':
      return 'Utvidelse';
    case 'termin':
      return 'Termin';
    case 'ekstra_avdrag':
      return 'Ekstra avdrag';
    case 'renter':
      if (settlementMode === 'kapitalisert') return 'Renter (lagt til lån)';
      if (settlementMode === 'paalopt') return 'Påløpte renter (2960)';
      return 'Renter og gebyr';
  }
}

export function interestSettlementLabel(mode: LoanInterestSettlement): string {
  switch (mode) {
    case 'bank':
      return 'Betalt fra bank';
    case 'kapitalisert':
      return 'Lagt til lånet (øker gjelden)';
    case 'paalopt':
      return 'Påløpt, ikke betalt (konto 2960)';
  }
}

export function dividendKindLabel(kind: DividendKind): string {
  switch (kind) {
    case 'ordinaert':
      return 'Ordinært utbytte';
    case 'tilleggsutbytte':
      return 'Tilleggsutbytte';
    case 'ekstraordinaert':
      return 'Ekstraordinært utbytte';
  }
}

export function dividendStatusLabel(status: DividendStatus): string {
  switch (status) {
    case 'utkast':
      return 'Utkast';
    case 'avsatt':
      return 'Avsatt';
    case 'delvis_utbetalt':
      return 'Delvis utbetalt';
    case 'utbetalt':
      return 'Utbetalt';
    case 'reversert':
      return 'Reversert';
  }
}

export function dividendStatusTone(
  status: DividendStatus,
): 'ok' | 'warn' | 'muted' | 'danger' {
  switch (status) {
    case 'utbetalt':
      return 'ok';
    case 'avsatt':
    case 'delvis_utbetalt':
      return 'warn';
    case 'utkast':
      return 'muted';
    case 'reversert':
      return 'danger';
  }
}

/** Exact decimal > 0 check (up to 6 decimal places) without IEEE-754 floats. */
export function isPositiveDecimal(raw: string | null | undefined): boolean {
  if (!raw) return false;
  const parsed = parseNorwegianAmount(raw, {
    decimals: 6,
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
  });
  if (parsed === null || parsed.startsWith('-')) return false;
  return /[1-9]/.test(parsed);
}

/** Parse a non-negative 4-decimal percentage rate (e.g. "5,75" -> "5.7500"), normalizing -0 to 0.0000. */
export function normalizeInterestRate(raw: string, emptyAsZero = false): string | null {
  const trimmed = raw.trim();
  if (trimmed === '') return emptyAsZero ? '0.0000' : null;
  const parsed = parseNorwegianAmount(trimmed, {
    decimals: 4,
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
  });
  if (parsed === null) return null;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(parsed);
  if (!match) return null;
  const hasNonZero = /[1-9]/.test(match[2]) || /[1-9]/.test(match[3] ?? '');
  if (match[1] === '-' && hasNonZero) return null;
  if (!hasNonZero) return '0.0000';
  const whole = match[2].replace(/^0+(?=\d)/, '');
  const frac = (match[3] ?? '').padEnd(4, '0');
  return `${whole}.${frac}`;
}

export function formatInterestRate(rate: string): string {
  const parsed = parseNorwegianAmount(rate, {
    decimals: 4,
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
  });
  const numeric = Number(parsed ?? rate);
  if (!Number.isFinite(numeric)) return `${rate} %`;
  const normalized = numeric === 0 ? 0 : numeric;
  return `${normalized.toLocaleString('nb-NO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  })} %`;
}

/** Format a decimal interest rate for text input editing with Norwegian decimal comma (normalizing -0). */
export function formatRateForInput(rate: string): string {
  const cleaned = rate.trim().replace(',', '.');
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (!match) return rate.replace('.', ',');
  const hasNonZero = /[1-9]/.test(match[2]) || /[1-9]/.test(match[3] ?? '');
  const sign = match[1] === '-' && hasNonZero ? '-' : '';
  const whole = match[2].replace(/^0+(?=\d)/, '');
  const fracTrimmed = (match[3] ?? '').replace(/0+$/, '');
  const fracPadded = fracTrimmed.length < 2 ? fracTrimmed.padEnd(2, '0') : fracTrimmed;
  return `${sign}${whole},${fracPadded}`;
}

/** Add one calendar month to an ISO YYYY-MM-DD date in UTC (clamping end-of-month safely). */
export function addMonthIso(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso.trim());
  const now = new Date();
  const y = match ? Number(match[1]) : now.getUTCFullYear();
  const m = match ? Number(match[2]) : now.getUTCMonth() + 1;
  const d = match ? Number(match[3]) : now.getUTCDate();
  const nextMonth = m === 12 ? 1 : m + 1;
  const nextYear = m === 12 ? y + 1 : y;
  const maxDay = new Date(Date.UTC(nextYear, nextMonth, 0)).getUTCDate();
  const day = Math.min(d, maxDay);
  return `${nextYear}-${String(nextMonth).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
}

/**
 * Build selectable liability account options for the loan form, placing the
 * recommended NS 4102 accounts first and noting those auto-created on first use.
 */
export function eligibleLoanAccounts(accounts: LedgerAccount[]): LiabilityAccountOption[] {
  const activeLiability = new Map<string, LedgerAccount>();
  for (const acc of accounts) {
    if (acc.is_active && acc.account_type === 'gjeld' && !FORBIDDEN_LOAN_ACCOUNTS.has(acc.number)) {
      activeLiability.set(acc.number, acc);
    }
  }

  const options: LiabilityAccountOption[] = [];
  const seen = new Set<string>();
  for (const std of STANDARD_LOAN_ACCOUNTS) {
    const existing = activeLiability.get(std.number);
    options.push({
      number: std.number,
      description: existing ? existing.description : std.description,
      autoCreate: existing === undefined,
    });
    seen.add(std.number);
  }

  const custom = [...activeLiability.values()]
    .filter((acc) => !seen.has(acc.number))
    .sort((a, b) => a.number.localeCompare(b.number));
  for (const acc of custom) {
    options.push({
      number: acc.number,
      description: acc.description,
      autoCreate: false,
    });
  }
  return options;
}

/**
 * Build selectable interest expense accounts (81xx financial cost accounts),
 * placing standard accounts (8150, 8159, 8130) first.
 */
export function eligibleInterestAccounts(accounts: LedgerAccount[]): InterestAccountOption[] {
  const activeInterest = new Map<string, LedgerAccount>();
  for (const acc of accounts) {
    if (acc.is_active && acc.account_type === 'kostnad' && acc.number.startsWith('81')) {
      activeInterest.set(acc.number, acc);
    }
  }

  const options: InterestAccountOption[] = [];
  const seen = new Set<string>();
  for (const std of STANDARD_INTEREST_ACCOUNTS) {
    const existing = activeInterest.get(std.number);
    options.push({
      number: std.number,
      description: existing ? existing.description : std.description,
      autoCreate: existing === undefined,
    });
    seen.add(std.number);
  }

  const custom = [...activeInterest.values()]
    .filter((acc) => !seen.has(acc.number))
    .sort((a, b) => a.number.localeCompare(b.number));
  for (const acc of custom) {
    options.push({
      number: acc.number,
      description: acc.description,
      autoCreate: false,
    });
  }
  return options;
}

/** Link to a posted LAAN journal voucher on /bilag/. */
export function loanVoucherUrl(isoDate: string, voucherNo: string): string {
  const year = isoDate.slice(0, 4);
  const query = new URLSearchParams({
    aar: year,
    journal: 'LAAN',
    sok: voucherNo,
  });
  return `/bilag/?${query.toString()}`;
}

export function activeLoanEvents(loan: Pick<CompanyLoan, 'events'>): LoanEvent[] {
  return loan.events.filter((ev) => !ev.reversed);
}

export function hasActiveLoanEvents(
  loan: Pick<CompanyLoan, 'events' | 'drawdown_transaction_id'>,
): boolean {
  return loan.drawdown_transaction_id !== null || activeLoanEvents(loan).length > 0;
}

export function canEditLoan(loan: Pick<CompanyLoan, 'status'>): boolean {
  return loan.status !== 'avsluttet';
}

export function canEditLoanAccount(
  loan: Pick<CompanyLoan, 'events' | 'drawdown_transaction_id'>,
): boolean {
  return !hasActiveLoanEvents(loan);
}

export function canEditLoanPrincipal(loan: Pick<CompanyLoan, 'drawdown_booked'>): boolean {
  return !loan.drawdown_booked;
}

export function canBookDrawdown(
  loan: Pick<CompanyLoan, 'drawdown_booked' | 'status' | 'principal_amount'>,
): boolean {
  return !loan.drawdown_booked && loan.status !== 'avsluttet' && isPositiveDecimal(loan.principal_amount);
}

export function canBookExpansion(loan: Pick<CompanyLoan, 'status'>): boolean {
  return loan.status !== 'avsluttet';
}

export function canBookInterest(loan: Pick<CompanyLoan, 'status'>): boolean {
  return loan.status !== 'avsluttet';
}

export function canShowSchedule(loan: Pick<CompanyLoan, 'repayment_type'>): boolean {
  return loan.repayment_type !== 'fleksibelt';
}

export function canBookInstalment(
  loan: Pick<CompanyLoan, 'status' | 'remaining_principal'>,
): boolean {
  return loan.status !== 'avsluttet' && isPositiveDecimal(loan.remaining_principal);
}

export function defaultProvisionDate(
  decision: Pick<DividendDecision, 'kind' | 'fiscal_year' | 'decision_date'>,
): string {
  return decision.kind === 'ordinaert' ? `${decision.fiscal_year}-12-31` : decision.decision_date;
}

export function canDeleteDividend(
  decision: Pick<DividendDecision, 'status' | 'provision_transaction_id' | 'payouts'>,
): boolean {
  return (
    decision.status === 'utkast' &&
    decision.provision_transaction_id === null &&
    decision.payouts.length === 0
  );
}

export function canReverseDividendProvision(
  decision: Pick<DividendDecision, 'provision_transaction_id' | 'provision_reversal_id' | 'payouts'>,
): boolean {
  if (decision.provision_transaction_id === null || decision.provision_reversal_id !== null) {
    return false;
  }
  return decision.payouts.every((p) => p.reversed);
}

export function initialTabFromHash(hash: string): 'laan' | 'utbytte' {
  return hash.replace(/^#/, '').toLowerCase() === 'utbytte' ? 'utbytte' : 'laan';
}

export type ValidationResult<T> = { ok: true; value: T } | { ok: false; error: string };

function parseStrictInt(raw: string): number | null {
  const cleaned = raw.trim();
  if (!/^\d+$/.test(cleaned)) return null;
  const n = Number(cleaned);
  return Number.isSafeInteger(n) ? n : null;
}

/** Validate a positive NOK amount in exact integer øre (rejects negative, zero, NaN, and normalizes -0). */
export function validatePositiveAmountInput(
  raw: string,
  errorMessage?: string,
): ValidationResult<string> {
  const ore = parseDecimalToOreBigInt(raw, { emptyAsZero: false });
  if (ore === null || ore <= 0n) {
    return {
      ok: false,
      error: errorMessage ?? t('Oppgi et gyldig beløp større enn null.', 'Enter a valid amount greater than zero.'),
    };
  }
  return { ok: true, value: formatOreBigInt(ore) };
}

export interface ValidatedLoanForm {
  name: string;
  lenderName: string;
  principal: string;
  rate: string;
  fee: string;
  termMonths: number | null;
}

/** Validate loan create/edit numeric & text fields with exact integer øre (zero float comparisons). */
export function validateLoanFormInput(input: {
  name: string;
  lenderName: string;
  repaymentType: RepaymentType;
  principalRaw: string;
  principalEditable: boolean;
  existingPrincipal?: string;
  rateRaw: string;
  feeRaw: string;
  monthsRaw: string;
  startDate: string;
  firstPaymentDate: string;
  requireDates?: boolean;
}): ValidationResult<ValidatedLoanForm> {
  const name = input.name.trim();
  const lenderName = input.lenderName.trim();
  if (!name || !lenderName) {
    return {
      ok: false,
      error: t('Oppgi både lånenavn og långiver.', 'Enter both loan name and lender.'),
    };
  }

  const isFlex = input.repaymentType === 'fleksibelt';
  let principal: string;
  if (!input.principalEditable) {
    principal = input.existingPrincipal ?? '0.00';
  } else {
    const trimmedPrincipal = input.principalRaw.trim();
    const principalOre =
      trimmedPrincipal === '' && isFlex
        ? 0n
        : parseDecimalToOreBigInt(trimmedPrincipal, { emptyAsZero: false });
    if (principalOre === null || (isFlex ? principalOre < 0n : principalOre <= 0n)) {
      return {
        ok: false,
        error: isFlex
          ? t('Oppgi en gyldig hovedstol (0 eller høyere).', 'Enter a valid principal (0 or higher).')
          : t('Oppgi en gyldig hovedstol større enn null.', 'Enter a valid principal greater than zero.'),
      };
    }
    principal = formatOreBigInt(principalOre);
  }

  const rate = normalizeInterestRate(input.rateRaw, isFlex);
  if (rate === null) {
    return {
      ok: false,
      error: t(
        'Oppgi en gyldig nominell årsrente (for eksempel 5,75).',
        'Enter a valid nominal annual interest rate (for example 5.75).',
      ),
    };
  }

  let fee = '0.00';
  if (!isFlex) {
    const feeOre = parseDecimalToOreBigInt(input.feeRaw, { emptyAsZero: true });
    if (feeOre === null || feeOre < 0n) {
      return {
        ok: false,
        error: t('Oppgi et gyldig termingebyr (0 eller høyere).', 'Enter a valid monthly fee (0 or higher).'),
      };
    }
    fee = formatOreBigInt(feeOre);
  }

  let termMonths: number | null = null;
  if (!isFlex) {
    const parsedMonths = parseStrictInt(input.monthsRaw);
    if (parsedMonths === null || parsedMonths < 1 || parsedMonths > 600) {
      return {
        ok: false,
        error: t('Løpetiden må være mellom 1 og 600 måneder.', 'Term must be between 1 and 600 months.'),
      };
    }
    termMonths = parsedMonths;
  }

  if (input.requireDates && (!input.startDate || (!isFlex && !input.firstPaymentDate))) {
    return {
      ok: false,
      error: isFlex
        ? t('Oppgi startdato.', 'Enter a start date.')
        : t('Oppgi både startdato og første forfallsdato.', 'Enter both start date and first due date.'),
    };
  }

  return { ok: true, value: { name, lenderName, principal, rate, fee, termMonths } };
}

/** Validate loan instalment inputs in exact BigInt øre, rejecting any negative component. */
export function validateLoanInstalmentInput(input: {
  principalRaw: string;
  interestRaw: string;
  feeRaw: string;
}): ValidationResult<{ principal: string; interest: string; fee: string }> {
  const principalOre = parseDecimalToOreBigInt(input.principalRaw, { emptyAsZero: true });
  const interestOre = parseDecimalToOreBigInt(input.interestRaw, { emptyAsZero: true });
  const feeOre = parseDecimalToOreBigInt(input.feeRaw, { emptyAsZero: true });
  if (principalOre === null || interestOre === null || feeOre === null) {
    return {
      ok: false,
      error: t(
        'Sjekk at avdrag, renter og gebyr er gyldige beløp med maks to desimaler.',
        'Check that principal, interest, and fee are valid amounts with at most two decimals.',
      ),
    };
  }
  if (principalOre < 0n || interestOre < 0n || feeOre < 0n) {
    return {
      ok: false,
      error: t(
        'Avdrag, renter og gebyr kan ikke være negative.',
        'Principal, interest, and fee cannot be negative.',
      ),
    };
  }
  if (principalOre + interestOre + feeOre <= 0n) {
    return { ok: false, error: t('Oppgi et beløp større enn null.', 'Enter an amount greater than zero.') };
  }
  return {
    ok: true,
    value: {
      principal: formatOreBigInt(principalOre),
      interest: formatOreBigInt(interestOre),
      fee: formatOreBigInt(feeOre),
    },
  };
}

/** Validate loan interest/fee inputs in exact BigInt øre, rejecting any negative component. */
export function validateLoanInterestInput(input: {
  mode: LoanInterestSettlement;
  interestRaw: string;
  feeRaw: string;
}): ValidationResult<{ interest: string; fee: string }> {
  const interestOre = parseDecimalToOreBigInt(input.interestRaw, { emptyAsZero: true });
  const feeOre =
    input.mode === 'paalopt' ? 0n : parseDecimalToOreBigInt(input.feeRaw, { emptyAsZero: true });
  if (interestOre === null || feeOre === null) {
    return {
      ok: false,
      error: t(
        'Sjekk at renter og gebyr er gyldige beløp med maks to desimaler.',
        'Check that interest and fee are valid amounts with at most two decimals.',
      ),
    };
  }
  if (interestOre < 0n || feeOre < 0n) {
    return {
      ok: false,
      error: t('Renter og gebyr kan ikke være negative.', 'Interest and fee cannot be negative.'),
    };
  }
  if (interestOre + feeOre <= 0n) {
    return {
      ok: false,
      error: t('Oppgi renter eller gebyr større enn null.', 'Enter interest or fee greater than zero.'),
    };
  }
  return {
    ok: true,
    value: { interest: formatOreBigInt(interestOre), fee: formatOreBigInt(feeOre) },
  };
}

/** Validate AS dividend resolution form inputs (strict integer year + positive exact øre amount). */
export function validateDividendFormInput(input: {
  yearRaw: string;
  amountRaw: string;
}): ValidationResult<{ fiscalYear: number; totalAmount: string }> {
  const fiscalYear = parseStrictInt(input.yearRaw);
  if (fiscalYear === null || fiscalYear < 2000 || fiscalYear > 2100) {
    return { ok: false, error: t('Oppgi et gyldig regnskapsår.', 'Enter a valid fiscal year.') };
  }
  const amount = validatePositiveAmountInput(
    input.amountRaw,
    t('Oppgi et gyldig utbyttebeløp større enn null.', 'Enter a valid dividend amount greater than zero.'),
  );
  if (!amount.ok) return amount;
  return { ok: true, value: { fiscalYear, totalAmount: amount.value } };
}

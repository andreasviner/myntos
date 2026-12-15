/**
 * Pure presentation and eligibility helpers for loans and AS dividends (/laan/).
 *
 * Kept free of DOM and network access so labels, account defaults, voucher URLs,
 * and state transitions can be unit-tested directly with Vitest.
 */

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

export function formatInterestRate(rate: string): string {
  const numeric = Number(rate);
  if (!Number.isFinite(numeric)) return `${rate} %`;
  return `${numeric.toLocaleString('nb-NO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  })} %`;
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

export function canDeleteLoan(
  loan: Pick<CompanyLoan, 'events' | 'drawdown_transaction_id'>,
): boolean {
  return !hasActiveLoanEvents(loan);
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
  return !loan.drawdown_booked && loan.status !== 'avsluttet' && Number(loan.principal_amount) > 0;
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
  return loan.status !== 'avsluttet' && Number(loan.remaining_principal) > 0;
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

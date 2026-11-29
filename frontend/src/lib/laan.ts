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
  LoanEventType,
  LoanStatus,
  LoanType,
  RepaymentType,
} from './api';

export interface LiabilityAccountOption {
  number: string;
  description: string;
  autoCreate: boolean;
}

const STANDARD_LOAN_ACCOUNTS: ReadonlyArray<{ number: string; description: string }> = [
  { number: '2220', description: 'Gjeld til kredittinstitusjoner' },
  { number: '2240', description: 'Pantelån' },
  { number: '2255', description: 'Gjeld til eiere og styremedlemmer' },
  { number: '2290', description: 'Annen langsiktig gjeld' },
  { number: '2380', description: 'Kortsiktig gjeld til kredittinstitusjoner' },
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

export function loanEventTypeLabel(type: LoanEventType): string {
  switch (type) {
    case 'utbetaling':
      return 'Utbetaling';
    case 'termin':
      return 'Termin';
    case 'ekstra_avdrag':
      return 'Ekstra avdrag';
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

export function canDeleteLoan(loan: Pick<CompanyLoan, 'events' | 'drawdown_transaction_id'>): boolean {
  return loan.events.length === 0 && loan.drawdown_transaction_id === null;
}

export function canBookDrawdown(loan: Pick<CompanyLoan, 'drawdown_booked' | 'status'>): boolean {
  return !loan.drawdown_booked && loan.status !== 'avsluttet';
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

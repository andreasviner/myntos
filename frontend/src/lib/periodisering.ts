/**
 * Pure presentation and selection helpers for accruals (periodisering).
 *
 * Kept free of DOM and network calls so labels, account filtering, voucher
 * links and action eligibility rules can be unit-tested directly with Vitest.
 */

import { normaliseAmount, parseOreBigInt } from './amount';
import type {
  AccrualKind,
  AccrualPreviewPayload,
  AccrualSchedule,
  AccrualStatus,
  InstallmentStatus,
  LedgerAccount,
} from './api';

const MONTH_NAMES = [
  'Januar',
  'Februar',
  'Mars',
  'April',
  'Mai',
  'Juni',
  'Juli',
  'August',
  'September',
  'Oktober',
  'November',
  'Desember',
] as const;

// Accounts with dedicated bank, sub-ledger, VAT or closing rules that must not
// be offered as deferral balance accounts in the form.
const FORBIDDEN_BALANCE_ACCOUNTS = new Set([
  '1900',
  '1920',
  '1500',
  '2400',
  '2700',
  '2710',
  '2740',
  '8300',
  '8800',
  '8960',
  '8990',
]);

const FORBIDDEN_RESULT_ACCOUNTS = new Set(['2700', '2710', '8300', '8800', '8960', '8990']);

const DEFAULT_ACCOUNTS: Record<
  AccrualKind,
  Array<{ number: string; description: string }>
> = {
  forskuddsbetalt_kostnad: [{ number: '1700', description: 'Forskuddsbetalte kostnader' }],
  forskuddsfakturert_inntekt: [
    { number: '2970', description: 'Uopptjent inntekt' },
    { number: '2900', description: 'Forskudd fra kunder' },
  ],
};

export interface BalanceAccountOption {
  number: string;
  description: string;
  autoCreate: boolean;
}

export function accrualKindLabel(kind: AccrualKind): string {
  return kind === 'forskuddsbetalt_kostnad'
    ? 'Forskuddsbetalt kostnad'
    : 'Forskuddsfakturert inntekt';
}

export function accrualStatusLabel(status: AccrualStatus): string {
  switch (status) {
    case 'aktiv':
      return 'Aktiv';
    case 'fullfort':
      return 'Fullført';
    case 'avbrutt':
      return 'Avbrutt';
    case 'reversert':
      return 'Reversert';
  }
}

export function accrualStatusTone(
  status: AccrualStatus,
): 'ok' | 'warn' | 'muted' | 'danger' {
  switch (status) {
    case 'fullfort':
      return 'ok';
    case 'aktiv':
      return 'warn';
    case 'avbrutt':
      return 'muted';
    case 'reversert':
      return 'danger';
  }
}

export function installmentStatusLabel(status: InstallmentStatus): string {
  switch (status) {
    case 'planlagt':
      return 'Planlagt';
    case 'bokfort':
      return 'Bokført';
    case 'avbrutt':
      return 'Avbrutt';
    case 'reversert':
      return 'Reversert';
  }
}

export function formatPeriodMonth(year: number, month: number): string {
  const name = MONTH_NAMES[month - 1];
  return name ? `${name} ${year}` : `${year}-${String(month).padStart(2, '0')}`;
}

export function currentYearMonth(isoDate: string): string {
  return isoDate.slice(0, 7);
}

export function defaultBalanceAccountFor(kind: AccrualKind): string {
  return kind === 'forskuddsbetalt_kostnad' ? '1700' : '2970';
}

/**
 * Filter active result accounts matching the accrual kind (cost or revenue),
 * excluding statutory year-end closing and VAT accounts.
 */
export function eligibleResultAccounts(
  accounts: LedgerAccount[],
  kind: AccrualKind,
): LedgerAccount[] {
  const wantedType = kind === 'forskuddsbetalt_kostnad' ? 'kostnad' : 'inntekt';
  return accounts
    .filter(
      (account) =>
        account.is_active &&
        account.account_type === wantedType &&
        !FORBIDDEN_RESULT_ACCOUNTS.has(account.number),
    )
    .sort((a, b) => a.number.localeCompare(b.number));
}

/**
 * Build balance-account choices for an accrual kind, putting the recommended
 * deferral accounts first and marking any seeded default not yet in the chart
 * so the UI can note it will be created automatically.
 */
export function eligibleBalanceAccounts(
  accounts: LedgerAccount[],
  kind: AccrualKind,
): BalanceAccountOption[] {
  const wantedType = kind === 'forskuddsbetalt_kostnad' ? 'eiendel' : 'gjeld';
  const activeByNumber = new Map<string, LedgerAccount>();
  for (const account of accounts) {
    if (
      account.is_active &&
      account.account_type === wantedType &&
      !FORBIDDEN_BALANCE_ACCOUNTS.has(account.number)
    ) {
      activeByNumber.set(account.number, account);
    }
  }

  const options: BalanceAccountOption[] = [];
  const seen = new Set<string>();

  for (const preferred of DEFAULT_ACCOUNTS[kind]) {
    const existing = activeByNumber.get(preferred.number);
    options.push({
      number: preferred.number,
      description: existing ? existing.description : preferred.description,
      autoCreate: existing === undefined,
    });
    seen.add(preferred.number);
  }

  const rest = [...activeByNumber.values()]
    .filter((account) => !seen.has(account.number))
    .sort((a, b) => a.number.localeCompare(b.number));
  for (const account of rest) {
    options.push({
      number: account.number,
      description: account.description,
      autoCreate: false,
    });
  }
  return options;
}

/** Link to a posted accrual voucher on the /bilag/ ledger view. */
export function voucherUrl(year: number, voucherNo: string): string {
  const query = new URLSearchParams({
    aar: String(year),
    journal: 'PERIOD',
    sok: voucherNo,
  });
  return `/bilag/?${query.toString()}`;
}

export function canCancelSchedule(schedule: Pick<AccrualSchedule, 'remaining_count'>): boolean {
  return schedule.remaining_count > 0;
}

export interface AccrualDraftInput {
  kind: AccrualKind;
  description: string;
  amountRaw: string;
  resultAccount: string;
  balanceAccount: string;
  startMonth: string;
  monthsRaw: string;
  reclassify: boolean;
  reclassificationDate: string;
  sourceTransactionRaw: string;
  partyIdRaw: string;
  dimensionValueIds: number[];
  note: string;
}

export type AccrualDraftResult =
  | { ok: true; payload: AccrualPreviewPayload }
  | { ok: false; error: string };

/** Validate accrual form fields using exact integer øre and build the API payload. */
export function buildAccrualPreviewPayload(input: AccrualDraftInput): AccrualDraftResult {
  const description = input.description.trim();
  if (!description) {
    return { ok: false, error: 'Skriv en beskrivelse for periodiseringen.' };
  }
  const amount = normaliseAmount(input.amountRaw);
  if (amount === null || parseOreBigInt(amount) <= 0n) {
    return {
      ok: false,
      error: 'Oppgi et gyldig nettobeløp større enn null (for eksempel 12 000,00).',
    };
  }
  const startMonth = input.startMonth.trim();
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(startMonth)) {
    return { ok: false, error: 'Velg startmåned (ÅÅÅÅ-MM).' };
  }
  const monthsRaw = input.monthsRaw.trim();
  const months = /^\d+$/.test(monthsRaw) ? Number.parseInt(monthsRaw, 10) : Number.NaN;
  if (!Number.isInteger(months) || months < 2 || months > 60) {
    return { ok: false, error: 'Antall måneder må være mellom 2 og 60.' };
  }
  if (!input.resultAccount) {
    return { ok: false, error: 'Velg en resultatkonto.' };
  }
  const rawSource = input.sourceTransactionRaw.trim();
  let sourceId: number | null = null;
  if (rawSource) {
    const parsed = /^\d+$/.test(rawSource) ? Number.parseInt(rawSource, 10) : Number.NaN;
    if (!Number.isSafeInteger(parsed) || parsed <= 0) {
      return { ok: false, error: 'Kildebilag-ID må være et positivt heltall.' };
    }
    sourceId = parsed;
  }
  const rawParty = input.partyIdRaw.trim();
  const partyId = /^\d+$/.test(rawParty) ? Number.parseInt(rawParty, 10) : null;
  return {
    ok: true,
    payload: {
      kind: input.kind,
      description,
      total_amount: amount,
      result_account_number: input.resultAccount,
      balance_account_number: input.balanceAccount || null,
      start_month: startMonth,
      months,
      for_omklassifisering: input.reclassify,
      reclassification_date:
        input.reclassify && input.reclassificationDate ? input.reclassificationDate : null,
      source_transaction_id: sourceId,
      party_id: partyId !== null && partyId > 0 ? partyId : null,
      dimension_value_ids: input.dimensionValueIds,
      note: input.note.trim() || null,
    },
  };
}

export function canReverseSchedule(
  schedule: Pick<
    AccrualSchedule,
    'posted_count' | 'reclassification_transaction_id' | 'reclassification_reversal_transaction_id'
  >,
): boolean {
  const hasActiveReclass =
    schedule.reclassification_transaction_id !== null &&
    schedule.reclassification_reversal_transaction_id === null;
  return schedule.posted_count > 0 || hasActiveReclass;
}

/**
 * Shared display labels, invoice-eligibility checks, and formatting helpers for
 * Norwegian bank accounts (1920), brokerage accounts (1960+, e.g. Nordnet),
 * foreign bank accounts (1960+), and other deposit/client accounts.
 */

import type { BankAccount, BankAccountKind } from './api';
import { formatIban, kontonummer } from './format';

export const BANK_ACCOUNT_KIND_LABELS: Record<BankAccountKind, string> = {
  norsk_bank: 'Norsk bankkonto',
  aksjemegler: 'Aksjemegler / investeringskonto',
  utenlandsk_bank: 'Utenlandsk bankkonto',
  annet: 'Annen innskuddskonto',
};

export const BANK_ACCOUNT_KIND_SHORT: Record<BankAccountKind, string> = {
  norsk_bank: 'Norsk bank',
  aksjemegler: 'Meglerkonto',
  utenlandsk_bank: 'Utenlandsk bank',
  annet: 'Innskuddskonto',
};

export const COMMON_BANK_CURRENCIES: readonly string[] = [
  'NOK',
  'EUR',
  'USD',
  'SEK',
  'DKK',
  'GBP',
  'CHF',
  'CAD',
  'AUD',
  'JPY',
  'PLN',
];

/** NS 4102 credit card liability account: never a bank/deposit or invoice account. */
export const CREDIT_CARD_LIABILITY_ACCOUNT = '2385';

/** True when `ledgerAccountNumber` is the credit-card liability account (`2385`). */
export function isCreditCardLiabilityAccount(
  ledgerAccountNumber: string | null | undefined,
): boolean {
  return ledgerAccountNumber?.trim() === CREDIT_CARD_LIABILITY_ACCOUNT;
}

export function bankAccountKindOf(account: Pick<BankAccount, 'account_kind'>): BankAccountKind {
  return account.account_kind ?? 'norsk_bank';
}

export function isInvoiceEligibleBankAccount(
  account: Pick<BankAccount, 'account_kind' | 'iban'> & {
    ledger_account_number?: string | null;
  },
): boolean {
  if (isCreditCardLiabilityAccount(account.ledger_account_number)) return false;
  const kind = bankAccountKindOf(account);
  if (kind === 'norsk_bank') return true;
  if (kind === 'utenlandsk_bank') return Boolean(account.iban && account.iban.trim() !== '');
  return false;
}

export function invoiceEligibleBankAccounts(accounts: readonly BankAccount[]): BankAccount[] {
  return accounts.filter(isInvoiceEligibleBankAccount);
}

/** Format a Norwegian 11-digit account, an IBAN, or a brokerage/depot reference cleanly. */
export function formatAccountReference(
  account: string,
  kind: BankAccountKind = 'norsk_bank',
): string {
  const cleaned = account.trim();
  if (kind === 'norsk_bank' || /^\d{11}$/.test(cleaned.replace(/[\s.-]/g, ''))) {
    return kontonummer(cleaned);
  }
  if (/^[A-Za-z]{2}\d{2}[A-Za-z0-9]{11,30}$/.test(cleaned.replace(/\s+/g, ''))) {
    return formatIban(cleaned);
  }
  return cleaned;
}

export function effectiveLedgerAccountNumber(
  account: Pick<BankAccount, 'ledger_account_number'>,
): string {
  return account.ledger_account_number?.trim() || '1920';
}

/**
 * Best human-readable name for a company bank account: the owner's custom
 * label first (e.g. «Hoved konto»), falling back to the PSD2 bank-synced name
 * (e.g. «Firmak», «Sponset») when no custom label is set.
 */
export function bankAccountDisplayName(
  account: Pick<BankAccount, 'label' | 'bank_name'> | null | undefined,
): string | null {
  if (!account) return null;
  const custom = account.label?.trim();
  if (custom) return custom;
  const synced = account.bank_name?.trim();
  return synced || null;
}

function normaliseAccountKey(raw: string | null | undefined): string {
  if (!raw) return '';
  return raw.replace(/[\s.-]+/g, '').toUpperCase();
}

/** Resolve the company BankAccount referenced by an invoice or draft. */
export function resolveInvoiceBankAccount(
  saved: { bank_account_id?: number | null; seller_bank_account: string | null },
  accounts: readonly BankAccount[],
): BankAccount | undefined {
  if (saved.bank_account_id !== null && saved.bank_account_id !== undefined) {
    const byId = accounts.find((a) => a.id === saved.bank_account_id);
    if (byId) return byId;
  }
  if (!saved.seller_bank_account) return undefined;
  const targetKey = normaliseAccountKey(saved.seller_bank_account);
  if (!targetKey) return undefined;
  return accounts.find(
    (a) =>
      normaliseAccountKey(a.account) === targetKey ||
      (a.iban ? normaliseAccountKey(a.iban) === targetKey : false),
  );
}

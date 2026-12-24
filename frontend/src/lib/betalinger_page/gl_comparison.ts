/**
 * Pure shared-ledger grouping helpers for bank-account-to-GL reconciliation.
 *
 * When two or more physical bank accounts (for example Driftskonto and
 * Sparekonto) share one GL account (such as 1920), the general ledger holds
 * their combined balance. Grouping them here lets the UI display «Samlet under
 * 1920» on each row plus a single combined summary comparing total bank balance
 * against the shared GL balance using exact BigInt øre arithmetic.
 */

import type { BalanceCheckStatus, BankAccountBalanceComparison } from '../api_bank_payments';
import { kontonummer, kroner } from '../format';
import { t } from '../i18n';
import { parseNorwegianAmount } from '../number_parse';

export interface SharedLedgerAccountGroup {
  ledgerAccountNumber: string;
  ledgerAccountDescription: string | null;
  accounts: BankAccountBalanceComparison[];
  glBalance: string;
  combinedBankBalance: string | null;
  combinedDifference: string | null;
  missingStatementCount: number;
  status: BalanceCheckStatus;
}

function toBigIntOre(raw: string): bigint {
  const parsed = parseNorwegianAmount(raw, { decimals: 2, emptyAsZero: false });
  if (parsed === null) return 0n;
  const negative = parsed.startsWith('-');
  const unsigned = negative ? parsed.slice(1) : parsed;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const cents = fracPart.padEnd(2, '0').slice(0, 2);
  const ore = BigInt(wholePart || '0') * 100n + BigInt(cents);
  return negative ? -ore : ore;
}

function fromBigIntOre(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const cents = (abs % 100n).toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole.toString()}.${cents}`;
}

/**
 * Group bank accounts that share the same GL account number (2+ accounts).
 * Preserves exact øre arithmetic and respects backend-computed combined fields
 * when present while gracefully computing them from individual rows otherwise.
 */
export function groupSharedLedgerAccounts(
  rows: readonly BankAccountBalanceComparison[],
): SharedLedgerAccountGroup[] {
  const byGl = new Map<string, BankAccountBalanceComparison[]>();
  for (const row of rows) {
    const existing = byGl.get(row.ledger_account_number);
    if (existing) {
      existing.push(row);
    } else {
      byGl.set(row.ledger_account_number, [row]);
    }
  }

  const groups: SharedLedgerAccountGroup[] = [];
  for (const [ledgerAccountNumber, accounts] of byGl) {
    if (accounts.length < 2) continue;
    const withStmt = accounts.filter((r) => r.statement_closing_balance !== null);
    const missingStatementCount = accounts.length - withStmt.length;
    const first = accounts[0]!;
    const latest =
      withStmt.length > 0
        ? withStmt.reduce((a, b) => (b.as_of > a.as_of ? b : a))
        : first;
    const glBalance = latest.gl_balance;

    if (withStmt.length === 0) {
      groups.push({
        ledgerAccountNumber,
        ledgerAccountDescription: first.ledger_account_description,
        accounts,
        glBalance,
        combinedBankBalance: null,
        combinedDifference: null,
        missingStatementCount,
        status: 'mangler_utskrift',
      });
      continue;
    }

    const serverCombinedBank = withStmt.find(
      (r) => r.combined_bank_balance !== null && r.combined_bank_balance !== undefined,
    )?.combined_bank_balance;
    const serverCombinedDiff = withStmt.find(
      (r) => r.combined_difference !== null && r.combined_difference !== undefined,
    )?.combined_difference;

    let combinedBankOre = 0n;
    for (const r of withStmt) {
      combinedBankOre += toBigIntOre(r.statement_closing_balance!);
    }
    const combinedBankBalance = serverCombinedBank ?? fromBigIntOre(combinedBankOre);
    const diffOre = toBigIntOre(glBalance) - toBigIntOre(combinedBankBalance);
    const combinedDifference = serverCombinedDiff ?? fromBigIntOre(diffOre);
    const status: BalanceCheckStatus =
      toBigIntOre(combinedDifference) === 0n ? 'avstemt' : 'avvik';

    groups.push({
      ledgerAccountNumber,
      ledgerAccountDescription: first.ledger_account_description,
      accounts,
      glBalance,
      combinedBankBalance,
      combinedDifference,
      missingStatementCount,
      status,
    });
  }

  return groups;
}

/** Human-readable account display name (label or formatted 11-digit account number). */
export function bankAccountDisplayName(
  row: Pick<BankAccountBalanceComparison, 'account' | 'label'>,
): string {
  return row.label && row.label.trim() !== '' ? row.label.trim() : kontonummer(row.account);
}

/**
 * Format a concise summary sentence for one shared-ledger bank account group.
 */
export function formatSharedLedgerSummary(group: SharedLedgerAccountGroup): string {
  const names = group.accounts.map(bankAccountDisplayName);
  const joiner = t(' og ', ' and ');
  const list =
    names.length <= 2
      ? names.join(joiner)
      : `${names.slice(0, -1).join(', ')}${joiner}${names[names.length - 1]}`;

  if (group.combinedBankBalance === null || group.combinedDifference === null) {
    return t(
      `${list} føres på samme hovedbokskonto (${group.ledgerAccountNumber}). Importer kontoutskrift for å sammenligne samlet banksaldo mot hovedboken (${kroner(group.glBalance)}).`,
      `${list} share general ledger account ${group.ledgerAccountNumber}. Import a bank statement to compare the combined bank balance against the general ledger (${kroner(group.glBalance)}).`,
    );
  }

  const missingPart =
    group.missingStatementCount > 0
      ? t(
          ` (${group.missingStatementCount} mangler kontoutskrift)`,
          ` (${group.missingStatementCount} missing statement)`,
        )
      : '';

  return t(
    `${list} føres på samme hovedbokskonto (${group.ledgerAccountNumber})${missingPart}. Samlet banksaldo: ${kroner(group.combinedBankBalance)} · Hovedboksaldo: ${kroner(group.glBalance)} · Differanse: ${kroner(group.combinedDifference)}.`,
    `${list} share general ledger account ${group.ledgerAccountNumber}${missingPart}. Combined bank balance: ${kroner(group.combinedBankBalance)} · GL balance: ${kroner(group.glBalance)} · Difference: ${kroner(group.combinedDifference)}.`,
  );
}

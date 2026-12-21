import type { BankLine } from './bank';
import { json } from './core';
import type { KiLevel } from './ki';

export interface InternalTransferSuggestion {
  from_line_id: number;
  to_line_id: number;
  paired_line_id: number;
  from_bank_account_id: number;
  from_account: string;
  from_account_label: string | null;
  from_ledger_account: string;
  to_bank_account_id: number;
  to_account: string;
  to_account_label: string | null;
  to_ledger_account: string;
  same_ledger_account: boolean;
  booking_date: string;
  paired_booking_date: string;
  amount: string;
  score: number;
  confidence: 'sterk' | 'mulig';
  reasons: string[];
}

export interface ReconciledTransferPair {
  paired_line_id: number;
  other_bank_account_id: number;
  other_account: string;
  other_account_label: string | null;
  other_ledger_account: string;
  same_ledger_account: boolean;
}

export type SmartBankSuggestionKind = 'bankgebyr' | 'renteinntekt' | 'rentekostnad';

export interface SmartBankSuggestion {
  kind: SmartBankSuggestionKind;
  type_code: string;
  type_label: string;
  tax_code: string;
  description: string;
  reason: string;
  no_receipt_required: boolean;
}

export interface BankRefundHint {
  paired_line_id: number;
  paired_booking_date: string;
  paired_description: string;
  role: 'refusjon' | 'opprinnelig_kjop';
}

export interface ReconcileInternalTransferPayload {
  from_line_id: number;
  to_line_id: number;
  description?: string | null;
}

export interface ReconcileInternalTransferResult {
  company_id: number;
  from_line: BankLine;
  to_line: BankLine;
  voucher_id: number | null;
  voucher_no: string | null;
  same_ledger_account: boolean;
}

export interface BatchInternalTransfersResult {
  company_id: number;
  reconciled_pairs: number;
  vouchers_created: number;
  results: ReconcileInternalTransferResult[];
}

export interface BookSmartBankLinesResult {
  company_id: number;
  vouchers_created: number;
  lines_reconciled: number;
  lines: BankLine[];
}

export type BankKiTriageAction = 'bokfor' | 'trenger_bilag' | 'koble_innboks' | 'sjekk_faktura';
export type BankKiTriageConfidence = 'hoy' | 'middels' | 'lav';

export interface BankLineKiProposal {
  line_id: number;
  action: BankKiTriageAction;
  type_code: string | null;
  type_label: string | null;
  tax_code: string | null;
  party_id: number | null;
  party_name: string | null;
  description: string;
  needs_receipt: boolean;
  suggested_ehf_id: number | null;
  suggested_mail_id: number | null;
  confidence: BankKiTriageConfidence;
  explanation: string;
}

export interface BankKiTriageResult {
  company_id: number;
  items: BankLineKiProposal[];
  warnings: string[];
  ki_level: KiLevel | null;
  ki_used: boolean;
}

/** Reconcile one internal transfer pair between two of the company's own bank accounts. */
export const reconcileInternalTransfer = (
  companyId: number,
  payload: ReconcileInternalTransferPayload,
): Promise<ReconcileInternalTransferResult> =>
  json<ReconcileInternalTransferResult>(
    `/api/v1/companies/${companyId}/bank/overforinger`,
    'POST',
    payload,
  );

/** Atomically reconcile an explicitly confirmed batch of internal transfer pairs. */
export const reconcileInternalTransfersBatch = (
  companyId: number,
  pairs: ReconcileInternalTransferPayload[],
): Promise<BatchInternalTransfersResult> =>
  json<BatchInternalTransfersResult>(
    `/api/v1/companies/${companyId}/bank/overforinger/masse`,
    'POST',
    { pairs },
  );

/** Atomically book confirmed built-in bank fee and interest suggestions. */
export const bookSmartBankLines = (
  companyId: number,
  lineIds: number[],
  groupSameDay = true,
): Promise<BookSmartBankLinesResult> =>
  json<BookSmartBankLinesResult>(
    `/api/v1/companies/${companyId}/bank/smartforslag/bokfor`,
    'POST',
    { line_ids: lineIds, group_same_day: groupSameDay },
  );

/** Ask KI to categorize and triage up to 25 unexplained bank statement lines (read-only preview). */
export const triageBankLinesWithKi = (
  companyId: number,
  lineIds: number[],
  level: KiLevel = 'free',
): Promise<BankKiTriageResult> =>
  json<BankKiTriageResult>(`/api/v1/companies/${companyId}/bank/ki-forslag`, 'POST', {
    line_ids: lineIds,
    level,
  });

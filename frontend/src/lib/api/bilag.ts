import { request } from './core';

// --- The bilagsjournal ----------------------------------------------------------------

export interface VoucherLine {
  account_number: string;
  account_description: string;
  description: string | null;
  debit: string;
  credit: string;
  party_name: string | null;
  tax_code: string | null;
  dimensions: string[];
}

export interface VoucherDocument {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
}

export interface RemovedVoucherDocument {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
  removed_at: string;
  removed_by_name: string | null;
  removed_reason: string | null;
}

export interface Voucher {
  id: number;
  journal: string;
  journal_description: string;
  voucher_no: string;
  transaction_date: string;
  description: string;
  voucher_type: string | null;
  source_document: string | null;
  total: string;
  reverses_id: number | null;
  reversed_by_id: number | null;
  created_by_name: string | null;
  lines: VoucherLine[];
  /** With an account asked about: the voucher's movement on it, debit positive. */
  movement: string | null;
  balance: string | null;
  /** The active files the bilag archive holds for it, each downloaded with `documentUrl`. */
  documents: VoucherDocument[];
  /** Files previously attached and marked removed while preserved in the § 13 audit trail. */
  removed_documents?: RemovedVoucherDocument[];
}

export interface VoucherPage {
  company_id: number;
  year: number;
  month: number | null;
  total_count: number;
  offset: number;
  vouchers: Voucher[];
  journals: { code: string; description: string; vouchers: number }[];
  account_number: string | null;
  account_description: string | null;
  opening_balance: string | null;
  closing_balance: string | null;
}

export interface VoucherFilter {
  year: number;
  month?: number | null;
  journal?: string | null;
  account?: string | null;
  search?: string | null;
  /** Only vouchers with an active document in the bilag archive. */
  withDocuments?: boolean;
  /** Hide reversed originals and their linked reversal vouchers. */
  hideReversed?: boolean;
  /** The newest first; the API's default is the oldest first. */
  newestFirst?: boolean;
  offset?: number;
}

export function listVouchers(companyId: number, filter: VoucherFilter): Promise<VoucherPage> {
  const query = new URLSearchParams({ aar: String(filter.year) });
  if (filter.month) query.set('maaned', String(filter.month));
  if (filter.journal) query.set('journal', filter.journal);
  if (filter.account) query.set('konto', filter.account);
  if (filter.search) query.set('sok', filter.search);
  if (filter.withDocuments) query.set('med_dokument', 'true');
  if (filter.hideReversed) query.set('skjul_reverserte', 'true');
  if (filter.newestFirst) query.set('rekkefolge', 'nyeste');
  if (filter.offset) query.set('fra', String(filter.offset));
  return request<VoucherPage>(`/api/v1/companies/${companyId}/bilag?${query.toString()}`);
}

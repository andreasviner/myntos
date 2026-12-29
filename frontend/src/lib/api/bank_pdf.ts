import type { BankImport, CsvPreviewLine } from './bank';
import { request } from './core';

// --- PDF bank statement preview & import (GAP-P1) ---------------------------------

export type PdfExtractionMethod = 'deterministic' | 'ai_assisted';

export interface PdfStatementPeriod {
  from_date: string;
  to_date: string;
}

export interface PdfStatementPreview {
  company_id: number;
  filename: string;
  detected_bank: string;
  account_number: string | null;
  suggested_bank_account_id: number | null;
  from_date: string;
  to_date: string;
  period: PdfStatementPeriod;
  currency: string;
  page_count: number;
  total_rows: number;
  new_rows: number;
  known_rows: number;
  overlap_skipped_rows: number;
  existing_in_period_rows: number;
  skipped_unbooked: number;
  opening_balance: string | null;
  closing_balance: string | null;
  has_verified_balance: boolean;
  extraction_method: PdfExtractionMethod;
  already_imported: boolean;
  warnings: string[];
  transactions: CsvPreviewLine[];
}

export interface PdfTransactionOverride {
  booking_date: string;
  value_date?: string | null;
  direction: CsvPreviewLine['direction'];
  amount: string;
  currency?: string;
  original_currency?: string | null;
  original_amount?: string | null;
  counterparty_name?: string | null;
  remittance?: string | null;
  kid?: string | null;
  bank_reference?: string | null;
  additional_info?: string | null;
}

export const previewBankStatementPdf = (
  companyId: number,
  file: File,
  options?: {
    bank_account_id?: number | null;
    skip_existing_matches?: boolean;
    exchange_rate?: string | null;
  },
): Promise<PdfStatementPreview> => {
  const form = new FormData();
  form.append('file', file);
  form.append('filename', file.name);
  if (options?.bank_account_id !== undefined && options.bank_account_id !== null) {
    form.append('bank_account_id', String(options.bank_account_id));
  }
  if (options?.skip_existing_matches !== undefined) {
    form.append('skip_existing_matches', options.skip_existing_matches ? 'true' : 'false');
  }
  if (options?.exchange_rate !== undefined && options.exchange_rate !== null) {
    form.append('exchange_rate', options.exchange_rate);
  }
  return request<PdfStatementPreview>(`/api/v1/companies/${companyId}/bank/pdf/forhandsvis`, {
    method: 'POST',
    body: form,
  });
};

export const importBankStatementPdf = (
  companyId: number,
  file: File,
  options?: {
    bank_account_id?: number | null;
    transactions?: PdfTransactionOverride[] | null;
    opening_balance?: string | null;
    closing_balance?: string | null;
    skip_existing_matches?: boolean;
    exchange_rate?: string | null;
  },
): Promise<BankImport> => {
  const form = new FormData();
  form.append('file', file);
  form.append('filename', file.name);
  if (options?.bank_account_id !== undefined && options.bank_account_id !== null) {
    form.append('bank_account_id', String(options.bank_account_id));
  }
  if (options?.transactions && options.transactions.length > 0) {
    form.append('transactions_json', JSON.stringify(options.transactions));
  }
  if (options?.opening_balance !== undefined && options.opening_balance !== null) {
    form.append('opening_balance', options.opening_balance);
  }
  if (options?.closing_balance !== undefined && options.closing_balance !== null) {
    form.append('closing_balance', options.closing_balance);
  }
  if (options?.skip_existing_matches !== undefined) {
    form.append('skip_existing_matches', options.skip_existing_matches ? 'true' : 'false');
  }
  if (options?.exchange_rate !== undefined && options.exchange_rate !== null) {
    form.append('exchange_rate', options.exchange_rate);
  }
  return request<BankImport>(`/api/v1/companies/${companyId}/bank/pdf`, {
    method: 'POST',
    body: form,
  });
};

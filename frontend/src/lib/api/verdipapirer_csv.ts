import { json, request } from './core';

// --- Brokerage trade-history CSV preview & import (GAP-P11) -------------------------

export type BrokerDialect = 'nordnet' | 'generisk_csv' | 'generic';
export type BrokerCsvEventKind =
  | 'kjop'
  | 'salg'
  | 'utbytte'
  | 'cash_transfer'
  | 'unsupported'
  | 'overforing'
  | 'annet';
export type BrokerCsvRowStatus = 'ready' | 'duplicate' | 'skipped' | 'needs_review';

export interface PreviewNewSecurity {
  key: string;
  name: string;
  isin: string | null;
  country_code: string;
  suggested_security_type: string;
  suggested_account_code: string;
  suggested_fritaksmetoden_eligible: boolean;
  row_count: number;
  warning: string;
}

export interface BrokerCsvPreviewRow {
  row_index: number;
  source_row_numbers: number[];
  external_id: string | null;
  raw_type: string;
  event_kind: BrokerCsvEventKind;
  status: BrokerCsvRowStatus;
  event_date: string | null;
  security_name: string;
  isin: string | null;
  matched_security_id: number | null;
  matched_security_name: string | null;
  will_create_security: boolean;
  suggested_security_type: string | null;
  suggested_account_code: string | null;
  suggested_country_code: string | null;
  suggested_fritaksmetoden_eligible: boolean | null;
  quantity: string;
  price_per_unit: string | null;
  gross_amount: string;
  fee_amount: string;
  withholding_tax: string;
  net_amount: string;
  currency: string;
  exchange_rate: string | null;
  combined_withholding_tax: boolean;
  already_imported: boolean;
  note: string | null;
  skip_reason: string | null;
  warnings: string[];
}

export interface BrokerCsvPreview {
  company_id: number;
  filename: string;
  detected_broker: BrokerDialect;
  broker_label: string;
  encoding: string;
  delimiter: string;
  default_cash_account_code: string;
  total_raw_rows: number;
  ready_count: number;
  duplicate_count: number;
  skipped_count: number;
  needs_review_count: number;
  warnings: string[];
  new_securities: PreviewNewSecurity[];
  rows: BrokerCsvPreviewRow[];
}

export interface BrokerCsvImportRowPayload {
  row_index: number;
  event_kind: 'kjop' | 'salg' | 'utbytte';
  event_date: string;
  security_id?: number | null;
  security_name?: string | null;
  isin?: string | null;
  security_type?: string | null;
  account_code?: string | null;
  country_code?: string | null;
  fritaksmetoden_eligible?: boolean | null;
  quantity?: string;
  gross_amount: string;
  fee_amount?: string;
  withholding_tax?: string;
  income_account?: string | null;
  cost_method?: 'fifo' | 'snitt' | null;
  external_id?: string | null;
  note?: string | null;
  include?: boolean;
}

export interface BrokerCsvImportPayload {
  rows: BrokerCsvImportRowPayload[];
  cash_account_code?: string | null;
  create_missing_securities?: boolean;
  cost_method?: 'fifo' | 'snitt';
  skip_duplicates?: boolean;
}

export interface CreatedSecuritySummary {
  id: number;
  name: string;
  isin: string | null;
  security_type: string;
  account_code: string;
  country_code: string;
  fritaksmetoden_eligible: boolean;
}

export interface BrokerCsvImportedRow {
  row_index: number;
  event_kind: 'kjop' | 'salg' | 'utbytte';
  event_date: string;
  security_id: number;
  security_name: string;
  event_id: number;
  voucher_id: number;
  voucher_no: string;
  gross_amount: string;
  fee_amount: string;
  withholding_tax: string;
}

export interface BrokerCsvImportResponse {
  company_id: number;
  journal: string;
  cash_account_code: string;
  created_securities: CreatedSecuritySummary[];
  imported_rows: BrokerCsvImportedRow[];
  imported_count: number;
  skipped_duplicates: number;
  skipped_excluded: number;
}

export const previewBrokerCsv = (
  companyId: number,
  file: File,
): Promise<BrokerCsvPreview> => {
  const form = new FormData();
  form.append('file', file);
  form.append('filename', file.name);
  return request<BrokerCsvPreview>(
    `/api/v1/companies/${companyId}/verdipapirer/csv/forhandsvis`,
    { method: 'POST', body: form },
  );
};

export const importBrokerCsv = (
  companyId: number,
  payload: BrokerCsvImportPayload,
): Promise<BrokerCsvImportResponse> =>
  json<BrokerCsvImportResponse>(
    `/api/v1/companies/${companyId}/verdipapirer/csv/importer`,
    'POST',
    payload,
  );

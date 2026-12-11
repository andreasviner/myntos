/**
 * Typed API client for Batch 1A banking & payment endpoints (`/api/v1/companies/{id}/betalinger/...`).
 *
 * Every request goes through `request`, `json`, or `requestBlob` from `./api` so
 * the company-scope isolation wall and credentials handling stay enforced without
 * duplicating URL or transport logic.
 */

import { json, request, requestBlob } from './api';

// --- Multi-bank-account GL reconciliation (#73) ---------------------------------

export type BalanceCheckStatus = 'avstemt' | 'avvik' | 'mangler_utskrift';

export interface BankAccountBalanceComparison {
  company_id: number;
  bank_account_id: number;
  account: string;
  label: string | null;
  currency: string;
  ledger_account_number: string;
  ledger_account_description: string | null;
  as_of: string;
  gl_balance: string;
  statement_closing_balance: string | null;
  statement_date: string | null;
  statement_id: number | null;
  difference: string | null;
  unmatched_line_count: number;
  status: BalanceCheckStatus;
}

export interface UpdateBankAccountGlMappingPayload {
  ledger_account_number: string | null;
  currency?: string | null;
}

export interface BankAccountMappingResponse {
  company_id: number;
  bank_account_id: number;
  account: string;
  label: string | null;
  ledger_account_number: string | null;
  effective_ledger_account: string;
  currency: string;
}

export function getBankAccountReconciliation(
  companyId: number,
  perDato?: string,
): Promise<BankAccountBalanceComparison[]> {
  const qs = perDato ? `?per_dato=${encodeURIComponent(perDato)}` : '';
  return request<BankAccountBalanceComparison[]>(
    `/api/v1/companies/${companyId}/betalinger/kontoavstemming${qs}`,
  );
}

export function updateBankAccountGlMapping(
  companyId: number,
  bankAccountId: number,
  payload: UpdateBankAccountGlMappingPayload,
): Promise<BankAccountMappingResponse> {
  return json<BankAccountMappingResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkonto/${bankAccountId}/hovedbokskonto`,
    'PATCH',
    payload,
  );
}

// --- Many-to-one voucher split across multiple bank lines (#73) -----------------

export interface SplitVoucherLineResponse {
  line_id: number;
  booking_date: string;
  allocated_amount: string;
  direction: 'inn' | 'ut';
  counterparty_name: string | null;
  remittance: string | null;
}

export interface SplitVoucherResponse {
  company_id: number;
  voucher_id: number;
  voucher_no: string;
  direction: 'inn' | 'ut';
  total_amount: string;
  lines: SplitVoucherLineResponse[];
}

export function splitVoucherAcrossBankLines(
  companyId: number,
  payload: { voucher_id: number; line_ids: number[] },
): Promise<SplitVoucherResponse> {
  return json<SplitVoucherResponse>(
    `/api/v1/companies/${companyId}/betalinger/splitt-bilag`,
    'POST',
    payload,
  );
}

// --- Nets OCR Giro & ISO 20022 camt.054 incoming KID payments (#16) -------------

export type OcrItemMatchStatus =
  | 'treff'
  | 'overbetaling'
  | 'allerede_betalt'
  | 'ukjent_kid'
  | 'utgaende'
  | 'bokfort';

export interface OcrItem {
  index: number;
  payment_date: string;
  amount: string;
  currency: string;
  direction: 'inn' | 'ut';
  kid: string | null;
  payer_name: string | null;
  payer_account: string | null;
  remittance: string | null;
  reference: string | null;
  match_status: OcrItemMatchStatus;
  document_id: number | null;
  document_number: string | null;
  buyer_name: string | null;
  invoice_outstanding: string | null;
  settled_voucher_id: number | null;
  settled_voucher_no: string | null;
}

export interface OcrImportFile {
  id: number;
  company_id: number;
  filename: string;
  file_format: 'nets_ocr' | 'camt054';
  sha256: string;
  already_imported: boolean;
  bank_account_number: string | null;
  message_id: string | null;
  status: 'importert' | 'delvis_bokfort' | 'bokfort';
  total_count: number;
  matched_count: number;
  settled_count: number;
  total_amount: string;
  uploaded_at: string;
  settled_at: string | null;
  items: OcrItem[];
}

export interface SettledOcrVoucher {
  item_index: number;
  document_id: number;
  document_number: string | null;
  voucher_id: number;
  voucher_no: string;
  amount: string;
  paid_on: string;
}

export interface OcrSettleResponse {
  company_id: number;
  ocr_file_id: number;
  status: string;
  newly_settled_count: number;
  settled_total: string;
  vouchers: SettledOcrVoucher[];
  ocr_file: OcrImportFile;
}

export function listOcrImports(companyId: number, limit = 50): Promise<OcrImportFile[]> {
  return request<OcrImportFile[]>(
    `/api/v1/companies/${companyId}/betalinger/ocr?limit=${encodeURIComponent(String(limit))}`,
  );
}

export function importOcrFile(companyId: number, file: File): Promise<OcrImportFile> {
  const form = new FormData();
  form.append('file', file);
  form.append('filename', file.name);
  return request<OcrImportFile>(`/api/v1/companies/${companyId}/betalinger/ocr/importer`, {
    method: 'POST',
    body: form,
  });
}

export function settleOcrImport(
  companyId: number,
  ocrFileId: number,
  payload: { item_indices?: number[] | null; allow_overpayment?: boolean } = {},
): Promise<OcrSettleResponse> {
  return json<OcrSettleResponse>(
    `/api/v1/companies/${companyId}/betalinger/ocr/${ocrFileId}/bokfor`,
    'POST',
    payload,
  );
}

// --- ISO 20022 pain.001 / pain.002 Remittering (#11) ----------------------------

export type PaymentBatchStatus =
  | 'utkast'
  | 'godkjent'
  | 'eksportert'
  | 'sendt'
  | 'betalt'
  | 'delvis_betalt'
  | 'avvist';

export type PaymentBatchKind = 'leverandor' | 'lonn' | 'skatt_mva' | 'blandet';

export type PaymentItemKind =
  | 'leverandorfaktura'
  | 'nettolonn'
  | 'forskuddstrekk'
  | 'mva'
  | 'skatt'
  | 'manuell';

export type PaymentItemStatus = 'venter' | 'akseptert' | 'betalt' | 'avvist';

export interface PaymentBatchItem {
  id: number;
  end_to_end_id: string;
  item_kind: PaymentItemKind;
  creditor_name: string;
  creditor_account: string;
  creditor_bic: string | null;
  creditor_country: string;
  amount: string;
  currency: string;
  kid: string | null;
  remittance_info: string | null;
  due_date: string | null;
  supplier_invoice_id: number | null;
  payroll_run_id: number | null;
  employee_id: number | null;
  status: PaymentItemStatus;
  bank_status_code: string | null;
  bank_status_reason: string | null;
}

export interface PaymentBatch {
  id: number;
  company_id: number;
  source_bank_account_id: number;
  source_account: string;
  source_account_label: string | null;
  batch_reference: string;
  batch_kind: PaymentBatchKind;
  execution_date: string;
  currency: string;
  status: PaymentBatchStatus;
  require_two_person_approval: boolean;
  total_amount: string;
  item_count: number;
  note: string | null;
  created_by_user_id: number | null;
  created_at: string;
  approved_by_user_id: number | null;
  approved_at: string | null;
  exported_at: string | null;
  pain001_sha256: string | null;
  pain002_status: string | null;
  pain002_received_at: string | null;
  pain002_reason: string | null;
  items: PaymentBatchItem[];
}

export interface SupplierPaymentItemInput {
  supplier_invoice_id: number;
  amount?: string | null;
  creditor_account?: string | null;
  creditor_bic?: string | null;
  creditor_country?: string | null;
}

export interface ManualPaymentItemInput {
  item_kind: 'mva' | 'skatt' | 'forskuddstrekk' | 'manuell';
  creditor_name: string;
  creditor_account: string;
  creditor_bic?: string | null;
  creditor_country?: string;
  amount: string;
  currency?: string;
  kid?: string | null;
  remittance_info?: string | null;
  due_date?: string | null;
}

export interface CreatePaymentBatchPayload {
  source_bank_account_id: number;
  execution_date: string;
  require_two_person_approval?: boolean;
  note?: string | null;
  supplier_invoice_ids?: number[];
  supplier_items?: SupplierPaymentItemInput[];
  payroll_run_id?: number | null;
  include_forskuddstrekk?: boolean;
  forskuddstrekk_kid?: string | null;
  manual_items?: ManualPaymentItemInput[];
}

export function listPaymentBatches(
  companyId: number,
  status?: PaymentBatchStatus,
): Promise<PaymentBatch[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : '';
  return request<PaymentBatch[]>(`/api/v1/companies/${companyId}/betalinger/remittering${qs}`);
}

export function getPaymentBatch(companyId: number, batchId: number): Promise<PaymentBatch> {
  return request<PaymentBatch>(`/api/v1/companies/${companyId}/betalinger/remittering/${batchId}`);
}

export function createPaymentBatch(
  companyId: number,
  payload: CreatePaymentBatchPayload,
): Promise<PaymentBatch> {
  return json<PaymentBatch>(
    `/api/v1/companies/${companyId}/betalinger/remittering`,
    'POST',
    payload,
  );
}

export function approvePaymentBatch(companyId: number, batchId: number): Promise<PaymentBatch> {
  return request<PaymentBatch>(
    `/api/v1/companies/${companyId}/betalinger/remittering/${batchId}/godkjenn`,
    { method: 'POST' },
  );
}

export function downloadPain001Xml(companyId: number, batchId: number): Promise<Blob> {
  return requestBlob(
    `/api/v1/companies/${companyId}/betalinger/remittering/${batchId}/pain001.xml`,
  );
}

export function uploadPain002Report(
  companyId: number,
  batchId: number,
  file: File,
): Promise<PaymentBatch> {
  const form = new FormData();
  form.append('file', file);
  return request<PaymentBatch>(
    `/api/v1/companies/${companyId}/betalinger/remittering/${batchId}/pain002`,
    {
      method: 'POST',
      body: form,
    },
  );
}

// --- Open Banking / PSD2 (#9) ---------------------------------------------------

export type OpenBankingProviderCode = 'ztl' | 'aritma' | 'neonomics';

export interface OpenBankingProviderStatus {
  code: OpenBankingProviderCode;
  display_name: string;
  configured: boolean;
  default_valid_days: number;
  required_env_vars: string[];
  status_message: string;
}

export interface BankConsent {
  id: number;
  company_id: number;
  provider: OpenBankingProviderCode;
  bank_account_id: number | null;
  bank_account: string | null;
  external_consent_id: string | null;
  status: string;
  effective_status: string;
  consent_url: string | null;
  valid_days: number;
  granted_at: string | null;
  expires_at: string | null;
  last_synced_at: string | null;
  days_until_expiry: number | null;
  needs_renewal_reminder: boolean;
  renewal_message: string | null;
  created_at: string;
}

export interface OpenBankingStatusResponse {
  company_id: number;
  any_configured: boolean;
  providers: OpenBankingProviderStatus[];
  consents: BankConsent[];
}

export interface InitiateConsentPayload {
  provider: OpenBankingProviderCode;
  bank_account_id?: number | null;
  redirect_uri: string;
  valid_days?: 90 | 180;
}

export function getOpenBankingStatus(companyId: number): Promise<OpenBankingStatusResponse> {
  return request<OpenBankingStatusResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling`,
  );
}

export function initiateOpenBankingConsent(
  companyId: number,
  payload: InitiateConsentPayload,
): Promise<BankConsent> {
  return json<BankConsent>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/samtykke`,
    'POST',
    payload,
  );
}

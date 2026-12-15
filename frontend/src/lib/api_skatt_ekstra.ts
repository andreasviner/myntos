/**
 * Typed API client for extended tax, MVA, customs, liquidation, fishery, and migration routes
 * (`/api/v1/companies/{company_id}/utvidet/...`).
 *
 * All calls go through `request`, `json`, and `requestBlob` from `./api` so the
 * frontend company-isolation wall guards every request and response.
 */

import { json, request, requestBlob } from './api';

export interface PreviewLine {
  account_number: string;
  account_name: string;
  description: string;
  debit: string;
  credit: string;
  tax_code: string | null;
  tax_amount: string | null;
}

// --- Customs declarations (81-85) ---------------------------------------------

export type CustomsMvaCode = '81' | '82' | '83' | '84' | '85';
export type CustomsStatus = 'registrert' | 'bokfort' | 'reversert';

export interface CustomsDeclaration {
  company_id: number;
  id: number;
  declaration_number: string;
  declaration_date: string;
  supplier_name: string;
  currency: string;
  customs_value_nok: string;
  mva_code: CustomsMvaCode;
  vat_amount_nok: string;
  freight_duty_nok: string;
  status: CustomsStatus;
  transaction_pk: number | null;
  created_at: string;
}

export interface CreateCustomsDeclarationPayload {
  declaration_number: string;
  declaration_date: string;
  supplier_name: string;
  currency: string;
  customs_value_nok: string;
  mva_code: CustomsMvaCode;
  freight_duty_nok?: string;
}

export interface BookCustomsDeclarationResponse {
  company_id: number;
  declaration: CustomsDeclaration;
  voucher_id: number;
  voucher_no: string;
}

export interface CustomsImportRow {
  row_number: number;
  declaration_number: string;
  status: string;
  message: string;
  declaration_id: number | null;
  mva_code: string | null;
  customs_value_nok: string | null;
  vat_amount_nok: string | null;
}

export type CustomsImportRowResult = CustomsImportRow;

export interface CustomsImportResponse {
  company_id: number;
  source_format: 'xml' | 'csv' | 'zip';
  dry_run: boolean;
  total_rows: number;
  imported_count: number;
  skipped_count: number;
  error_count: number;
  rows: CustomsImportRow[];
}

export type AltinnCustomsStatusCode =
  | 'klar'
  | 'mangler_orgnr'
  | 'ikke_konfigurert'
  | 'mangler_systembruker'
  | 'mangler_ressurs';

export interface AltinnCustomsStatus {
  company_id: number;
  available: boolean;
  status: AltinnCustomsStatusCode;
  status_message: string;
  resource_id: string;
  altinn_inbox_url: string;
}

export interface AltinnCustomsPullPayload {
  year?: number | null;
  from_date?: string | null;
  to_date?: string | null;
  default_mva_code?: string;
  dry_run?: boolean;
}

export interface AltinnCustomsCorrespondenceSummary {
  correspondence_id: string;
  published_at: string | null;
  title: string;
  attachment_names: string[];
  imported_count: number;
  skipped_count: number;
  error_count: number;
  note: string | null;
}

export interface AltinnCustomsPullResponse {
  company_id: number;
  available: boolean;
  status: string;
  status_message: string;
  dry_run: boolean;
  from_date: string;
  to_date: string;
  correspondences_found: number;
  correspondences_checked: number;
  correspondences: AltinnCustomsCorrespondenceSummary[];
  total_rows: number;
  imported_count: number;
  skipped_count: number;
  error_count: number;
  rows: CustomsImportRowResult[];
  altinn_inbox_url: string;
}

export function listCustomsDeclarations(
  companyId: number,
  options: { year?: number; status?: string } = {},
): Promise<CustomsDeclaration[]> {
  const qs = new URLSearchParams();
  if (options.year !== undefined) qs.set('year', String(options.year));
  if (options.status) qs.set('status', options.status);
  const query = qs.toString();
  return request<CustomsDeclaration[]>(
    `/api/v1/companies/${companyId}/utvidet/toll${query ? `?${query}` : ''}`,
  );
}

export function createCustomsDeclaration(
  companyId: number,
  payload: CreateCustomsDeclarationPayload,
): Promise<CustomsDeclaration> {
  return json<CustomsDeclaration>(`/api/v1/companies/${companyId}/utvidet/toll`, 'POST', payload);
}

export function importCustomsFile(
  companyId: number,
  file: File,
  options: { defaultMvaCode?: CustomsMvaCode; dryRun?: boolean } = {},
): Promise<CustomsImportResponse> {
  const qs = new URLSearchParams();
  if (options.defaultMvaCode) qs.set('default_mva_code', options.defaultMvaCode);
  if (options.dryRun) qs.set('dry_run', 'true');
  const form = new FormData();
  form.append('file', file);
  const query = qs.toString();
  return request<CustomsImportResponse>(
    `/api/v1/companies/${companyId}/utvidet/toll/importer${query ? `?${query}` : ''}`,
    { method: 'POST', body: form },
  );
}

export function getAltinnCustomsStatus(companyId: number): Promise<AltinnCustomsStatus> {
  return request<AltinnCustomsStatus>(`/api/v1/companies/${companyId}/utvidet/toll/altinn-status`);
}

export function pullCustomsFromAltinn(
  companyId: number,
  payload: AltinnCustomsPullPayload = {},
): Promise<AltinnCustomsPullResponse> {
  return json<AltinnCustomsPullResponse>(
    `/api/v1/companies/${companyId}/utvidet/toll/hent-fra-altinn`,
    'POST',
    payload,
  );
}

export function bookCustomsDeclaration(
  companyId: number,
  declarationId: number,
  payload: { cost_account_number?: string; contra_account_number?: string } = {},
): Promise<BookCustomsDeclarationResponse> {
  return json<BookCustomsDeclarationResponse>(
    `/api/v1/companies/${companyId}/utvidet/toll/${declarationId}/bokfor`,
    'POST',
    payload,
  );
}

// --- Proportional input VAT, MVA kompensasjon, EU OSS / VOEC ------------------

export interface ProportionalVatPayload {
  occurred_on: string;
  gross_amount: string;
  vat_rate_percent: string;
  deductible_percent: string;
  cost_account_number: string;
  contra_account_number: string;
  description: string;
  party_id?: number | null;
}

export interface ProportionalVatPreview {
  company_id: number;
  occurred_on: string;
  gross_amount: string;
  vat_rate_percent: string;
  deductible_percent: string;
  input_tax_code: string;
  deductible_net: string;
  deductible_vat: string;
  non_deductible_gross: string;
  total_vat_in_gross: string;
  non_deductible_vat: string;
  cost_account_number: string;
  contra_account_number: string;
  description: string;
  lines: PreviewLine[];
}

export interface ProportionalVatBookResponse extends ProportionalVatPreview {
  voucher_id: number;
  voucher_no: string;
}

export function previewProportionalVat(
  companyId: number,
  payload: ProportionalVatPayload,
): Promise<ProportionalVatPreview> {
  return json<ProportionalVatPreview>(
    `/api/v1/companies/${companyId}/utvidet/mva/forholdsmessig/forhandsvis`,
    'POST',
    payload,
  );
}

export function bookProportionalVat(
  companyId: number,
  payload: ProportionalVatPayload,
): Promise<ProportionalVatBookResponse> {
  return json<ProportionalVatBookResponse>(
    `/api/v1/companies/${companyId}/utvidet/mva/forholdsmessig/bokfor`,
    'POST',
    payload,
  );
}

export interface CompensationCodeLine {
  mva_kode: string;
  basis_nok: string;
  vat_amount_nok: string;
  rounded_vat_kr: string;
  line_count: number;
}

export interface MvaCompensationSummary {
  company_id: number;
  year: number;
  period: number | null;
  from_date: string;
  to_date: string;
  orgnr: string;
  lines: CompensationCodeLine[];
  total_basis_nok: string;
  total_eligible_vat_nok: string;
  kompensasjonsbelop_kr: string;
  minimum_threshold_nok: string;
  over_minimum_threshold: boolean;
  xml: string;
}

export function getMvaCompensation(
  companyId: number,
  year: number,
  period?: number | null,
): Promise<MvaCompensationSummary> {
  const qs = new URLSearchParams({ year: String(year) });
  if (period !== undefined && period !== null) qs.set('period', String(period));
  return request<MvaCompensationSummary>(
    `/api/v1/companies/${companyId}/utvidet/mva/kompensasjon?${qs.toString()}`,
  );
}

export function downloadMvaCompensationXml(
  companyId: number,
  year: number,
  period?: number | null,
): Promise<Blob> {
  const qs = new URLSearchParams({ year: String(year), format: 'xml' });
  if (period !== undefined && period !== null) qs.set('period', String(period));
  return requestBlob(`/api/v1/companies/${companyId}/utvidet/mva/kompensasjon?${qs.toString()}`);
}

export interface OssVoecRow {
  country_code: string;
  scheme: 'VOEC' | 'EU_OSS' | 'EXPORT_OTHER';
  vat_rate_percent: string;
  net_nok: string;
  vat_nok: string;
  gross_nok: string;
  invoice_count: number;
  credit_note_count: number;
}

export interface OssVoecSummary {
  company_id: number;
  year: number;
  quarter: number | null;
  from_date: string;
  to_date: string;
  rows: OssVoecRow[];
  total_voec_net_nok: string;
  total_voec_vat_nok: string;
  total_eu_oss_net_nok: string;
  total_eu_oss_vat_nok: string;
  total_other_export_net_nok: string;
}

export function getOssVoecSummary(
  companyId: number,
  year: number,
  quarter?: number | null,
): Promise<OssVoecSummary> {
  const qs = new URLSearchParams({ year: String(year) });
  if (quarter !== undefined && quarter !== null) qs.set('quarter', String(quarter));
  return request<OssVoecSummary>(
    `/api/v1/companies/${companyId}/utvidet/mva/oss-voec?${qs.toString()}`,
  );
}

export function downloadOssVoecCsv(
  companyId: number,
  year: number,
  quarter?: number | null,
): Promise<Blob> {
  const qs = new URLSearchParams({ year: String(year), format: 'csv' });
  if (quarter !== undefined && quarter !== null) qs.set('quarter', String(quarter));
  return requestBlob(`/api/v1/companies/${companyId}/utvidet/mva/oss-voec?${qs.toString()}`);
}

// --- Fixed asset scope tags (per-næring / per-kommune) ------------------------

export interface AssetScopeTag {
  company_id: number;
  asset_id: number;
  description: string;
  saldogruppe: string;
  account_number: string;
  naering_code: string | null;
  naering_name: string | null;
  kommune_number: string | null;
  kommune_name: string | null;
}

export interface ScopeSaldoBucket {
  naering_code: string | null;
  naering_name: string | null;
  kommune_number: string | null;
  kommune_name: string | null;
  saldogruppe: string;
  asset_count: number;
  total_cost: string;
  total_grants: string;
  total_disposals: string;
  net_cost_basis: string;
  estimated_tax_closing: string;
}

export interface AssetScopeSummary {
  company_id: number;
  year: number;
  total_assets: number;
  tagged_assets: number;
  buckets: ScopeSaldoBucket[];
}

export function getAssetScopeTag(companyId: number, assetId: number): Promise<AssetScopeTag> {
  return request<AssetScopeTag>(
    `/api/v1/companies/${companyId}/utvidet/anlegg-gruppering/${assetId}`,
  );
}

export function putAssetScopeTag(
  companyId: number,
  assetId: number,
  payload: {
    naering_code?: string | null;
    naering_name?: string | null;
    kommune_number?: string | null;
    kommune_name?: string | null;
  },
): Promise<AssetScopeTag> {
  return json<AssetScopeTag>(
    `/api/v1/companies/${companyId}/utvidet/anlegg-gruppering/${assetId}`,
    'PUT',
    payload,
  );
}

export function getAssetScopeSummary(companyId: number, year: number): Promise<AssetScopeSummary> {
  return request<AssetScopeSummary>(
    `/api/v1/companies/${companyId}/utvidet/anlegg-gruppering/sammendrag?year=${year}`,
  );
}

// --- AS Liquidation & Standalone SAF-T Year-End -------------------------------

export interface LiquidationStep {
  key: string;
  order: number;
  title: string;
  legal_ref: string;
  done: boolean;
  auto_detected: boolean;
  detail: string;
  action_url: string | null;
}

export interface LiquidationStatus {
  company_id: number;
  exists: boolean;
  dissolution_decision_date: string | null;
  brreg_notice_filed_date: string | null;
  creditor_deadline_date: string | null;
  days_until_creditor_deadline: number | null;
  creditor_notice_expired: boolean;
  board_resolution_done: boolean;
  gm_resolution_done: boolean;
  final_mva_done: boolean;
  closing_done: boolean;
  forhaandsfastsetting_done: boolean;
  rf1086_likvidasjon_done: boolean;
  archive_exported_done: boolean;
  brreg_deletion_filed_date: string | null;
  notes: string;
  updated_at: string | null;
  books_wound_up_on: string | null;
  auto_final_mva_done: boolean;
  auto_closing_done: boolean;
  auto_forhaandsfastsetting_done: boolean;
  auto_rf1086_likvidasjon_done: boolean;
  completed_steps: number;
  total_steps: number;
  ready_for_deletion: boolean;
  steps: LiquidationStep[];
}

export interface UpsertLiquidationPayload {
  dissolution_decision_date: string;
  brreg_notice_filed_date?: string | null;
  board_resolution_done: boolean;
  gm_resolution_done: boolean;
  final_mva_done: boolean;
  closing_done: boolean;
  forhaandsfastsetting_done: boolean;
  rf1086_likvidasjon_done: boolean;
  archive_exported_done: boolean;
  brreg_deletion_filed_date?: string | null;
  notes?: string;
}

export function getLiquidationStatus(companyId: number): Promise<LiquidationStatus> {
  return request<LiquidationStatus>(`/api/v1/companies/${companyId}/utvidet/avvikling`);
}

export function upsertLiquidationCase(
  companyId: number,
  payload: UpsertLiquidationPayload,
): Promise<LiquidationStatus> {
  return json<LiquidationStatus>(`/api/v1/companies/${companyId}/utvidet/avvikling`, 'PUT', payload);
}

export function downloadLiquidationProtocolPdf(
  companyId: number,
  kind: 'styre' | 'generalforsamling',
  options: { sted?: string; moteleder?: string; medundertegner?: string } = {},
): Promise<Blob> {
  const qs = new URLSearchParams({ kind });
  if (options.sted) qs.set('sted', options.sted);
  if (options.moteleder) qs.set('moteleder', options.moteleder);
  if (options.medundertegner) qs.set('medundertegner', options.medundertegner);
  return requestBlob(`/api/v1/companies/${companyId}/utvidet/avvikling/protokoll.pdf?${qs.toString()}`);
}

export interface StandaloneStep {
  key: string;
  order: number;
  title: string;
  status: 'done' | 'pending' | 'not_applicable';
  detail: string;
  action_url: string;
}

export interface StandaloneYearEndStatus {
  company_id: number;
  year: number;
  organisation_form: string | null;
  voucher_count: number;
  imported_voucher_count: number;
  total_debit: string;
  total_credit: string;
  trial_balance_balanced: boolean;
  completed_steps: number;
  applicable_steps: number;
  completion_percent: number;
  all_done: boolean;
  next_recommended_action: string | null;
  next_recommended_url: string | null;
  steps: StandaloneStep[];
}

export function getStandaloneYearEndStatus(
  companyId: number,
  year: number,
): Promise<StandaloneYearEndStatus> {
  return request<StandaloneYearEndStatus>(
    `/api/v1/companies/${companyId}/utvidet/selvstendig-arsoppgjor/${year}`,
  );
}

// --- Fishing settlements (11.11% VAT code 32) & Farming quantities ------------

export type FishingDeductionKind = 'lagavgift' | 'produktavgift' | 'lott' | 'annet';

export interface FishingDeductionInput {
  kind: FishingDeductionKind;
  label: string;
  amount: string;
  account_number?: string | null;
  tax_code?: string;
}

export interface FishingSettlementPayload {
  settlement_date: string;
  sales_org_name: string;
  settlement_ref?: string | null;
  gross_catch_ex_vat: string;
  vat_code?: string;
  income_account_number?: string;
  bank_account_number?: string;
  deductions: FishingDeductionInput[];
  party_id?: number | null;
  catch_kg?: string | null;
  species_label?: string | null;
  dimension_value_id?: number | null;
}

export interface FishingSettlementPreview {
  company_id: number;
  settlement_date: string;
  sales_org_name: string;
  settlement_ref: string | null;
  gross_catch_ex_vat: string;
  vat_code: string;
  vat_rate: string;
  vat_amount: string;
  gross_catch_inc_vat: string;
  total_deductions: string;
  net_payout: string;
  catch_kg: string | null;
  species_label: string | null;
  lines: PreviewLine[];
}

export interface FishingSettlementBookResponse extends FishingSettlementPreview {
  voucher_id: number;
  voucher_no: string;
  quantity_id: number | null;
}

export function previewFishingSettlement(
  companyId: number,
  payload: FishingSettlementPayload,
): Promise<FishingSettlementPreview> {
  return json<FishingSettlementPreview>(
    `/api/v1/companies/${companyId}/utvidet/fiskeri/oppgjor/forhandsvis`,
    'POST',
    payload,
  );
}

export function bookFishingSettlement(
  companyId: number,
  payload: FishingSettlementPayload,
): Promise<FishingSettlementBookResponse> {
  return json<FishingSettlementBookResponse>(
    `/api/v1/companies/${companyId}/utvidet/fiskeri/oppgjor/bokfor`,
    'POST',
    payload,
  );
}

export type QuantityUnit = 'liter' | 'kg' | 'stk' | 'dyr' | 'm3' | 'dekar' | 'timer';

export interface LineQuantity {
  company_id: number;
  id: number;
  transaction_pk: number;
  voucher_no: string;
  transaction_date: string;
  dimension_value_id: number | null;
  dimension_value_code: string | null;
  dimension_value_label: string | null;
  quantity: string;
  unit: QuantityUnit;
  item_label: string;
  created_at: string;
}

export interface QuantitySummaryRow {
  dimension_value_id: number | null;
  dimension_value_code: string | null;
  dimension_value_label: string | null;
  unit: QuantityUnit;
  item_label: string;
  total_quantity: string;
  entry_count: number;
}

export interface QuantitySummaryResponse {
  company_id: number;
  year: number | null;
  rows: QuantitySummaryRow[];
}

export function listLineQuantities(
  companyId: number,
  options: { year?: number; unit?: string } = {},
): Promise<LineQuantity[]> {
  const qs = new URLSearchParams();
  if (options.year !== undefined) qs.set('year', String(options.year));
  if (options.unit) qs.set('unit', options.unit);
  const query = qs.toString();
  return request<LineQuantity[]>(
    `/api/v1/companies/${companyId}/utvidet/mengder${query ? `?${query}` : ''}`,
  );
}

export function createLineQuantity(
  companyId: number,
  payload: {
    transaction_pk: number;
    dimension_value_id?: number | null;
    quantity: string;
    unit: QuantityUnit;
    item_label: string;
  },
): Promise<LineQuantity> {
  return json<LineQuantity>(`/api/v1/companies/${companyId}/utvidet/mengder`, 'POST', payload);
}

export function getLineQuantitiesSummary(
  companyId: number,
  year?: number,
): Promise<QuantitySummaryResponse> {
  const query = year !== undefined ? `?year=${year}` : '';
  return request<QuantitySummaryResponse>(
    `/api/v1/companies/${companyId}/utvidet/mengder/sammendrag${query}`,
  );
}

// --- Migration tools (#17) ----------------------------------------------------

export interface CsvRowOutcome {
  row_number: number;
  identifier: string;
  name: string;
  status: string;
  message: string;
  created_id: number | null;
}

export interface BulkCsvImportResponse {
  company_id: number;
  dry_run: boolean;
  total_rows: number;
  valid_rows: number;
  created_count: number;
  skipped_count: number;
  error_count: number;
  rows: CsvRowOutcome[];
}

export interface InvoiceStartNumberResponse {
  company_id: number;
  previous_next_number: number;
  next_number: number;
  highest_issued_number: number | null;
}

export interface BilagZipItem {
  path: string;
  filename: string;
  content_type: string | null;
  byte_size: number;
  status: string;
  message: string;
  matched_voucher_id: number | null;
  matched_voucher_no: string | null;
  attachment_id: number | null;
  imported_document_id: number | null;
}

export interface BilagZipImportResponse {
  company_id: number;
  export_name: string;
  dry_run: boolean;
  total_files: number;
  matched_count: number;
  archived_unmatched_count: number;
  skipped_count: number;
  items: BilagZipItem[];
}

export function importProductsCsv(
  companyId: number,
  file: File,
  dryRun = false,
): Promise<BulkCsvImportResponse> {
  const form = new FormData();
  form.append('file', file);
  return request<BulkCsvImportResponse>(
    `/api/v1/companies/${companyId}/utvidet/migrering/produkter-csv?dry_run=${dryRun ? 'true' : 'false'}`,
    { method: 'POST', body: form },
  );
}

export function importPartiesCsv(
  companyId: number,
  file: File,
  options: { defaultType?: 'kunde' | 'leverandor'; dryRun?: boolean } = {},
): Promise<BulkCsvImportResponse> {
  const qs = new URLSearchParams({
    default_type: options.defaultType ?? 'kunde',
    dry_run: options.dryRun ? 'true' : 'false',
  });
  const form = new FormData();
  form.append('file', file);
  return request<BulkCsvImportResponse>(
    `/api/v1/companies/${companyId}/utvidet/migrering/parter-csv?${qs.toString()}`,
    { method: 'POST', body: form },
  );
}

export function setInvoiceStartNumber(
  companyId: number,
  startNumber: number,
): Promise<InvoiceStartNumberResponse> {
  return json<InvoiceStartNumberResponse>(
    `/api/v1/companies/${companyId}/utvidet/migrering/faktura-startnummer`,
    'POST',
    { start_number: startNumber },
  );
}

export function importBilagZip(
  companyId: number,
  file: File,
  options: { software?: string; dryRun?: boolean } = {},
): Promise<BilagZipImportResponse> {
  const qs = new URLSearchParams({ dry_run: options.dryRun ? 'true' : 'false' });
  if (options.software) qs.set('software', options.software);
  const form = new FormData();
  form.append('file', file);
  return request<BilagZipImportResponse>(
    `/api/v1/companies/${companyId}/utvidet/migrering/bilag-zip?${qs.toString()}`,
    { method: 'POST', body: form },
  );
}

// --- Plain-language spreadsheet imports (sales invoices & expenses) -----------

export type SalesInvoiceImportMode = 'utkast' | 'utstedt';
export type ExpenseImportDefaultStatus = 'betalt' | 'ubetalt';

export interface ImportedSalesInvoice {
  row_numbers: number[];
  invoice_ref: string;
  customer_name: string;
  customer_orgnr: string | null;
  party_action: string;
  invoice_date: string | null;
  due_date: string | null;
  currency: string;
  line_count: number;
  net_total: string;
  vat_total: string;
  gross_total: string;
  paid_date: string | null;
  status: string;
  message: string;
  document_id: number | null;
  document_number: string | null;
  payment_voucher_id: number | null;
  payment_voucher_no: string | null;
}

export interface SalesInvoiceSpreadsheetImportResponse {
  company_id: number;
  dry_run: boolean;
  mode: SalesInvoiceImportMode;
  total_rows: number;
  total_invoices: number;
  valid_count: number;
  created_count: number;
  issued_count: number;
  payments_recorded_count: number;
  error_count: number;
  total_net: string;
  total_vat: string;
  total_gross: string;
  invoices: ImportedSalesInvoice[];
}

export interface ImportedExpenseRow {
  row_number: number;
  expense_date: string | null;
  due_date: string | null;
  invoice_number: string | null;
  supplier_name: string;
  party_action: string;
  description: string;
  category_code: string;
  category_label: string;
  account_number: string;
  tax_code: string;
  currency: string;
  net_amount: string;
  vat_amount: string;
  gross_amount: string;
  payment_mode: ExpenseImportDefaultStatus;
  status: string;
  message: string;
  voucher_id: number | null;
  voucher_no: string | null;
  supplier_invoice_id: number | null;
}

export interface ExpenseSpreadsheetImportResponse {
  company_id: number;
  dry_run: boolean;
  default_status: ExpenseImportDefaultStatus;
  total_rows: number;
  valid_count: number;
  booked_paid_count: number;
  registered_unpaid_count: number;
  error_count: number;
  total_net: string;
  total_vat: string;
  total_gross: string;
  rows: ImportedExpenseRow[];
}

export function importSalesInvoicesSpreadsheet(
  companyId: number,
  file: File,
  options: {
    mode?: SalesInvoiceImportMode;
    createMissingParties?: boolean;
    registerPayments?: boolean;
    dryRun?: boolean;
  } = {},
): Promise<SalesInvoiceSpreadsheetImportResponse> {
  const qs = new URLSearchParams({
    mode: options.mode ?? 'utkast',
    create_missing_parties: options.createMissingParties === false ? 'false' : 'true',
    register_payments: options.registerPayments ? 'true' : 'false',
    dry_run: options.dryRun ? 'true' : 'false',
  });
  const form = new FormData();
  form.append('file', file);
  return request<SalesInvoiceSpreadsheetImportResponse>(
    `/api/v1/companies/${companyId}/utvidet/migrering/fakturaer-csv?${qs.toString()}`,
    { method: 'POST', body: form },
  );
}

export function importExpensesSpreadsheet(
  companyId: number,
  file: File,
  options: {
    defaultStatus?: ExpenseImportDefaultStatus;
    defaultCategory?: string | null;
    createMissingParties?: boolean;
    dryRun?: boolean;
  } = {},
): Promise<ExpenseSpreadsheetImportResponse> {
  const qs = new URLSearchParams({
    default_status: options.defaultStatus ?? 'betalt',
    create_missing_parties: options.createMissingParties === false ? 'false' : 'true',
    dry_run: options.dryRun ? 'true' : 'false',
  });
  if (options.defaultCategory) qs.set('default_category', options.defaultCategory);
  const form = new FormData();
  form.append('file', file);
  return request<ExpenseSpreadsheetImportResponse>(
    `/api/v1/companies/${companyId}/utvidet/migrering/utgifter-csv?${qs.toString()}`,
    { method: 'POST', body: form },
  );
}

export function downloadSalesInvoicesTemplate(companyId: number): Promise<Blob> {
  return requestBlob(`/api/v1/companies/${companyId}/utvidet/migrering/mal/fakturaer.csv`);
}

export function downloadExpensesTemplate(companyId: number): Promise<Blob> {
  return requestBlob(`/api/v1/companies/${companyId}/utvidet/migrering/mal/utgifter.csv`);
}

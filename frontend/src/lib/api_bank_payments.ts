/**
 * Typed API client for Batch 1A banking & payment endpoints (`/api/v1/companies/{id}/betalinger/...`).
 *
 * Every request goes through `request`, `json`, or `requestBlob` from `./api` so
 * the company-scope isolation wall and credentials handling stay enforced without
 * duplicating URL or transport logic.
 */

import { json, request, requestBlob } from './api';

export * from './api/bank_payments_core';

// --- Open Banking / PSD2 (#9 & ZTL Payment V2) ----------------------------------

export type OpenBankingProviderCode = 'ztl' | 'aritma' | 'neonomics';

export interface OpenBankingProviderStatus {
  code: OpenBankingProviderCode;
  display_name: string;
  configured: boolean;
  default_valid_days: number;
  required_env_vars: string[];
  status_message: string;
}

export interface ScaChallenge {
  sca_type: string;
  url: string | null;
  qr_image: string | null;
  qr_code: string | null;
  qr_type: string | null;
}

export interface BankConstraint {
  max_basket_size: number;
  max_information_field_length: number;
  max_unstructured_remittance_length: number;
  cancel_sca_required: boolean;
  valid_characters_pattern: string | null;
  ais_max_date_range_months: number | null;
  ais_max_date_range_note: string | null;
  max_bulk_size: number | null;
}

export interface BankBranch {
  name: string;
  branch: string;
  constraints: BankConstraint | null;
}

export interface SupportedBank {
  bic: string;
  country_code: string;
  name: string;
  supported_products: string[];
  constraints: BankConstraint | null;
  platform: string | null;
  bank_alliance: string | null;
  branches: BankBranch[];
}

export interface OnboardingSigner {
  name: string;
  status: string;
  signing_url: string | null;
  signed_time: string | null;
}

export interface BankOnboarding {
  id: number;
  company_id: number;
  provider: string;
  ais_only?: boolean;
  country_code: string;
  organization_number: string;
  external_onboarding_id: string | null;
  status: string;
  signing_status: string | null;
  signers: OnboardingSigner[];
  onboarding_url: string | null;
  international_payments_status: string | null;
  international_payments_url: string | null;
  last_ztl_request_id: string | null;
  last_checked_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConnectedBankAccount {
  id: number;
  company_id: number;
  consent_id: number;
  company_bank_account_id: number | null;
  company_bank_account: string | null;
  provider: string;
  external_account_id: string;
  name: string | null;
  bic: string | null;
  bban: string | null;
  iban: string | null;
  country: string | null;
  account_type: string | null;
  currency: string;
  owner_name: string | null;
  booked_balance: string | null;
  available_balance: string | null;
  balance_currency: string | null;
  balance_fetched_at: string | null;
  last_synced_at: string | null;
  last_auto_sync_at?: string | null;
  consent_status: string | null;
}

export interface Psd2PayrollTransactionItem {
  endToEndId?: string;
  name?: string;
  account?: string;
  amount?: string;
  status?: string;
  statusReason?: string | null;
  timestamp?: string | null;
}

export interface Psd2PaymentInstruction {
  id: number;
  company_id: number;
  provider: string;
  kind: 'domestic' | 'cross_border' | 'payroll';
  basket_group_id: string | null;
  payment_batch_id: number | null;
  consent_id: number | null;
  connected_account_id: number | null;
  payroll_run_id: number | null;
  supplier_invoice_id?: number | null;
  mva_filing_id?: number | null;
  settled_transaction_pk?: number | null;
  external_payment_id: string | null;
  external_approval_id: string | null;
  end_to_end_id: string;
  source_account: string;
  source_currency: string;
  creditor_name: string;
  creditor_account: string;
  creditor_bic: string | null;
  creditor_country: string;
  amount: string;
  currency: string;
  due_date: string;
  remittance_type: string;
  kid: string | null;
  message: string | null;
  purpose_code: string | null;
  cost_amount: string | null;
  cost_currency: string | null;
  exchange_rate: string | null;
  quote_expires_at: string | null;
  is_forward: boolean;
  fx_terms_accepted: boolean;
  insufficient_balance_warned: boolean;
  status: string;
  status_reason: string | null;
  status_reason_text: string | null;
  approval_status: string | null;
  approval_url: string | null;
  cancellation_status: string | null;
  cancellation_url: string | null;
  payroll_transactions: Psd2PayrollTransactionItem[] | null;
  error_code: string | null;
  error_detail: string | null;
  last_ztl_request_id: string | null;
  last_status_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface BankConsent {
  id: number;
  company_id: number;
  provider: OpenBankingProviderCode;
  bank_account_id: number | null;
  bank_account: string | null;
  bic: string | null;
  bank_name: string | null;
  bank_branch: string | null;
  usage: string;
  provider_status: string | null;
  sca_type: string | null;
  external_consent_id: string | null;
  status: string;
  effective_status: string;
  consent_url: string | null;
  sca: ScaChallenge | null;
  valid_days: number;
  granted_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  last_synced_at: string | null;
  auto_sync_enabled?: boolean;
  days_until_expiry: number | null;
  needs_renewal_reminder: boolean;
  renewal_message: string | null;
  created_at: string;
}

export interface BankConsentDetail extends BankConsent {
  connected_accounts: ConnectedBankAccount[];
}

export interface OpenBankingStatusResponse {
  company_id: number;
  any_configured: boolean;
  ztl_environment: string;
  plan_allowed: boolean;
  paid_plan_required: boolean;
  plan_message: string | null;
  fee_agreement_accepted?: boolean;
  fee_agreement_required?: boolean;
  unbilled_fee_total_nok?: string;
  fee_billing_threshold_nok?: string;
  providers: OpenBankingProviderStatus[];
  ais_ready?: boolean;
  payments_enabled?: boolean;
  onboarding: BankOnboarding | null;
  payments_onboarding?: BankOnboarding | null;
  consents: BankConsent[];
  connected_accounts: ConnectedBankAccount[];
  payments: Psd2PaymentInstruction[];
}

export interface ExpiringConsentSummary {
  consent_id: number;
  bank_name: string | null;
  bic: string | null;
  effective_status: string;
  expires_at: string | null;
  days_until_expiry: number | null;
  renewal_message: string | null;
}

export interface OpenBankingOverviewResponse {
  company_id: number;
  configured: boolean;
  environment: string;
  onboarding_status: string | null;
  active_consents_count: number;
  expiring_consents: ExpiringConsentSummary[];
  connected_accounts: ConnectedBankAccount[];
  total_booked_nok: string | null;
  total_available_nok: string | null;
  pending_approvals_count: number;
  partly_signed_count: number;
  in_progress_count: number;
  completed_unbooked_count: number;
  unmatched_bank_lines_count: number;
  fee_agreement_accepted?: boolean;
  fee_agreement_required?: boolean;
  unbilled_fee_total_nok?: string;
  fee_billing_threshold_nok?: string;
}

export interface Psd2FeeEntry {
  id: number;
  instruction_id: number | null;
  transaction_ref: string;
  kind: 'domestic' | 'payroll' | 'cross_border';
  unit_price_excl_vat: string;
  currency: string;
  occurred_at: string;
  invoiced_at: string | null;
  billing_invoice_ref: string | null;
  billing_period_month: string | null;
}

export interface Psd2FeeStatus {
  company_id: number;
  domestic_fee_nok: string;
  payroll_fee_nok: string;
  international_fee_nok: string;
  billing_threshold_nok: string;
  terms_version: string;
  fee_agreement_required: boolean;
  accepted: boolean;
  accepted_at: string | null;
  accepted_terms_version: string | null;
  billing_email: string | null;
  needs_reacceptance: boolean;
  unbilled_total_excl_vat: string;
  unbilled_total_incl_vat: string;
  unbilled_domestic_count: number;
  unbilled_payroll_count: number;
  unbilled_international_count: number;
  remaining_to_threshold_nok: string;
  threshold_reached: boolean;
  billed_total_excl_vat: string;
  recent_entries: Psd2FeeEntry[];
}

export interface InitiateConsentPayload {
  provider: OpenBankingProviderCode;
  bank_account_id?: number | null;
  redirect_uri: string;
  valid_days?: 90 | 180;
  bic?: string | null;
  bank_user_id?: string | null;
  country_code?: 'NO' | 'SE' | 'DK';
  bank_branch?: string | null;
  usage?: 'BUSINESS' | 'PRIVATE';
  preferred_sca_method?: 'Redirect' | 'Qr';
  organization_number_override?: string | null;
}

export interface SyncAccountTransactionsResponse {
  company_id: number;
  connected_account: ConnectedBankAccount;
  statement_id: number | null;
  from_date: string;
  to_date: string;
  lines_new: number;
  lines_known: number;
  skipped_unbooked: number;
  booked_balance: string | null;
  available_balance: string | null;
  balance_currency: string | null;
  ais_max_date_range_months: number | null;
  ais_max_date_range_note: string | null;
  auto_settled_invoices_count?: number;
  auto_settled_supplier_invoices_count?: number;
}

export interface Psd2PaymentLinePayload {
  creditor_name: string;
  creditor_account: string;
  amount: string;
  due_date: string;
  currency?: string;
  creditor_country?: string;
  creditor_bic?: string | null;
  kid?: string | null;
  message?: string | null;
  purpose_code?: 'SUPP' | 'TAXS' | 'SALA' | 'VATX' | 'OTHR';
  creditor_street?: string | null;
  creditor_building_number?: string | null;
  creditor_city?: string | null;
  creditor_post_code?: string | null;
  clearing_code?: string | null;
  regulatory_reporting_code?: string | null;
  regulatory_reporting_info?: string | null;
}

export interface InitiatePsd2PaymentsPayload {
  connected_account_id?: number | null;
  consent_id?: number | null;
  payment_batch_id?: number | null;
  items?: Psd2PaymentLinePayload[];
}

export interface InitiatePsd2PaymentsResponse {
  company_id: number;
  basket_group_id: string | null;
  succeeded_count: number;
  failed_count: number;
  warnings: string[];
  instructions: Psd2PaymentInstruction[];
}

export interface Psd2PayrollRecipientPayload {
  name: string;
  account: string;
  amount: string;
  currency?: string;
  country?: string;
  bic?: string | null;
  message?: string | null;
  kid?: string | null;
  street?: string | null;
  building_number?: string | null;
  city?: string | null;
  post_code?: string | null;
}

export interface InitiatePsd2PayrollPayload {
  connected_account_id?: number | null;
  consent_id?: number | null;
  payroll_run_id?: number | null;
  due_date: string;
  recipients: Psd2PayrollRecipientPayload[];
}

export interface InitiatePsd2PayrollResponse {
  company_id: number;
  payroll_instruction: Psd2PaymentInstruction | null;
  international_instructions: Psd2PaymentInstruction[];
  requires_separate_sca: boolean;
  timing_note: string | null;
  warnings: string[];
}

export interface ApprovePsd2PaymentsResponse {
  company_id: number;
  approval_id: string;
  status: string;
  sca: ScaChallenge | null;
  instruction_ids: number[];
  ztl_request_id: string | null;
}

export interface CancelPsd2PaymentResponse {
  company_id: number;
  instruction: Psd2PaymentInstruction;
  cancellation_request_status: string;
  sca: ScaChallenge | null;
  reason: string | null;
}

export interface CrossBorderRequirementsResponse {
  company_id: number;
  countries: Array<{ country_code: string; country_name: string }>;
  currencies: Array<{
    code: string;
    currency_name: string;
    iso_scale: number;
    symbol: string;
    max_forward_transaction_amount: string;
  }>;
  country_requirements: Record<string, unknown> | null;
  regulatory_reporting_codes: Array<Record<string, unknown>>;
}

export interface SupportedCompanyType {
  code: string;
  description: string;
}

export interface SupportedCompanyTypesResponse {
  company_id: number;
  country_code: string;
  company_types: SupportedCompanyType[];
  company_organisation_form: string | null;
  company_supported: boolean | null;
}

export interface SyncAllAccountItem {
  connected_account_id: number;
  company_bank_account_id: number | null;
  account_name: string | null;
  account_number: string | null;
  status: 'synced' | 'skipped' | 'error';
  statement_id: number | null;
  from_date: string | null;
  to_date: string | null;
  lines_new: number;
  lines_known: number;
  skipped_unbooked: number;
  booked_balance: string | null;
  available_balance: string | null;
  balance_currency: string | null;
  auto_settled_invoices_count?: number;
  auto_settled_supplier_invoices_count?: number;
  error_code: string | null;
  error_detail: string | null;
}

export interface SyncAllAccountsResponse {
  company_id: number;
  accounts_synced: number;
  accounts_skipped: number;
  accounts_failed: number;
  total_lines_new: number;
  total_lines_known: number;
  kid_invoice_matches_count: number;
  auto_settled_invoices_count?: number;
  auto_settled_supplier_invoices_count?: number;
  results: SyncAllAccountItem[];
}

export interface RegisterConnectedBankAccountPayload {
  label?: string | null;
  ledger_account_number?: string | null;
  is_primary?: boolean | null;
}

export interface RegisterConnectedBankAccountResponse {
  company_id: number;
  created: boolean;
  connected_account: ConnectedBankAccount;
  bank_account_id: number;
  account_number: string;
  label: string;
  ledger_account_number: string | null;
  currency: string;
  is_primary: boolean;
  iban: string | null;
  bic: string | null;
}

export interface ConnectedAccountEntryDetailsResponse {
  company_id: number;
  connected_account_id: number;
  transaction_id: string;
  status: string | null;
  type: string | null;
  amount: string | null;
  currency: string;
  booking_date: string | null;
  value_date: string | null;
  purpose_text: string | null;
  remittance_reference: string | null;
  remittance_unstructured: string[];
  creditor: Record<string, unknown> | null;
  debtor: Record<string, unknown> | null;
  end_to_end_id: string | null;
  details: Record<string, unknown>;
}

export interface ArchivedPaymentProofResponse {
  company_id: number;
  instruction_id: number;
  document_id: number;
  title: string;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
  uploaded_at: string;
  uploaded_by_user_id: number | null;
  uploaded_by_name: string | null;
  ztl_request_id: string | null;
}

export interface DeactivateZtlSubscriptionResponse {
  company_id: number;
  country_code: string;
  organization_number: string;
  remote_cancelled: boolean;
  onboardings_updated: number;
  consents_revoked: number;
  ztl_request_id: string | null;
}

export function getOpenBankingStatus(companyId: number): Promise<OpenBankingStatusResponse> {
  return request<OpenBankingStatusResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling`,
  );
}

export function getOpenBankingOverview(companyId: number): Promise<OpenBankingOverviewResponse> {
  return request<OpenBankingOverviewResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/oversikt`,
  );
}

export function listSupportedBanks(
  companyId: number,
  country: 'NO' | 'SE' | 'DK' = 'NO',
): Promise<SupportedBank[]> {
  return request<SupportedBank[]>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/banker?land=${encodeURIComponent(country)}`,
  );
}

export function getCrossBorderRequirements(
  companyId: number,
  countryCode?: string,
): Promise<CrossBorderRequirementsResponse> {
  const qs = countryCode ? `?mottakerland=${encodeURIComponent(countryCode)}` : '';
  return request<CrossBorderRequirementsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/valuta-krav${qs}`,
  );
}

export function getOpenBankingOnboarding(
  companyId: number,
  refresh = false,
): Promise<BankOnboarding | null> {
  return request<BankOnboarding | null>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/onboarding?oppdater=${refresh ? 'true' : 'false'}`,
  );
}

export function startOpenBankingOnboarding(
  companyId: number,
  payload: {
    redirect_url?: string | null;
    country_code?: 'NO' | 'SE' | 'DK';
    organization_number_override?: string | null;
    ais_only?: boolean;
  },
): Promise<BankOnboarding> {
  return json<BankOnboarding>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/onboarding`,
    'POST',
    payload,
  );
}

export function cancelOpenBankingOnboarding(companyId: number): Promise<BankOnboarding> {
  return request<BankOnboarding>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/onboarding/avbryt`,
    { method: 'POST' },
  );
}

export function enableInternationalPayments(
  companyId: number,
  redirectUrl: string,
): Promise<BankOnboarding> {
  return json<BankOnboarding>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/onboarding/utland`,
    'POST',
    { redirect_url: redirectUrl },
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

export function getOpenBankingConsent(
  companyId: number,
  consentId: number,
  refresh = true,
): Promise<BankConsentDetail> {
  return request<BankConsentDetail>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/samtykke/${consentId}?oppdater=${refresh ? 'true' : 'false'}`,
  );
}

export function revokeOpenBankingConsent(
  companyId: number,
  consentId: number,
): Promise<BankConsentDetail> {
  return request<BankConsentDetail>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/samtykke/${consentId}`,
    { method: 'DELETE' },
  );
}

export function listConnectedBankAccounts(
  companyId: number,
  refresh = false,
): Promise<ConnectedBankAccount[]> {
  return request<ConnectedBankAccount[]>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer?oppdater=${refresh ? 'true' : 'false'}`,
  );
}

export function fetchConnectedAccountBalance(
  companyId: number,
  connectedAccountId: number,
): Promise<ConnectedBankAccount> {
  return request<ConnectedBankAccount>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer/${connectedAccountId}/saldo`,
  );
}

export function syncConnectedAccountTransactions(
  companyId: number,
  connectedAccountId: number,
  payload: { from_date?: string | null; to_date?: string | null } = {},
): Promise<SyncAccountTransactionsResponse> {
  return json<SyncAccountTransactionsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer/${connectedAccountId}/synkroniser`,
    'POST',
    payload,
  );
}

export function listPsd2Payments(
  companyId: number,
  limit = 100,
): Promise<Psd2PaymentInstruction[]> {
  return request<Psd2PaymentInstruction[]>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger?limit=${encodeURIComponent(String(limit))}`,
  );
}

export function getPsd2PaymentStatus(
  companyId: number,
  instructionId: number,
  refresh = true,
): Promise<Psd2PaymentInstruction> {
  return request<Psd2PaymentInstruction>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}?oppdater=${refresh ? 'true' : 'false'}`,
  );
}

export function initiatePsd2Payments(
  companyId: number,
  payload: InitiatePsd2PaymentsPayload,
): Promise<InitiatePsd2PaymentsResponse> {
  return json<InitiatePsd2PaymentsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger`,
    'POST',
    payload,
  );
}

export function initiatePsd2Payroll(
  companyId: number,
  payload: InitiatePsd2PayrollPayload,
): Promise<InitiatePsd2PayrollResponse> {
  return json<InitiatePsd2PayrollResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/lonn`,
    'POST',
    payload,
  );
}

export interface InitiatePsd2SupplierInvoicesPayload {
  supplier_invoice_ids: number[];
  amounts?: Record<string, string>;
  creditor_accounts?: Record<string, string>;
  creditor_bics?: Record<string, string>;
  creditor_countries?: Record<string, string>;
  messages?: Record<string, string>;
  use_message_instead_of_kid?: number[];
  due_date?: string | null;
  connected_account_id?: number | null;
  consent_id?: number | null;
}

export function initiatePsd2SupplierInvoices(
  companyId: number,
  payload: InitiatePsd2SupplierInvoicesPayload,
): Promise<InitiatePsd2PaymentsResponse> {
  return json<InitiatePsd2PaymentsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/leverandorfakturaer`,
    'POST',
    payload,
  );
}

export interface InitiatePsd2PayrollRunPayload {
  due_date?: string | null;
  include_forskuddstrekk?: boolean;
  forskuddstrekk_kid?: string | null;
  forskuddstrekk_due_date?: string | null;
  connected_account_id?: number | null;
  consent_id?: number | null;
}

export interface InitiatePsd2PayrollRunResponse {
  company_id: number;
  payroll_instruction: Psd2PaymentInstruction | null;
  international_instructions: Psd2PaymentInstruction[];
  forskuddstrekk_instruction: Psd2PaymentInstruction | null;
  requires_separate_sca: boolean;
  timing_note: string | null;
  warnings: string[];
}

export function initiatePsd2PayrollRun(
  companyId: number,
  payrollRunId: number,
  payload: InitiatePsd2PayrollRunPayload = {},
): Promise<InitiatePsd2PayrollRunResponse> {
  return json<InitiatePsd2PayrollRunResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/lonnskjoringer/${payrollRunId}`,
    'POST',
    payload,
  );
}

export interface InitiatePsd2MvaFilingPayload {
  due_date?: string | null;
  amount?: string | null;
  connected_account_id?: number | null;
  consent_id?: number | null;
}

export function initiatePsd2MvaFiling(
  companyId: number,
  filingId: number,
  payload: InitiatePsd2MvaFilingPayload = {},
): Promise<InitiatePsd2PaymentsResponse> {
  return json<InitiatePsd2PaymentsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/mva/${filingId}`,
    'POST',
    payload,
  );
}

export interface InitiatePsd2TaxClaimPayload {
  creditor_account: string;
  amount: string;
  due_date: string;
  kid?: string | null;
  description?: string | null;
  creditor_name?: string;
  purpose_code?: 'TAXS' | 'VATX';
  connected_account_id?: number | null;
  consent_id?: number | null;
}

export function initiatePsd2TaxClaim(
  companyId: number,
  payload: InitiatePsd2TaxClaimPayload,
): Promise<InitiatePsd2PaymentsResponse> {
  return json<InitiatePsd2PaymentsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/skattekrav`,
    'POST',
    payload,
  );
}

export function approvePsd2Payments(
  companyId: number,
  payload: {
    instruction_ids: number[];
    callback_url: string;
    preferred_sca_method?: 'Redirect' | 'Qr';
    fx_terms_accepted?: boolean;
  },
): Promise<ApprovePsd2PaymentsResponse> {
  return json<ApprovePsd2PaymentsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/godkjenn`,
    'POST',
    payload,
  );
}

export function refreshPsd2FxQuote(
  companyId: number,
  instructionId: number,
): Promise<Psd2PaymentInstruction> {
  return request<Psd2PaymentInstruction>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}/oppdater-kurs`,
    { method: 'POST' },
  );
}

export function cancelPsd2Payment(
  companyId: number,
  instructionId: number,
  payload: {
    callback_url: string;
    preferred_sca_method?: 'Redirect' | 'Qr';
    confirm_fx_cancellation_fee?: boolean;
  },
): Promise<CancelPsd2PaymentResponse> {
  return json<CancelPsd2PaymentResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}/avbryt`,
    'POST',
    payload,
  );
}

export function getSupportedCompanyTypes(
  companyId: number,
  country: 'NO' | 'SE' | 'DK' = 'NO',
): Promise<SupportedCompanyTypesResponse> {
  return request<SupportedCompanyTypesResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/selskapstyper?land=${encodeURIComponent(country)}`,
  );
}

export function updateConsentAutoSync(
  companyId: number,
  consentId: number,
  autoSyncEnabled: boolean,
): Promise<BankConsentDetail> {
  return json<BankConsentDetail>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/samtykke/${consentId}/autosynk`,
    'PATCH',
    { auto_sync_enabled: autoSyncEnabled },
  );
}

export function syncAllOpenBankingAccounts(
  companyId: number,
  payload: {
    from_date?: string | null;
    to_date?: string | null;
    only_if_stale_minutes?: number | null;
  } = {},
): Promise<SyncAllAccountsResponse> {
  return json<SyncAllAccountsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/synkroniser-alle`,
    'POST',
    payload,
  );
}

export function registerConnectedBankAccount(
  companyId: number,
  connectedAccountId: number,
  payload: RegisterConnectedBankAccountPayload = {},
): Promise<RegisterConnectedBankAccountResponse> {
  return json<RegisterConnectedBankAccountResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer/${connectedAccountId}/registrer-bankkonto`,
    'POST',
    payload,
  );
}

export function getConnectedAccountEntryDetails(
  companyId: number,
  connectedAccountId: number,
  transactionId: string,
): Promise<ConnectedAccountEntryDetailsResponse> {
  return request<ConnectedAccountEntryDetailsResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer/${connectedAccountId}/transaksjoner/${encodeURIComponent(transactionId)}/detaljer`,
  );
}

export function downloadPsd2PaymentProofPdf(
  companyId: number,
  instructionId: number,
): Promise<Blob> {
  return requestBlob(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}/kvittering.pdf`,
  );
}

export function archivePsd2PaymentProofPdf(
  companyId: number,
  instructionId: number,
): Promise<ArchivedPaymentProofResponse> {
  return request<ArchivedPaymentProofResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}/arkiver-kvittering`,
    { method: 'POST' },
  );
}

export interface BookPsd2PaymentPayload {
  paid_on?: string | null;
  cashflow_type_code?: string | null;
  note?: string | null;
}

export interface BookPsd2PaymentResponse {
  company_id: number;
  instruction: Psd2PaymentInstruction;
  voucher_id: number;
  voucher_no: string;
  booked_on: string;
  linked_bank_line_id: number | null;
}

export function bookPsd2PaymentInstruction(
  companyId: number,
  instructionId: number,
  payload: BookPsd2PaymentPayload = {},
): Promise<BookPsd2PaymentResponse> {
  return json<BookPsd2PaymentResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}/bokfor`,
    'POST',
    payload,
  );
}

export function deactivateZtlSubscription(
  companyId: number,
  countryCode: 'NO' | 'SE' | 'DK' = 'NO',
): Promise<DeactivateZtlSubscriptionResponse> {
  return json<DeactivateZtlSubscriptionResponse>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/abonnement/avslutt`,
    'POST',
    { country_code: countryCode },
  );
}

export function getPsd2FeeStatus(companyId: number, limit = 50): Promise<Psd2FeeStatus> {
  return request<Psd2FeeStatus>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/gebyr?grense=${encodeURIComponent(String(limit))}`,
  );
}

export function acceptPsd2FeeAgreement(
  companyId: number,
  termsVersion: string,
  billingEmail?: string | null,
): Promise<Psd2FeeStatus> {
  const payload: { accepted: true; terms_version: string; billing_email?: string | null } = {
    accepted: true,
    terms_version: termsVersion,
  };
  if (billingEmail !== undefined) {
    payload.billing_email = billingEmail;
  }
  return json<Psd2FeeStatus>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/gebyravtale`,
    'POST',
    payload,
  );
}

export function revokePsd2FeeAgreement(companyId: number): Promise<Psd2FeeStatus> {
  return json<Psd2FeeStatus>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/gebyravtale`,
    'POST',
    { accepted: false },
  );
}

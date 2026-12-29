/**
 * Typed Open Banking / PSD2 client functions for `/api/v1/companies/{id}/betalinger/bankkobling/...`.
 *
 * Extracted from `../api_bank_payments.ts` behind its barrel re-export so both
 * modules stay well within the file-size cap while keeping every existing
 * import path intact.
 */

import { json, request, requestBlob } from '../api';
import type {
  ApprovePsd2PaymentsResponse,
  ArchivedPaymentProofResponse,
  BankConsent,
  BankConsentDetail,
  BankOnboarding,
  CancelPsd2PaymentResponse,
  ConnectedAccountEntryDetailsResponse,
  ConnectedBankAccount,
  CrossBorderRequirementsResponse,
  DeactivateZtlSubscriptionResponse,
  InitiateConsentPayload,
  InitiatePsd2PaymentsPayload,
  InitiatePsd2PaymentsResponse,
  InitiatePsd2PayrollPayload,
  InitiatePsd2PayrollResponse,
  OpenBankingOverviewResponse,
  OpenBankingStatusResponse,
  Psd2FeeStatus,
  Psd2PaymentInstruction,
  RegisterConnectedBankAccountPayload,
  RegisterConnectedBankAccountResponse,
  SupportedBank,
  SupportedCompanyTypesResponse,
  SyncAccountTransactionsResponse,
  SyncAllAccountsResponse,
} from '../api_bank_payments';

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
  if (refresh) {
    return request<BankOnboarding | null>(
      `/api/v1/companies/${companyId}/betalinger/bankkobling/onboarding/oppdater`,
      { method: 'POST' },
    );
  }
  return request<BankOnboarding | null>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/onboarding`,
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
  if (refresh) {
    return request<BankConsentDetail>(
      `/api/v1/companies/${companyId}/betalinger/bankkobling/samtykke/${consentId}/oppdater`,
      { method: 'POST' },
    );
  }
  return request<BankConsentDetail>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/samtykke/${consentId}`,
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
  if (refresh) {
    return request<ConnectedBankAccount[]>(
      `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer/oppdater`,
      { method: 'POST' },
    );
  }
  return request<ConnectedBankAccount[]>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer`,
  );
}

export function fetchConnectedAccountBalance(
  companyId: number,
  connectedAccountId: number,
  refresh = true,
): Promise<ConnectedBankAccount> {
  if (refresh) {
    return request<ConnectedBankAccount>(
      `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer/${connectedAccountId}/saldo/oppdater`,
      { method: 'POST' },
    );
  }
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
  if (refresh) {
    return request<Psd2PaymentInstruction>(
      `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}/oppdater`,
      { method: 'POST' },
    );
  }
  return request<Psd2PaymentInstruction>(
    `/api/v1/companies/${companyId}/betalinger/bankkobling/betalinger/${instructionId}`,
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
    callback_url?: string | null;
    preferred_sca_method?: 'Redirect' | 'Qr';
    confirm_fx_cancellation_fee?: boolean;
    confirm_dismiss_unconfirmed?: boolean;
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
  refresh = false,
): Promise<ConnectedAccountEntryDetailsResponse> {
  const base = `/api/v1/companies/${companyId}/betalinger/bankkobling/kontoer/${connectedAccountId}/transaksjoner/${encodeURIComponent(transactionId)}/detaljer`;
  if (refresh) {
    return request<ConnectedAccountEntryDetailsResponse>(`${base}/oppdater`, { method: 'POST' });
  }
  return request<ConnectedAccountEntryDetailsResponse>(base);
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

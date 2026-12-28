import { json, request } from './core';
import type { Violation } from './faktura';

export type MvaRegistrationStatus =
  | 'under_grense'
  | 'naermer_seg'
  | 'passert'
  | 'registrert'
  | 'ikke_aktuelt';

export interface EtterfakturaCandidate {
  document_id: number;
  document_number: string;
  issue_date: string;
  delivery_date: string | null;
  buyer_name: string;
  currency_code: string;
  net_amount: string;
  already_paid: string;
  estimated_vat_25: string;
  is_crossing_invoice: boolean;
}

export interface CompletedEtterfaktura {
  original_document_id: number;
  original_document_number: string | null;
  replacement_document_id: number;
  replacement_document_number: string;
  issue_date: string;
  buyer_name: string;
  currency_code: string;
  net_amount: string;
  vat_amount: string;
  gross_amount: string;
}

export interface RetroactiveCandidate {
  source_transaction_id: number;
  voucher_no: string;
  occurred_on: string;
  account_number: string;
  account_description: string;
  description: string;
  gross_amount: string;
  suggested_tax_code: string;
  suggested_vat_amount: string;
}

export interface RetroactiveClaimItem {
  id: number;
  source_transaction_id: number | null;
  account_number: string;
  tax_code: string;
  vat_amount: string;
  original_gross_amount: string | null;
  description: string;
}

export interface RetroactiveClaimVoucher {
  company_id: number;
  id: number;
  voucher_no: string;
  occurred_on: string;
  description: string;
  total_vat: string;
  item_count: number;
  is_reversal: boolean;
  reversed_by_id: number | null;
  items: RetroactiveClaimItem[];
}

export interface MvaRegistrationChecklistStep {
  key: 'threshold' | 'register' | 'etterfakturering' | 'tilbakegaaende' | string;
  title: string;
  detail: string;
  done: boolean;
  action_needed: boolean;
}

export interface ExcludedIncomeBreakdownItem {
  reason_code: string;
  account_number: string;
  account_name: string;
  tax_code: string | null;
  journal_code: string;
  entry_count: number;
  amount: string;
  voucher_ids: number[];
  voucher_numbers: string[];
  reclassify_hint: string;
}

export interface MvaRegistrationOverview {
  company_id: number;
  as_of: string;
  window_start: string;
  window_end: string;
  status: MvaRegistrationStatus;
  show_on_home: boolean;
  vat_registered: boolean;
  vat_registered_from: string | null;
  suggested_registered_from: string | null;
  threshold_amount: string;
  charitable_threshold: boolean;
  goal_hidden: boolean;
  rolling_12m_turnover: string;
  booked_taxable_turnover_12m?: string;
  total_taxable_turnover_12m?: string;
  excluded_income_12m: string;
  excluded_income_breakdown?: ExcludedIncomeBreakdownItem[];
  external_prior_turnover_amount?: string | null;
  external_prior_turnover_as_of?: string | null;
  external_prior_turnover_note?: string | null;
  external_prior_turnover_applied?: string;
  includes_external_prior_turnover?: boolean;
  external_prior_turnover_expired?: boolean;
  external_prior_turnover_disclaimer?: string | null;
  remaining_amount: string;
  progress_percent: number;
  crossed_on: string | null;
  crossing_voucher_id: number | null;
  crossing_invoice_id: number | null;
  crossing_invoice_number: string | null;
  draft_invoices_count: number;
  draft_invoices_total: string;
  projected_with_drafts: string;
  draft_would_cross: boolean;
  etterfakturering_candidates: EtterfakturaCandidate[];
  completed_etterfakturaer: CompletedEtterfaktura[];
  retroactive_window_start: string;
  retroactive_window_end: string;
  retroactive_candidates: RetroactiveCandidate[];
  estimated_recoverable_vat: string;
  retroactive_claims: RetroactiveClaimVoucher[];
  total_claimed_vat: string;
  suggested_melding_merknad: string | null;
  checklist: MvaRegistrationChecklistStep[];
  skatteetaten_url: string;
}

export interface UpdateMvaGoalRequest {
  goal_hidden?: boolean;
  charitable_threshold?: boolean;
}

export interface UpdateExternalPriorTurnoverRequest {
  amount?: string | null;
  as_of?: string | null;
  note?: string | null;
}

export interface ActivateMvaRegistrationRequest {
  vat_registered_from: string;
  vat_period_type?: string | null;
  vat_category?: string | null;
}

export interface EtterfakturaRequest {
  document_id: number;
  tax_code?: string;
  line_tax_codes?: Record<number, string> | null;
  issue_date?: string | null;
  due_date?: string | null;
  note?: string | null;
}

export interface EtterfakturaLinePreview {
  line_no: number;
  description: string;
  tax_code: string;
  tax_rate: string;
  net_amount: string;
  vat_amount: string;
  gross_amount: string;
}

export interface EtterfakturaPreview {
  company_id: number;
  original_document_id: number;
  original_document_number: string;
  original_issue_date: string;
  buyer_name: string;
  currency_code: string;
  original_gross_amount: string;
  already_paid_amount: string;
  already_paid_nok: string;
  payments_to_transfer_count: number;
  next_credit_note_number: string;
  next_invoice_number: string;
  issue_date: string;
  due_date: string;
  new_net_total: string;
  new_vat_total: string;
  new_gross_total: string;
  remaining_to_pay: string;
  note_preview: string;
  lines: EtterfakturaLinePreview[];
  warnings: Violation[];
  blocking: Violation[];
  can_proceed: boolean;
}

export interface EtterfakturaExecuteResponse {
  company_id: number;
  original_document_id: number;
  original_document_number: string;
  credit_note_id: number;
  credit_note_number: string;
  replacement_document_id: number;
  replacement_document_number: string;
  transferred_payment_amount: string;
  transferred_payment_nok: string;
  payment_transfer_voucher_id: number | null;
}

export interface RetroactiveItemInput {
  account_number: string;
  tax_code: string;
  vat_amount: string;
  description?: string;
  source_transaction_id?: number | null;
  original_gross_amount?: string | null;
}

export interface CreateRetroactiveClaimRequest {
  occurred_on: string;
  description?: string;
  items: RetroactiveItemInput[];
}

export const getMvaRegistration = (
  companyId: number,
  dato?: string,
): Promise<MvaRegistrationOverview> => {
  const qs = dato ? `?dato=${encodeURIComponent(dato)}` : '';
  return request<MvaRegistrationOverview>(
    `/api/v1/companies/${companyId}/mva/registrering${qs}`,
  );
};

export const updateMvaGoalSettings = (
  companyId: number,
  payload: UpdateMvaGoalRequest,
): Promise<MvaRegistrationOverview> =>
  json<MvaRegistrationOverview>(
    `/api/v1/companies/${companyId}/mva/registrering/maal`,
    'PATCH',
    payload,
  );

export const updateMvaExternalPriorTurnover = (
  companyId: number,
  payload: UpdateExternalPriorTurnoverRequest,
): Promise<MvaRegistrationOverview> =>
  json<MvaRegistrationOverview>(
    `/api/v1/companies/${companyId}/mva/registrering/ekstern-omsetning`,
    'PUT',
    payload,
  );

export const activateMvaRegistration = (
  companyId: number,
  payload: ActivateMvaRegistrationRequest,
): Promise<MvaRegistrationOverview> =>
  json<MvaRegistrationOverview>(
    `/api/v1/companies/${companyId}/mva/registrering/aktiver`,
    'POST',
    payload,
  );

export const previewEtterfakturering = (
  companyId: number,
  payload: EtterfakturaRequest,
): Promise<EtterfakturaPreview> =>
  json<EtterfakturaPreview>(
    `/api/v1/companies/${companyId}/mva/registrering/etterfakturer/forhandsvis`,
    'POST',
    payload,
  );

export const executeEtterfakturering = (
  companyId: number,
  payload: EtterfakturaRequest,
): Promise<EtterfakturaExecuteResponse> =>
  json<EtterfakturaExecuteResponse>(
    `/api/v1/companies/${companyId}/mva/registrering/etterfakturer`,
    'POST',
    payload,
  );

export const createRetroactiveClaim = (
  companyId: number,
  payload: CreateRetroactiveClaimRequest,
): Promise<RetroactiveClaimVoucher> =>
  json<RetroactiveClaimVoucher>(
    `/api/v1/companies/${companyId}/mva/registrering/tilbakegaaende`,
    'POST',
    payload,
  );

export const reverseRetroactiveClaim = (
  companyId: number,
  retroactiveId: number,
): Promise<RetroactiveClaimVoucher> =>
  request<RetroactiveClaimVoucher>(
    `/api/v1/companies/${companyId}/mva/registrering/tilbakegaaende/${retroactiveId}/reversering`,
    {
      method: 'POST',
    },
  );

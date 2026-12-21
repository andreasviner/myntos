/**
 * Typed API client for recurring invoice templates (faste fakturaer / abonnement),
 * live previews (JSON + A4 PDF), execution history, and immediate runs.
 */
import { reportClientError } from '../clienterrors';
import { applyLanguageHeader } from '../i18n';
import { activeCompanyId } from '../tenant';
import { API_BASE_URL, json, request, WrongCompanyError } from './core';
import type { KiLevel } from './ki';
import type {
  Faktura,
  InvoiceLanguage,
  InvoiceLine,
  LinePayload,
  PdfStyle,
  RecurringInterval,
  TaxSubtotal,
  Violation,
} from './faktura';

export type RecurringAutomationMode = 'manuell' | 'auto_utkast' | 'auto_send';
export type RecurringDeliveryChannel = 'auto' | 'ehf' | 'epost' | 'ehf_og_epost' | 'ingen';
export type RecurringRunStatus = 'utkast' | 'utstedt' | 'sendt' | 'delvis_sendt' | 'feilet';
export type RecurringRunTrigger = 'manuell' | 'automatisk';

export interface RecurringInvoice {
  id: number;
  party_id: number;
  party_name: string;
  party_orgnr?: string | null;
  title: string;
  interval: RecurringInterval;
  next_issue_date: string;
  end_date: string | null;
  payment_terms_days: number;
  language: InvoiceLanguage;
  pdf_style?: PdfStyle | null;
  currency_code?: string;
  bank_account_id?: number | null;
  payment_reference_auto?: boolean | null;
  buyer_is_business?: boolean;
  reverse_charge?: boolean;
  delivery_place: string | null;
  buyer_reference: string | null;
  order_reference: string | null;
  project_reference?: string | null;
  note: string | null;
  document_discount_percent: string;
  document_discount_amount: string;
  lines: LinePayload[];
  automation_mode: RecurringAutomationMode;
  delivery_channel: RecurringDeliveryChannel;
  recipient_email: string | null;
  bcc_email?: string | null;
  email_subject: string | null;
  email_message: string | null;
  include_share_link: boolean;
  active: boolean;
  last_generated_at: string | null;
  last_sent_at: string | null;
  last_run_status: RecurringRunStatus | null;
  last_run_error: string | null;
  last_document_id: number | null;
  failure_count: number;
  created_at: string;
  updated_at: string;
}

export interface RecurringInvoicePayload {
  party_id?: number;
  title?: string;
  interval?: RecurringInterval;
  next_issue_date?: string;
  end_date?: string | null;
  payment_terms_days?: number;
  language?: InvoiceLanguage;
  pdf_style?: PdfStyle | null;
  currency_code?: string;
  bank_account_id?: number | null;
  payment_reference_auto?: boolean | null;
  buyer_is_business?: boolean;
  reverse_charge?: boolean;
  delivery_place?: string | null;
  buyer_reference?: string | null;
  order_reference?: string | null;
  project_reference?: string | null;
  note?: string | null;
  document_discount_percent?: string;
  document_discount_amount?: string;
  lines?: LinePayload[];
  automation_mode?: RecurringAutomationMode;
  delivery_channel?: RecurringDeliveryChannel;
  recipient_email?: string | null;
  bcc_email?: string | null;
  email_subject?: string | null;
  email_message?: string | null;
  include_share_link?: boolean;
  active?: boolean;
}

export interface RecurringPreviewPayload extends RecurringInvoicePayload {
  party_id: number;
  next_issue_date: string;
  lines: LinePayload[];
}

export interface RecurringUpcomingRun {
  issue_date: string;
  due_date: string;
  period_label: string;
  is_final: boolean;
}

export interface RecurringDeliveryPreview {
  automation_mode: RecurringAutomationMode;
  delivery_channel: RecurringDeliveryChannel;
  peppol_configured: boolean;
  company_peppol_verified: boolean;
  buyer_can_receive_ehf: boolean | null;
  eea_email_configured: boolean;
  will_send_ehf: boolean;
  will_send_email: boolean;
  from_email: string | null;
  reply_to: string | null;
  recipient_email: string | null;
  bcc_email?: string | null;
  email_subject: string | null;
  email_text_body: string | null;
  email_html_body?: string | null;
  pdf_filename: string;
  include_share_link: boolean;
  summary: string;
  blockers: string[];
  warnings: string[];
}

export interface RecurringPreviewResponse {
  buyer_name: string;
  buyer_orgnr: string | null;
  buyer_address_line: string | null;
  buyer_postal_code: string | null;
  buyer_city: string | null;
  buyer_country: string;
  buyer_is_business: boolean;
  seller_bank_account: string | null;
  preview_document_number: string;
  preview_payment_reference: string | null;
  issue_date: string;
  delivery_date: string;
  due_date: string;
  currency_code: string;
  language: InvoiceLanguage;
  pdf_style: PdfStyle;
  buyer_reference: string | null;
  order_reference: string | null;
  project_reference: string | null;
  note: string | null;
  lines: InvoiceLine[];
  subtotals: TaxSubtotal[];
  line_total: string;
  allowance_total: string;
  net_total: string;
  vat_total: string;
  gross_total: string;
  markings: string[];
  violations: Violation[];
  delivery: RecurringDeliveryPreview;
  upcoming: RecurringUpcomingRun[];
  can_auto_send: boolean;
}

export interface RecurringRun {
  id: number;
  recurring_invoice_id: number;
  sales_document_id: number | null;
  document_number: string | null;
  scheduled_for: string;
  trigger: RecurringRunTrigger;
  status: RecurringRunStatus;
  delivery_summary: string | null;
  error_message: string | null;
  executed_at: string;
}

export interface GeneratedRecurringResult {
  draft: Faktura;
  template: RecurringInvoice;
}

export interface ExecutedRecurringResult {
  document: Faktura;
  template: RecurringInvoice;
  run: RecurringRun;
}

export const listRecurringInvoices = (
  companyId: number,
  activeOnly = false,
): Promise<RecurringInvoice[]> => {
  const qs = activeOnly ? '?active_only=true' : '';
  return request<RecurringInvoice[]>(`/api/v1/companies/${companyId}/faste-fakturaer${qs}`);
};

export const createRecurringInvoice = (
  companyId: number,
  payload: RecurringInvoicePayload & {
    party_id: number;
    title: string;
    interval: RecurringInterval;
    next_issue_date: string;
    lines: LinePayload[];
  },
): Promise<RecurringInvoice> =>
  json<RecurringInvoice>(`/api/v1/companies/${companyId}/faste-fakturaer`, 'POST', payload);

export const updateRecurringInvoice = (
  companyId: number,
  recurringId: number,
  payload: RecurringInvoicePayload,
): Promise<RecurringInvoice> =>
  json<RecurringInvoice>(
    `/api/v1/companies/${companyId}/faste-fakturaer/${recurringId}`,
    'PATCH',
    payload,
  );

export const deleteRecurringInvoice = (companyId: number, recurringId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/faste-fakturaer/${recurringId}`, {
    method: 'DELETE',
  });

export const generateRecurringDraft = (
  companyId: number,
  recurringId: number,
): Promise<GeneratedRecurringResult> =>
  request<GeneratedRecurringResult>(
    `/api/v1/companies/${companyId}/faste-fakturaer/${recurringId}/generer`,
    { method: 'POST' },
  );

export const generateDueRecurringDrafts = (
  companyId: number,
): Promise<GeneratedRecurringResult[]> =>
  request<GeneratedRecurringResult[]>(
    `/api/v1/companies/${companyId}/faste-fakturaer/generer-forfalte`,
    { method: 'POST' },
  );

export const executeRecurringInvoice = (
  companyId: number,
  recurringId: number,
): Promise<ExecutedRecurringResult> =>
  request<ExecutedRecurringResult>(
    `/api/v1/companies/${companyId}/faste-fakturaer/${recurringId}/kjor`,
    { method: 'POST' },
  );

export const listRecurringRuns = (
  companyId: number,
  recurringId: number,
  limit = 50,
): Promise<RecurringRun[]> =>
  request<RecurringRun[]>(
    `/api/v1/companies/${companyId}/faste-fakturaer/${recurringId}/historikk?limit=${limit}`,
  );

export const previewRecurringPayload = (
  companyId: number,
  payload: RecurringPreviewPayload,
): Promise<RecurringPreviewResponse> =>
  json<RecurringPreviewResponse>(
    `/api/v1/companies/${companyId}/faste-fakturaer/forhandsvis`,
    'POST',
    payload,
  );

export const previewSavedRecurring = (
  companyId: number,
  recurringId: number,
): Promise<RecurringPreviewResponse> =>
  request<RecurringPreviewResponse>(
    `/api/v1/companies/${companyId}/faste-fakturaer/${recurringId}/forhandsvis`,
  );

export const fetchRecurringPayloadPreviewPdf = async (
  companyId: number,
  payload: RecurringPreviewPayload,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/faste-fakturaer/forhandsvis-pdf?inline=1`;
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    reportClientError(
      'wrong_company',
      new WrongCompanyError('Recurring PDF preview blocked across company boundary', active, companyId),
    );
    return null;
  }
  try {
    const headers = new Headers({ 'Content-Type': 'application/json' });
    applyLanguageHeader(headers);
    const response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      cache: 'no-store',
      headers,
      body: JSON.stringify(payload),
    });
    const type = response.headers.get('Content-Type') ?? '';
    if (!response.ok || !type.startsWith('application/pdf')) return null;
    return await response.blob();
  } catch {
    return null;
  }
};

export interface RecurringMissingField {
  field: string;
  part: 1 | 2 | 3;
  label: string;
  reason: string;
  required: boolean;
  line_index: number | null;
  party_id: number | null;
}

export interface RecurringDraftCustomer {
  party_id: number | null;
  party_match: 'orgnr' | 'navn' | 'delvis' | null;
  name: string | null;
  orgnr: string | null;
  recipient_email: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  needs_creation: boolean;
}

export interface RecurringDraftLine {
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string | null;
  tax_code: string | null;
  tax_clarification_reason?: string | null;
  discount_percent: string;
}

export interface RecurringFakturaDraft {
  title: string | null;
  interval: RecurringInterval | null;
  next_issue_date: string | null;
  end_date: string | null;
  automation_mode: 'auto_utkast' | 'auto_send' | null;
  delivery_channel: RecurringDeliveryChannel | null;
  bcc_email?: string | null;
  email_subject: string | null;
  email_message: string | null;
  include_share_link: boolean | null;
  customers: RecurringDraftCustomer[];
  payment_terms_days: number | null;
  currency_code: string | null;
  language: InvoiceLanguage | null;
  note: string | null;
  delivery_place: string | null;
  buyer_reference: string | null;
  order_reference: string | null;
  project_reference: string | null;
  document_discount_percent: string | null;
  document_discount_amount: string | null;
  reverse_charge: boolean | null;
  payment_reference_auto: boolean | null;
  pdf_style: PdfStyle | null;
  lines: RecurringDraftLine[];
  filled_fields: string[];
  missing_fields: RecurringMissingField[];
  warnings: string[];
  ki_level: KiLevel | null;
}

export const fetchSavedRecurringPreviewPdf = async (
  companyId: number,
  recurringId: number,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/faste-fakturaer/${recurringId}/forhandsvis-pdf?inline=1`;
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    reportClientError(
      'wrong_company',
      new WrongCompanyError('Recurring PDF preview blocked across company boundary', active, companyId),
    );
    return null;
  }
  try {
    const headers = new Headers();
    applyLanguageHeader(headers);
    const response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      cache: 'no-store',
      headers,
    });
    const type = response.headers.get('Content-Type') ?? '';
    if (!response.ok || !type.startsWith('application/pdf')) return null;
    return await response.blob();
  } catch {
    return null;
  }
};

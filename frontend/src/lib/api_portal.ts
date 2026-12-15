/**
 * Typed API client for customer document portal (/vis-dokument/), EEA outbound
 * document email, pakkseddel PDFs, invoice extra attachments, customer groups,
 * mass draft invoicing, scheduled auto-purring plans, and inkasso exports.
 *
 * All company-scoped calls flow through `request`, `json`, and `requestBlob`
 * from `./api` so every request stays protected by Myntos's company-scope wall.
 */

import { API_BASE_URL, ApiError, json, request, requestBlob } from './api';
import { reportClientError } from './clienterrors';
import { applyLanguageHeader, t } from './i18n';

// --- Types: Share links & public portal -------------------------------------------------

export type ShareDocumentKind = 'faktura' | 'tilbud';
export type DocumentEmailKind = 'faktura' | 'tilbud' | 'purring' | 'lonnsslipp' | 'frist';
export type DocumentEmailStatus = 'sendt' | 'feilet';
export type ReminderKind = 'betalingspaminnelse' | 'purring' | 'inkassovarsel';

export interface ShareLink {
  id: number;
  company_id: number;
  document_kind: ShareDocumentKind;
  sales_document_id: number | null;
  quote_id: number | null;
  document_number: string | null;
  buyer_name: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  is_active: boolean;
  first_viewed_at: string | null;
  last_viewed_at: string | null;
  view_count: number;
  accepted_by_name: string | null;
  accepted_at: string | null;
  declined_reason: string | null;
  created_at: string;
}

export interface CreatedShareLink extends ShareLink {
  token: string;
  portal_url: string;
}

export interface CreateShareLinkPayload {
  document_kind: ShareDocumentKind;
  sales_document_id?: number | null;
  quote_id?: number | null;
  expires_in_days?: number | null;
}

export interface PublicSeller {
  name: string;
  orgnr: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  country: string;
  vat_registered: boolean;
  in_foretaksregisteret: boolean;
  email: string | null;
  phone: string | null;
  website: string | null;
}

export interface PublicBuyer {
  name: string;
  orgnr: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  country: string;
  buyer_reference: string | null;
}

export interface PublicLine {
  line_no: number;
  description: string;
  quantity: string;
  unit: string;
  unit_price: string;
  discount_percent: string;
  tax_rate_percent: string;
  net_amount: string;
  vat_amount: string;
}

export interface PublicSubtotal {
  category: string;
  rate_percent: string;
  reason: string | null;
  taxable_amount: string;
  tax_amount: string;
}

export interface PublicExtraAttachment {
  id: number;
  filename: string;
  content_type: string;
  size_bytes: number;
}

export interface PublicDocument {
  document_kind: ShareDocumentKind;
  document_number: string;
  document_subtitle: string;
  status: string;
  language: string;
  currency_code: string;
  issue_date: string | null;
  delivery_date: string | null;
  due_date: string | null;
  valid_until: string | null;
  order_reference: string | null;
  note: string | null;
  intro_text: string | null;
  terms_text: string | null;
  seller: PublicSeller;
  buyer: PublicBuyer;
  lines: PublicLine[];
  subtotals: PublicSubtotal[];
  net_total: string;
  vat_total: string;
  gross_total: string;
  payment_status: string | null;
  paid_amount: string | null;
  outstanding_amount: string | null;
  seller_bank_account: string | null;
  seller_iban: string | null;
  seller_bic: string | null;
  payment_reference: string | null;
  can_respond: boolean;
  is_expired: boolean;
  accepted_by_name: string | null;
  accepted_at: string | null;
  declined_reason: string | null;
  view_count: number;
  first_viewed_at: string | null;
  last_viewed_at: string | null;
  extra_attachments: PublicExtraAttachment[];
}

// --- Types: EEA document email ----------------------------------------------------------

export interface EeaEmailStatus {
  company_id: number;
  configured: boolean;
  provider: 'smtp' | 'http' | 'none';
  uses_cloudflare: boolean;
  guidance: string;
}

export interface DocumentEmailLogItem {
  id: number;
  company_id: number;
  document_kind: DocumentEmailKind;
  document_ref_id: number;
  recipient_email: string;
  subject: string;
  status: DocumentEmailStatus;
  error_message: string | null;
  sent_at: string;
}

export interface SendDocumentEmailPayload {
  document_kind: 'faktura' | 'tilbud' | 'purring';
  document_ref_id: number;
  recipient_email: string;
  subject?: string | null;
  message?: string | null;
  include_share_link?: boolean;
  include_pdf?: boolean;
  include_extra_attachments?: boolean;
}

export interface SendDocumentEmailResult {
  company_id: number;
  log: DocumentEmailLogItem;
  portal_url: string | null;
}

// --- Types: Invoice extra attachments ---------------------------------------------------

export interface InvoiceExtraAttachment {
  id: number;
  company_id: number;
  sales_document_id: number;
  filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  description?: string | null;
  ehf_compatible?: boolean;
  included_in_ehf?: boolean;
  created_at: string;
}

// --- Types: Customer groups & mass invoicing --------------------------------------------

export interface CustomerGroupMember {
  party_id: number;
  party_code: string;
  name: string;
  orgnr: string | null;
  city: string | null;
  added_at: string;
}

export interface CustomerGroup {
  id: number;
  company_id: number;
  name: string;
  description: string | null;
  default_payment_terms_days: number;
  member_count: number;
  members: CustomerGroupMember[];
  created_at: string;
  updated_at: string;
}

export interface MassInvoiceLineInput {
  description: string;
  quantity: string;
  unit_price: string;
  tax_code: string;
  unit_code?: string;
  discount_percent?: string;
  income_account_number?: string | null;
}

export interface MassInvoicePayload {
  due_days?: number | null;
  delivery_date?: string | null;
  delivery_place?: string | null;
  order_reference?: string | null;
  note?: string | null;
  language?: string | null;
  currency_code?: string;
  lines: MassInvoiceLineInput[];
}

export interface MassInvoiceDraftItem {
  document_id: number;
  party_id: number | null;
  buyer_name: string;
  status: string;
  due_date: string | null;
  net_total: string;
  vat_total: string;
  gross_total: string;
}

export interface MassInvoiceResult {
  company_id: number;
  group_id: number;
  group_name: string;
  draft_count: number;
  total_gross: string;
  drafts: MassInvoiceDraftItem[];
}

// --- Types: Auto-purring & inkasso export -----------------------------------------------

export interface AutoPurringPlan {
  company_id: number;
  enabled: boolean;
  reminder_days_after_due: number;
  purring_days_after_due: number;
  inkassovarsel_days_after_due: number;
  include_default_interest: boolean;
  auto_email_via_eea: boolean;
  updated_at: string | null;
}

export interface UpdateAutoPurringPlanPayload {
  enabled: boolean;
  reminder_days_after_due: number;
  purring_days_after_due: number;
  inkassovarsel_days_after_due: number;
  include_default_interest: boolean;
  auto_email_via_eea: boolean;
}

export interface DueAutoPurringItem {
  document_id: number;
  document_number: string;
  buyer_name: string;
  due_date: string;
  days_overdue: number;
  recommended_kind: ReminderKind;
  sequence_no: number;
  new_due_date: string;
  principal_amount: string;
  fee_amount: string;
  interest_amount: string;
  total_amount: string;
  allowed: boolean;
  blocking_reason: string | null;
  warnings: string[];
}

export interface AutoPurringPreview {
  company_id: number;
  as_of_date: string;
  plan: AutoPurringPlan;
  due_count: number;
  items: DueAutoPurringItem[];
}

export interface CreatedAutoPurring {
  document_id: number;
  document_number: string;
  buyer_name: string;
  reminder_id: number;
  kind: ReminderKind;
  sequence_no: number;
  fee_amount: string;
  interest_amount: string;
  total_amount: string;
  voucher_no: string | null;
  email_sent: boolean;
  email_error: string | null;
}

export interface RunAutoPurringResult {
  company_id: number;
  as_of_date: string;
  created_count: number;
  created: CreatedAutoPurring[];
  skipped_document_ids: number[];
}

export interface InkassoReminderHistory {
  sequence_no: number;
  kind: ReminderKind;
  sent_date: string;
  new_due_date: string;
  fee_amount: string;
  interest_amount: string;
}

export interface InkassoCase {
  document_id: number;
  document_number: string;
  issue_date: string | null;
  due_date: string | null;
  days_overdue: number;
  currency_code: string;
  payment_reference: string | null;
  debtor_name: string;
  debtor_orgnr: string | null;
  debtor_address_line: string | null;
  debtor_postal_code: string | null;
  debtor_city: string | null;
  debtor_country: string;
  original_amount: string;
  paid_amount: string;
  remaining_principal: string;
  booked_fees: string;
  booked_interest: string;
  accrued_unbilled_interest: string;
  statutory_interest_rate_percent: string;
  total_claim_amount: string;
  has_inkassovarsel: boolean;
  inkassovarsel_sent_date: string | null;
  inkassovarsel_deadline: string | null;
  ready_for_inkasso: boolean;
  warnings: string[];
  reminders: InkassoReminderHistory[];
}

export interface InkassoExportBundle {
  company_id: number;
  exported_at: string;
  as_of_date: string;
  creditor_name: string;
  creditor_orgnr: string | null;
  creditor_bank_account: string | null;
  creditor_iban: string | null;
  case_count: number;
  total_principal: string;
  total_fees: string;
  total_interest: string;
  total_claim: string;
  cases: InkassoCase[];
  csv_filename: string;
  csv_content: string;
}

// --- Company-scoped calls ---------------------------------------------------------------

export function listShareLinks(
  companyId: number,
  params?: { document_kind?: ShareDocumentKind; include_revoked?: boolean },
): Promise<ShareLink[]> {
  const query = new URLSearchParams();
  if (params?.document_kind) query.set('document_kind', params.document_kind);
  if (params?.include_revoked !== undefined) {
    query.set('include_revoked', String(params.include_revoked));
  }
  const qs = query.toString();
  return request<ShareLink[]>(
    `/api/v1/companies/${companyId}/utsendelse/delingslenker${qs ? `?${qs}` : ''}`,
  );
}

export function createShareLink(
  companyId: number,
  payload: CreateShareLinkPayload,
): Promise<CreatedShareLink> {
  return json<CreatedShareLink>(
    `/api/v1/companies/${companyId}/utsendelse/delingslenker`,
    'POST',
    payload,
  );
}

export function revokeShareLink(companyId: number, linkId: number): Promise<void> {
  return request<void>(`/api/v1/companies/${companyId}/utsendelse/delingslenker/${linkId}`, {
    method: 'DELETE',
  });
}

export function getEeaEmailStatus(companyId: number): Promise<EeaEmailStatus> {
  return request<EeaEmailStatus>(`/api/v1/companies/${companyId}/utsendelse/epost/status`);
}

export function sendDocumentEmail(
  companyId: number,
  payload: SendDocumentEmailPayload,
): Promise<SendDocumentEmailResult> {
  return json<SendDocumentEmailResult>(
    `/api/v1/companies/${companyId}/utsendelse/epost/send`,
    'POST',
    payload,
  );
}

export function listDocumentEmailLogs(companyId: number): Promise<DocumentEmailLogItem[]> {
  return request<DocumentEmailLogItem[]>(`/api/v1/companies/${companyId}/utsendelse/epost/logg`);
}

export function fetchInvoicePakkseddelPdf(
  companyId: number,
  documentId: number,
  includePrices = false,
): Promise<Blob> {
  const qs = includePrices ? '?vis_priser=true' : '';
  return requestBlob(
    `/api/v1/companies/${companyId}/utsendelse/faktura/${documentId}/pakkseddel.pdf${qs}`,
  );
}

export function fetchQuotePakkseddelPdf(
  companyId: number,
  quoteId: number,
  includePrices = false,
): Promise<Blob> {
  const qs = includePrices ? '?vis_priser=true' : '';
  return requestBlob(
    `/api/v1/companies/${companyId}/utsendelse/tilbud/${quoteId}/pakkseddel.pdf${qs}`,
  );
}

export function listInvoiceExtraAttachments(
  companyId: number,
  documentId: number,
): Promise<InvoiceExtraAttachment[]> {
  return request<InvoiceExtraAttachment[]>(
    `/api/v1/companies/${companyId}/utsendelse/faktura/${documentId}/vedlegg`,
  );
}

export function uploadInvoiceExtraAttachment(
  companyId: number,
  documentId: number,
  file: File,
  description?: string | null,
): Promise<InvoiceExtraAttachment> {
  const form = new FormData();
  form.append('file', file);
  const cleanDescription = description?.trim();
  if (cleanDescription) form.append('description', cleanDescription);
  return request<InvoiceExtraAttachment>(
    `/api/v1/companies/${companyId}/utsendelse/faktura/${documentId}/vedlegg`,
    { method: 'POST', body: form },
  );
}

export const invoiceExtraAttachmentUrl = (
  companyId: number,
  documentId: number,
  attachmentId: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/utsendelse/faktura/${documentId}/vedlegg/${attachmentId}`;

export function deleteInvoiceExtraAttachment(
  companyId: number,
  documentId: number,
  attachmentId: number,
): Promise<void> {
  return request<void>(
    `/api/v1/companies/${companyId}/utsendelse/faktura/${documentId}/vedlegg/${attachmentId}`,
    { method: 'DELETE' },
  );
}

export function listCustomerGroups(companyId: number): Promise<CustomerGroup[]> {
  return request<CustomerGroup[]>(`/api/v1/companies/${companyId}/utsendelse/kundegrupper`);
}

export function createCustomerGroup(
  companyId: number,
  payload: { name: string; description?: string | null; default_payment_terms_days?: number },
): Promise<CustomerGroup> {
  return json<CustomerGroup>(
    `/api/v1/companies/${companyId}/utsendelse/kundegrupper`,
    'POST',
    payload,
  );
}

export function updateCustomerGroup(
  companyId: number,
  groupId: number,
  payload: { name?: string; description?: string | null; default_payment_terms_days?: number },
): Promise<CustomerGroup> {
  return json<CustomerGroup>(
    `/api/v1/companies/${companyId}/utsendelse/kundegrupper/${groupId}`,
    'PATCH',
    payload,
  );
}

export function deleteCustomerGroup(companyId: number, groupId: number): Promise<void> {
  return request<void>(`/api/v1/companies/${companyId}/utsendelse/kundegrupper/${groupId}`, {
    method: 'DELETE',
  });
}

export function addCustomerGroupMembers(
  companyId: number,
  groupId: number,
  partyIds: number[],
): Promise<CustomerGroup> {
  return json<CustomerGroup>(
    `/api/v1/companies/${companyId}/utsendelse/kundegrupper/${groupId}/medlemmer`,
    'POST',
    { party_ids: partyIds },
  );
}

export function removeCustomerGroupMember(
  companyId: number,
  groupId: number,
  partyId: number,
): Promise<void> {
  return request<void>(
    `/api/v1/companies/${companyId}/utsendelse/kundegrupper/${groupId}/medlemmer/${partyId}`,
    { method: 'DELETE' },
  );
}

export function createMassInvoiceDrafts(
  companyId: number,
  groupId: number,
  payload: MassInvoicePayload,
): Promise<MassInvoiceResult> {
  return json<MassInvoiceResult>(
    `/api/v1/companies/${companyId}/utsendelse/kundegrupper/${groupId}/massefakturer`,
    'POST',
    payload,
  );
}

export function getAutoPurringPlan(companyId: number): Promise<AutoPurringPlan> {
  return request<AutoPurringPlan>(`/api/v1/companies/${companyId}/utsendelse/purreplan`);
}

export function updateAutoPurringPlan(
  companyId: number,
  payload: UpdateAutoPurringPlanPayload,
): Promise<AutoPurringPlan> {
  return json<AutoPurringPlan>(
    `/api/v1/companies/${companyId}/utsendelse/purreplan`,
    'PUT',
    payload,
  );
}

export function previewDueAutoPurring(companyId: number): Promise<AutoPurringPreview> {
  return request<AutoPurringPreview>(`/api/v1/companies/${companyId}/utsendelse/purreplan/forfalte`);
}

export function runDueAutoPurring(
  companyId: number,
  payload: { document_ids?: number[]; send_emails?: boolean } = {},
): Promise<RunAutoPurringResult> {
  return json<RunAutoPurringResult>(
    `/api/v1/companies/${companyId}/utsendelse/purreplan/kjor`,
    'POST',
    payload,
  );
}

export function exportInkassoBundle(
  companyId: number,
  documentIds?: number[],
): Promise<InkassoExportBundle> {
  return json<InkassoExportBundle>(
    `/api/v1/companies/${companyId}/utsendelse/inkasso/eksport`,
    'POST',
    documentIds && documentIds.length > 0 ? { document_ids: documentIds } : {},
  );
}

// --- Public unauthenticated customer portal calls ---------------------------------------

interface PublicValidationIssue {
  loc?: unknown[];
  msg?: string;
}

function publicErrorMessage(status: number, body: unknown): string {
  if (typeof body === 'object' && body !== null && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string' && detail.trim() !== '') return detail;
    // FastAPI's own request validation answers with a list of issues.
    if (Array.isArray(detail)) {
      const messages = (detail as PublicValidationIssue[])
        .map((issue) => (issue && typeof issue === 'object' ? issue.msg : undefined))
        .filter((msg): msg is string => typeof msg === 'string' && msg.trim() !== '');
      if (messages.length > 0) return messages.join('. ');
    }
  }
  if (status >= 500) {
    return t(
      'Noe gikk galt hos oss. Prøv igjen om litt.',
      'Something went wrong on our end. Please try again in a moment.',
    );
  }
  return t(`Forespørselen feilet (${status}).`, `The request failed (${status}).`);
}

async function publicFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  const headers = applyLanguageHeader(init.headers);
  const finalInit = headers === init.headers ? init : { ...init, headers };
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'omit',
      ...finalInit,
    });
  } catch {
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  const text = await response.text();
  let body: unknown = null;
  let invalidJson = false;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
      invalidJson = true;
    }
  }
  if (!response.ok) {
    const detail = publicErrorMessage(response.status, body);
    const code =
      typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
        ? (body as { code: string }).code
        : null;
    const err = new ApiError(response.status, detail, code);
    if (response.status >= 500 && body === null) {
      reportClientError('api_unexpected_5xx', err);
    }
    throw err;
  }
  if (text && invalidJson) {
    const err = new ApiError(
      response.status,
      t('Uventet svar fra serveren. Prøv igjen om litt.', 'Unexpected server response. Please try again.'),
      'invalid_json',
    );
    reportClientError('api_invalid_json', err);
    throw err;
  }
  return body as T;
}

export function getPublicDocument(token: string): Promise<PublicDocument> {
  return publicFetch<PublicDocument>(`/api/v1/vis-dokument/${encodeURIComponent(token)}`);
}

export function respondToPublicQuote(
  token: string,
  payload: { action: 'aksepter' | 'avsla'; signer_name: string; comment?: string | null },
): Promise<PublicDocument> {
  return publicFetch<PublicDocument>(`/api/v1/vis-dokument/${encodeURIComponent(token)}/svar`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function fetchPublicDocumentPdf(token: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}/api/v1/vis-dokument/${encodeURIComponent(token)}/pdf`, {
      credentials: 'omit',
      headers: applyLanguageHeader(),
    });
  } catch {
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  if (!response.ok) {
    const err = new ApiError(
      response.status,
      t('Kunne ikke laste ned PDF-dokumentet.', 'Could not download the PDF document.'),
      null,
    );
    if (response.status >= 500) reportClientError('api_unexpected_5xx', err);
    throw err;
  }
  const contentType = (response.headers.get('content-type') ?? '').split(';')[0].trim().toLowerCase();
  if (contentType !== 'application/pdf') {
    throw new ApiError(
      502,
      t('Uventet dokumentformat fra serveren.', 'Unexpected document format from the server.'),
      null,
    );
  }
  return new Blob([await response.arrayBuffer()], { type: 'application/pdf' });
}

export async function fetchPublicExtraAttachment(token: string, attachmentId: number): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(
      `${API_BASE_URL}/api/v1/vis-dokument/${encodeURIComponent(token)}/vedlegg/${attachmentId}`,
      {
        credentials: 'omit',
        headers: applyLanguageHeader(),
      },
    );
  } catch {
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  if (!response.ok) {
    const err = new ApiError(
      response.status,
      t('Kunne ikke laste ned vedlegget.', 'Could not download the attachment.'),
      null,
    );
    if (response.status >= 500) reportClientError('api_unexpected_5xx', err);
    throw err;
  }
  // Force opaque binary MIME type so downloaded attachments can never execute
  // active HTML/SVG content if opened from a blob URL.
  return new Blob([await response.arrayBuffer()], { type: 'application/octet-stream' });
}

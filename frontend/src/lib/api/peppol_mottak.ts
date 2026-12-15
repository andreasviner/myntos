import { activeCompanyId } from '../tenant';
import { API_BASE_URL, json, request, VIEWABLE_FILE_TYPES, WrongCompanyError } from './core';

// --- E-faktura over Peppol -----------------------------------------------------------

/** Monthly Peppol EHF fair-use usage and cap for the current calendar month. */
export interface EhfMonthlyUsage {
  used: number;
  sent: number;
  received: number;
  limit: number | null;
  remaining: number | null;
  resets_at: string;
}

/** Each step on the way to sending and receiving EHF over Peppol. */
export interface PeppolStanding {
  /** This Myntos has an access point at all. */
  available: boolean;
  /** Confirmed through Altinn, which registering needs. */
  company_confirmed: boolean;
  registered: boolean;
  /** Ready to send (true as soon as registered under Ademico). */
  verified: boolean;
  can_send: boolean;
  /** Published in Peppol/ELMA to receive incoming supplier EHFs in Myntos. */
  can_receive: boolean;
  /** Current calendar month's sent + received EHF usage and fair-use limit. */
  monthly_usage?: EhfMonthlyUsage | null;
}

export interface PeppolRegistration extends PeppolStanding {
  /** Kept for API compatibility; null with Ademico. */
  verification_url: string | null;
}

export interface PeppolAvailability {
  available: boolean;
  orgnr: string | null;
  /** Whether `0192:<orgnr>` is already published on Peppol/ELMA to receive EHF, or null if unknown. */
  already_receiving_on_peppol: boolean | null;
}

/** Whether this Myntos has a Peppol access point, and optionally whether `orgnr` already receives EHF. */
export const getPeppolAvailability = (orgnr?: string): Promise<PeppolAvailability> => {
  const query = orgnr ? `?${new URLSearchParams({ orgnr })}` : '';
  return request<PeppolAvailability>(`/api/v1/peppol/status${query}`);
};

export const getPeppol = (companyId: number): Promise<PeppolStanding> =>
  request<PeppolStanding>(`/api/v1/companies/${companyId}/peppol`);

export const registerPeppol = (companyId: number): Promise<PeppolRegistration> =>
  request<PeppolRegistration>(`/api/v1/companies/${companyId}/peppol`, { method: 'POST' });

/** Publish or unpublish the company in Peppol/ELMA to receive incoming EHF invoices. */
export const setPeppolReceiving = (
  companyId: number,
  enabled: boolean,
): Promise<PeppolStanding> =>
  json<PeppolStanding>(`/api/v1/companies/${companyId}/peppol/mottak`, 'PUT', { enabled });

export interface PeppolRecipient {
  orgnr: string;
  /** Registered on Peppol to receive this kind of document. */
  can_receive: boolean;
}

/** Whether a customer can receive an invoice (or credit note) as EHF. Sends nothing. */
export const getPeppolRecipient = (
  companyId: number,
  orgnr: string,
  creditNote = false,
): Promise<PeppolRecipient> =>
  request<PeppolRecipient>(
    `/api/v1/companies/${companyId}/peppol/mottaker?${new URLSearchParams({
      orgnr,
      kreditnota: String(creditNote),
    })}`,
  );

export type IncomingEhfStatus = 'ny' | 'bokfort' | 'avvist';

export interface IncomingEhfLine {
  line_id: string;
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string | null;
  net_amount: string;
  vat_category: string | null;
  vat_percent: string | null;
}

export interface IncomingEhfTaxSubtotal {
  taxable_amount: string;
  tax_amount: string;
  category: string | null;
  percent: string | null;
}

export interface IncomingEhfAttachment {
  index: number;
  doc_id: string | null;
  filename: string;
  content_type: string;
  size_bytes: number;
  description: string | null;
  is_invoice_pdf: boolean;
}

export interface IncomingEhfAllowanceCharge {
  is_charge: boolean;
  amount: string;
  reason: string | null;
  vat_category: string | null;
  vat_percent: string | null;
}

export interface IncomingEhfSummary {
  id: number;
  document_type: 'faktura' | 'kreditnota';
  invoice_number: string;
  issue_date: string | null;
  due_date: string | null;
  currency: string;
  net_amount: string;
  vat_amount: string;
  gross_amount: string;
  seller_name: string;
  seller_orgnr: string | null;
  seller_peppol_id: string;
  payment_reference: string | null;
  seller_bank_account: string | null;
  status: IncomingEhfStatus;
  voucher_id: number | null;
  supplier_invoice_id: number | null;
  has_embedded_pdf: boolean;
  attachment_count: number;
  received_at: string;
  booked_at: string | null;
  dismissed_at: string | null;
  suggested_tax_code: string;
  suggested_party_id: number | null;
}

export interface IncomingEhfDetail extends IncomingEhfSummary {
  buyer_reference: string | null;
  order_reference: string | null;
  note: string | null;
  ehf_sha256: string;
  credited_invoice_number: string | null;
  delivery_date: string | null;
  allowances_charges: IncomingEhfAllowanceCharge[];
  attachments: IncomingEhfAttachment[];
  lines: IncomingEhfLine[];
  tax_subtotals: IncomingEhfTaxSubtotal[];
}

export interface BookIncomingEhfPayload {
  type_code: string;
  occurred_on?: string | null;
  gross_amount?: string | null;
  description?: string | null;
  tax_code?: string | null;
  payment_method?: 'bank' | 'kontant';
  party_id?: number | null;
  create_supplier?: boolean;
  account_number?: string | null;
  dimension_value_ids?: number[];
  as_supplier_invoice?: boolean;
  due_date?: string | null;
  payment_reference?: string | null;
  supplier_bank_account?: string | null;
  exchange_rate?: string | null;
  exchange_rate_date?: string | null;
}

export interface IncomingListOptions<S extends string> {
  status?: S;
  limit?: number;
  offset?: number;
  sok?: string | null;
  fra?: string | null;
  til?: string | null;
}

export const listIncomingEhf = (
  companyId: number,
  statusOrOptions?: IncomingEhfStatus | IncomingListOptions<IncomingEhfStatus>,
): Promise<IncomingEhfSummary[]> => {
  const opts: IncomingListOptions<IncomingEhfStatus> =
    typeof statusOrOptions === 'string' ? { status: statusOrOptions } : (statusOrOptions ?? {});
  const params = new URLSearchParams();
  if (opts.status) params.set('status', opts.status);
  if (opts.limit != null) params.set('limit', String(opts.limit));
  if (opts.offset != null && opts.offset > 0) params.set('offset', String(opts.offset));
  if (opts.sok && opts.sok.trim() !== '') params.set('sok', opts.sok.trim());
  if (opts.fra) params.set('fra', opts.fra);
  if (opts.til) params.set('til', opts.til);
  const qs = params.toString();
  return request<IncomingEhfSummary[]>(
    `/api/v1/companies/${companyId}/peppol/innkommende${qs ? `?${qs}` : ''}`,
  );
};

export const getIncomingEhf = (
  companyId: number,
  incomingId: number,
): Promise<IncomingEhfDetail> =>
  request<IncomingEhfDetail>(`/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}`);

export const incomingEhfXmlUrl = (companyId: number, incomingId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/ehf`;

export const incomingEhfPdfUrl = (companyId: number, incomingId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/pdf`;

export const fetchIncomingEhfPdfBlob = async (
  companyId: number,
  incomingId: number,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/pdf`;
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    throw new WrongCompanyError(
      'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
      active,
      companyId,
    );
  }
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, { credentials: 'include' });
    if (!response.ok) return null;
    const type = (response.headers.get('Content-Type') ?? '').split(';')[0].trim().toLowerCase();
    const shown = VIEWABLE_FILE_TYPES.has(type) ? type : 'application/pdf';
    return new Blob([await response.blob()], { type: shown });
  } catch {
    return null;
  }
};

export const incomingEhfAttachmentUrl = (
  companyId: number,
  incomingId: number,
  index: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/vedlegg/${index}`;

export const bookIncomingEhf = (
  companyId: number,
  incomingId: number,
  payload: BookIncomingEhfPayload,
): Promise<IncomingEhfDetail> =>
  json<IncomingEhfDetail>(
    `/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/bokfor`,
    'POST',
    payload,
  );

export const dismissIncomingEhf = (
  companyId: number,
  incomingId: number,
): Promise<IncomingEhfDetail> =>
  request<IncomingEhfDetail>(
    `/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/avvis`,
    { method: 'POST' },
  );

export const reopenIncomingEhf = (
  companyId: number,
  incomingId: number,
): Promise<IncomingEhfDetail> =>
  request<IncomingEhfDetail>(
    `/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/gjenapne`,
    { method: 'POST' },
  );

// --- Mottatt: incoming email invoices (@myntos.no) ---------------------------------

export type SenderPolicy = 'alle_med_varsel' | 'kun_godkjente';
export type MailDocumentStatus = 'ny' | 'bokfort' | 'avvist';
export type MailDocumentSource = 'epost' | 'opplasting';
export type SenderTrust = 'egen_opplasting' | 'egen_bruker' | 'godkjent' | 'ukjent' | 'advarsel';

export interface InboundEmailSettings {
  available: boolean;
  address: string;
  local_part: string;
  domain: string;
  enabled: boolean;
  sender_policy: SenderPolicy;
  allowed_senders: string[];
  member_emails: string[];
}

export interface IncomingMailSummary {
  id: number;
  source_kind: MailDocumentSource;
  sender_email: string;
  sender_name: string | null;
  envelope_from: string;
  reply_to: string | null;
  recipient_address: string;
  subject: string;
  spf_result: string | null;
  dkim_result: string | null;
  dmarc_result: string | null;
  sender_trust: SenderTrust;
  security_warnings: string[];
  filename: string;
  content_type: string;
  byte_size: number;
  hint_gross_amount: string | null;
  hint_date: string | null;
  hint_vendor: string | null;
  hint_invoice_number: string | null;
  hint_kid: string | null;
  hint_is_credit_note: boolean;
  status: MailDocumentStatus;
  voucher_id: number | null;
  supplier_invoice_id: number | null;
  received_at: string;
  booked_at: string | null;
  dismissed_at: string | null;
}

export interface IncomingMailDetail extends IncomingMailSummary {
  message_id: string;
  attachment_index: number;
  body_excerpt: string | null;
  sha256: string;
}

export interface BookIncomingMailPayload {
  type_code: string;
  occurred_on: string;
  gross_amount: string;
  description?: string | null;
  tax_code?: string | null;
  payment_method?: 'bank' | 'kontant';
  party_id?: number | null;
  account_number?: string | null;
  dimension_value_ids?: number[];
  as_supplier_invoice?: boolean;
  invoice_number?: string | null;
  due_date?: string | null;
  payment_reference?: string | null;
  supplier_bank_account?: string | null;
  is_credit_note?: boolean;
}

export interface IncomingCounts {
  total: number;
  ehf: number;
  epost: number;
}

export const getIncomingCounts = (companyId: number): Promise<IncomingCounts> =>
  request<IncomingCounts>(`/api/v1/companies/${companyId}/mottak/antall`);

export const getInboundEmailSettings = (companyId: number): Promise<InboundEmailSettings> =>
  request<InboundEmailSettings>(`/api/v1/companies/${companyId}/mottak/epost-innstillinger`);

export const updateInboundEmailSettings = (
  companyId: number,
  payload: {
    enabled?: boolean;
    sender_policy?: SenderPolicy;
    allowed_senders?: string[];
  },
): Promise<InboundEmailSettings> =>
  json<InboundEmailSettings>(
    `/api/v1/companies/${companyId}/mottak/epost-innstillinger`,
    'PUT',
    payload,
  );

export const listIncomingMail = (
  companyId: number,
  statusOrOptions?: MailDocumentStatus | IncomingListOptions<MailDocumentStatus>,
): Promise<IncomingMailSummary[]> => {
  const opts: IncomingListOptions<MailDocumentStatus> =
    typeof statusOrOptions === 'string' ? { status: statusOrOptions } : (statusOrOptions ?? {});
  const params = new URLSearchParams();
  if (opts.status) params.set('status', opts.status);
  if (opts.limit != null) params.set('limit', String(opts.limit));
  if (opts.offset != null && opts.offset > 0) params.set('offset', String(opts.offset));
  if (opts.sok && opts.sok.trim() !== '') params.set('sok', opts.sok.trim());
  if (opts.fra) params.set('fra', opts.fra);
  if (opts.til) params.set('til', opts.til);
  const qs = params.toString();
  return request<IncomingMailSummary[]>(
    `/api/v1/companies/${companyId}/mottak/epost${qs ? `?${qs}` : ''}`,
  );
};

export const getIncomingMail = (
  companyId: number,
  mailId: number,
): Promise<IncomingMailDetail> =>
  request<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}`);

export const incomingMailFileUrl = (companyId: number, mailId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/mottak/epost/${mailId}/fil`;

export const fetchIncomingMailBlob = async (
  companyId: number,
  mailId: number,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/mottak/epost/${mailId}/fil`;
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    throw new WrongCompanyError(
      'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
      active,
      companyId,
    );
  }
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, { credentials: 'include' });
    if (!response.ok) return null;
    const type = (response.headers.get('Content-Type') ?? '').split(';')[0].trim().toLowerCase();
    const shown = VIEWABLE_FILE_TYPES.has(type) ? type : 'application/octet-stream';
    return new Blob([await response.blob()], { type: shown });
  } catch {
    return null;
  }
};

export const bookIncomingMail = (
  companyId: number,
  mailId: number,
  payload: BookIncomingMailPayload,
): Promise<IncomingMailDetail> =>
  json<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}/bokfor`, 'POST', payload);

export const dismissIncomingMail = (
  companyId: number,
  mailId: number,
): Promise<IncomingMailDetail> =>
  request<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}/avvis`, {
    method: 'POST',
  });

export const reopenIncomingMail = (
  companyId: number,
  mailId: number,
): Promise<IncomingMailDetail> =>
  request<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}/gjenapne`, {
    method: 'POST',
  });

/** Upload 1-10 receipt images or PDFs directly into Mottatt so they can be matched on /bank/ or booked later. */
export const uploadMottakFiles = (
  companyId: number,
  files: readonly File[],
  note?: string | null,
): Promise<IncomingMailSummary[]> => {
  const form = new FormData();
  for (const file of files) {
    form.append('files', file, file.name);
  }
  if (note && note.trim() !== '') {
    form.append('note', note.trim());
  }
  return request<IncomingMailSummary[]>(`/api/v1/companies/${companyId}/mottak/last-opp`, {
    method: 'POST',
    body: form,
  });
};

// --- Supplier invoices and accounts payable (leverandørreskontro) -------------------

export type SupplierPaymentState = 'ubetalt' | 'delvis_betalt' | 'betalt' | 'forfalt' | 'reversert';
export type SupplierInvoiceFilter = SupplierPaymentState | 'alle';

export interface SupplierInvoiceLine {
  type_code: string | null;
  type_label: string | null;
  gross_amount: string;
  net_amount: string;
  vat_amount: string;
  account_number: string;
  account_description: string;
  tax_code: string | null;
  description: string;
  dimension_value_ids: number[];
}

export interface SupplierPayment {
  voucher_id: number;
  voucher_no: string;
  paid_on: string;
  amount: string;
  payment_account: string;
}

export interface SupplierAttachment {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
}

export interface SupplierInvoice {
  id: number;
  company_id: number;
  party_id: number;
  supplier_name: string;
  supplier_orgnr: string | null;
  supplier_country?: string;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  payment_reference: string | null;
  supplier_bank_account: string | null;
  currency: string;
  gross_amount: string;
  is_credit_note: boolean;
  description: string;
  voucher_id: number;
  voucher_no: string;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  updated_at: string;
  paid_amount: string;
  outstanding: string;
  payment_state: SupplierPaymentState;
  overdue: boolean;
  reversed_by_voucher_id: number | null;
  payments: SupplierPayment[];
  lines: SupplierInvoiceLine[];
  attachments: SupplierAttachment[];
}

export interface SupplierInvoiceList {
  company_id: number;
  unpaid_total: string;
  unpaid_count: number;
  overdue_total: string;
  overdue_count: number;
  items: SupplierInvoice[];
}

export interface SupplierInvoiceLinePayload {
  type_code: string;
  gross_amount: string;
  tax_code?: string | null;
  account_number?: string | null;
  description?: string | null;
  dimension_value_ids?: number[];
}

export interface CreateSupplierInvoicePayload {
  party_id: number;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  payment_reference?: string | null;
  supplier_bank_account?: string | null;
  currency?: string;
  is_credit_note?: boolean;
  description?: string | null;
  lines: SupplierInvoiceLinePayload[];
}

export const listSupplierInvoices = (
  companyId: number,
  filter: SupplierInvoiceFilter = 'alle',
  partyId?: number | null,
  options?: { fra?: string | null; til?: string | null; sok?: string | null },
): Promise<SupplierInvoiceList> => {
  const params = new URLSearchParams({ status: filter });
  if (partyId != null) params.set('party_id', String(partyId));
  if (options?.fra) params.set('fra', options.fra);
  if (options?.til) params.set('til', options.til);
  if (options?.sok && options.sok.trim() !== '') params.set('sok', options.sok.trim());
  return request<SupplierInvoiceList>(
    `/api/v1/companies/${companyId}/leverandorfakturaer?${params.toString()}`,
  );
};

export const getSupplierInvoice = (
  companyId: number,
  supplierInvoiceId: number,
): Promise<SupplierInvoice> =>
  request<SupplierInvoice>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}`,
  );

export const createSupplierInvoice = (
  companyId: number,
  payload: CreateSupplierInvoicePayload,
): Promise<SupplierInvoice> =>
  json<SupplierInvoice>(`/api/v1/companies/${companyId}/leverandorfakturaer`, 'POST', payload);

export const attachSupplierInvoiceDocument = (
  companyId: number,
  supplierInvoiceId: number,
  file: File,
): Promise<SupplierAttachment> => {
  const form = new FormData();
  form.append('file', file);
  return request<SupplierAttachment>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/dokument`,
    { method: 'POST', body: form },
  );
};

export const registerSupplierPayment = (
  companyId: number,
  supplierInvoiceId: number,
  payload: { paid_on: string; amount: string; payment_method: 'bank' | 'kontant' },
): Promise<SupplierInvoice> =>
  json<SupplierInvoice>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/betalinger`,
    'POST',
    payload,
  );

export const reverseSupplierInvoice = (
  companyId: number,
  supplierInvoiceId: number,
): Promise<SupplierInvoice> =>
  request<SupplierInvoice>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/reversering`,
    { method: 'POST' },
  );

export type SupplierPrepaymentStatus = 'apen' | 'delvis_avregnet' | 'avregnet' | 'reversert';

export interface SupplierPrepaymentApplication {
  id: number;
  prepayment_id: number;
  supplier_invoice_id: number;
  supplier_invoice_number: string;
  applied_amount: string;
  applied_date: string;
  voucher_id: number;
  voucher_no: string;
  reversed_by_voucher_id: number | null;
  reversed_by_voucher_no: string | null;
  created_at: string;
}

export interface SupplierPrepayment {
  id: number;
  company_id: number;
  party_id: number;
  supplier_name: string;
  supplier_orgnr: string | null;
  prepayment_account_code: string;
  payment_account_code: string;
  payment_date: string;
  amount: string;
  applied_amount: string;
  remaining_amount: string;
  status: SupplierPrepaymentStatus;
  description: string;
  reference: string | null;
  voucher_id: number;
  voucher_no: string;
  reversed_by_voucher_id: number | null;
  reversed_by_voucher_no: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  applications: SupplierPrepaymentApplication[];
}

export interface SupplierPrepaymentList {
  open_total: string;
  open_count: number;
  items: SupplierPrepayment[];
}

export interface CreateSupplierPrepaymentPayload {
  party_id: number;
  payment_date: string;
  amount: string;
  prepayment_account_code?: '1480' | '1570';
  payment_account_code?: string;
  description?: string | null;
  reference?: string | null;
}

export const listSupplierPrepayments = (
  companyId: number,
  partyId?: number | null,
): Promise<SupplierPrepaymentList> => {
  const params = new URLSearchParams();
  if (partyId != null) params.set('party_id', String(partyId));
  const query = params.toString();
  return request<SupplierPrepaymentList>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd${query ? `?${query}` : ''}`,
  );
};

export const createSupplierPrepayment = (
  companyId: number,
  payload: CreateSupplierPrepaymentPayload,
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd`,
    'POST',
    payload,
  );

export const applySupplierPrepayment = (
  companyId: number,
  prepaymentId: number,
  payload: { supplier_invoice_id: number; amount: string; applied_date: string },
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd/${prepaymentId}/avregn`,
    'POST',
    payload,
  );

export const reverseSupplierPrepaymentApplication = (
  companyId: number,
  prepaymentId: number,
  applicationId: number,
  reason: string,
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd/${prepaymentId}/avregninger/${applicationId}/reverser`,
    'POST',
    { reason },
  );

export const reverseSupplierPrepayment = (
  companyId: number,
  prepaymentId: number,
  reason: string,
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd/${prepaymentId}/reverser`,
    'POST',
    { reason },
  );

import type { RemovedAttachmentInfo } from './cashflow';
import { json, request } from './core';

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

export interface SupplierCreditNoteApplication {
  id: number;
  company_id: number;
  credit_note_id: number;
  credit_note_number: string;
  supplier_invoice_id: number;
  supplier_invoice_number: string;
  party_id: number;
  supplier_name: string;
  currency: string;
  applied_amount: string;
  applied_date: string;
  voucher_id: number;
  voucher_no: string;
  reversed_by_voucher_id: number | null;
  reversed_by_voucher_no: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface ApplySupplierCreditNotePayload {
  supplier_invoice_id: number;
  applied_amount?: string | null;
  applied_date?: string | null;
}

export interface SupplierCreditNoteOffsetResponse {
  company_id: number;
  application: SupplierCreditNoteApplication;
  credit_note_paid_amount: string;
  credit_note_outstanding: string;
  credit_note_payment_state: SupplierPaymentState;
  invoice_paid_amount: string;
  invoice_outstanding: string;
  invoice_payment_state: SupplierPaymentState;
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
  prepaid_amount?: string;
  payable_amount?: string;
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
  removed_attachments?: RemovedAttachmentInfo[];
  credit_note_applications?: SupplierCreditNoteApplication[];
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

export const listSupplierInvoices = (
  companyId: number,
  filter: SupplierInvoiceFilter = 'alle',
  partyId?: number | null,
  options?: {
    fra?: string | null;
    til?: string | null;
    sok?: string | null;
    limit?: number;
    offset?: number;
  },
): Promise<SupplierInvoiceList> => {
  const params = new URLSearchParams({ status: filter });
  if (partyId != null) params.set('party_id', String(partyId));
  if (options?.fra) params.set('fra', options.fra);
  if (options?.til) params.set('til', options.til);
  if (options?.sok && options.sok.trim() !== '') params.set('sok', options.sok.trim());
  if (options?.limit != null) params.set('limit', String(options.limit));
  if (options?.offset != null && options.offset > 0) params.set('offset', String(options.offset));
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

export const reverseSupplierInvoice = (
  companyId: number,
  supplierInvoiceId: number,
): Promise<SupplierInvoice> =>
  request<SupplierInvoice>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/reversering`,
    { method: 'POST' },
  );

export const applySupplierCreditNote = (
  companyId: number,
  creditNoteId: number,
  payload: ApplySupplierCreditNotePayload,
): Promise<SupplierCreditNoteOffsetResponse> =>
  json<SupplierCreditNoteOffsetResponse>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${creditNoteId}/avregn`,
    'POST',
    payload,
  );

export const reverseSupplierCreditNoteApplication = (
  companyId: number,
  applicationId: number,
  reason: string,
): Promise<SupplierCreditNoteOffsetResponse> =>
  json<SupplierCreditNoteOffsetResponse>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/avregninger/${applicationId}/reversering`,
    'POST',
    { reason },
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

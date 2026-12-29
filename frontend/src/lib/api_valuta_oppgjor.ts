/**
 * API client helpers for foreign-currency supplier invoices, Norges Bank FX
 * rate lookup, year-end FX revaluation (valutavurdering), and extended
 * payment-service settlement providers (Zettle, SumUp, Shopify Payments).
 *
 * Imports ``request`` and ``json`` from ``./api`` so every call passes through
 * the standard session, CSRF, idempotency, and company-scope plumbing.
 */

import {
  json,
  request,
  type BookedOppgjorVoucher,
  type OppgjorVoucherLine,
  type RemovedAttachmentInfo,
  type SettlementRow,
  type SupplierAttachment,
  type SupplierCreditNoteApplication,
  type SupplierInvoiceFilter,
  type SupplierInvoiceLine,
  type SupplierInvoiceLinePayload,
  type SupplierPaymentState,
} from './api';

// --- Foreign-currency supplier invoices & Norges Bank FX lookup --------------

export interface SupplierExchangeRate {
  currency_code: string;
  quoted_on: string;
  exchange_rate: string;
}

export interface SupplierInvoiceLineFx extends SupplierInvoiceLine {
  currency_amount?: string | null;
}

export interface SupplierPaymentFx {
  voucher_id: number;
  voucher_no: string;
  paid_on: string;
  amount: string;
  payment_account: string;
  paid_nok: string;
  settled_nok: string;
  fx_gain_loss: string;
}

export interface SupplierInvoiceFx {
  id: number;
  company_id: number;
  party_id: number;
  supplier_name: string;
  supplier_orgnr: string | null;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  payment_reference: string | null;
  supplier_bank_account: string | null;
  currency: string;
  exchange_rate: string;
  exchange_rate_date: string | null;
  gross_amount: string;
  net_total: string;
  vat_total: string;
  nok_net_total: string;
  nok_vat_total: string;
  nok_gross_total: string;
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
  paid_nok: string;
  outstanding_nok: string;
  payment_state: SupplierPaymentState;
  overdue: boolean;
  reversed_by_voucher_id: number | null;
  payments: SupplierPaymentFx[];
  lines: SupplierInvoiceLineFx[];
  attachments: SupplierAttachment[];
  removed_attachments?: RemovedAttachmentInfo[];
  credit_note_applications?: SupplierCreditNoteApplication[];
}

export interface SupplierInvoiceListFx {
  company_id: number;
  unpaid_total: string;
  unpaid_count: number;
  overdue_total: string;
  overdue_count: number;
  items: SupplierInvoiceFx[];
}

export interface CreateSupplierInvoiceFxPayload {
  party_id: number;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  payment_reference?: string | null;
  supplier_bank_account?: string | null;
  currency?: string;
  exchange_rate?: string | null;
  exchange_rate_date?: string | null;
  is_credit_note?: boolean;
  allow_duplicate?: boolean;
  description?: string | null;
  lines: SupplierInvoiceLinePayload[];
}

export interface RegisterSupplierPaymentFxPayload {
  paid_on: string;
  amount: string;
  payment_method: 'bank' | 'kontant';
  nok_paid_amount?: string | null;
  payment_exchange_rate?: string | null;
}

export const getSupplierExchangeRate = (
  companyId: number,
  currency: string,
  dato?: string | null,
): Promise<SupplierExchangeRate> => {
  const params = new URLSearchParams({ valuta: currency.toUpperCase() });
  if (dato) params.set('dato', dato);
  return request<SupplierExchangeRate>(
    `/api/v1/companies/${companyId}/leverandorfaktura/valutakurs?${params.toString()}`,
  );
};

export const listSupplierInvoicesFx = (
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
): Promise<SupplierInvoiceListFx> => {
  const params = new URLSearchParams({ status: filter });
  if (partyId != null) params.set('party_id', String(partyId));
  if (options?.fra) params.set('fra', options.fra);
  if (options?.til) params.set('til', options.til);
  if (options?.sok && options.sok.trim() !== '') params.set('sok', options.sok.trim());
  if (options?.limit != null) params.set('limit', String(options.limit));
  if (options?.offset != null && options.offset > 0) params.set('offset', String(options.offset));
  return request<SupplierInvoiceListFx>(
    `/api/v1/companies/${companyId}/leverandorfakturaer?${params.toString()}`,
  );
};

export const createSupplierInvoiceFx = (
  companyId: number,
  payload: CreateSupplierInvoiceFxPayload,
): Promise<SupplierInvoiceFx> =>
  json<SupplierInvoiceFx>(`/api/v1/companies/${companyId}/leverandorfakturaer`, 'POST', payload);

export const registerSupplierPaymentFx = (
  companyId: number,
  supplierInvoiceId: number,
  payload: RegisterSupplierPaymentFxPayload,
): Promise<SupplierInvoiceFx> =>
  json<SupplierInvoiceFx>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/betalinger`,
    'POST',
    payload,
  );

// --- Year-end unrealized FX revaluation (valutavurdering) --------------------

export type FxRevaluationKind = 'kundefordring' | 'leverandorgjeld';

export interface FxClosingRate {
  currency: string;
  closing_rate: string;
  quoted_on: string;
  source: 'norges_bank' | 'manuell';
}

export interface FxRevaluationItem {
  kind: FxRevaluationKind;
  account_number: string;
  document_id: number;
  document_number: string;
  document_date: string;
  party_id: number | null;
  party_name: string;
  is_credit_note: boolean;
  currency: string;
  open_foreign_amount: string;
  carrying_rate: string;
  carrying_nok: string;
  closing_rate: string;
  closing_nok: string;
  unrealized_gain: string;
  unrealized_loss: string;
  fx_difference: string;
}

export interface FxRevaluationVoucherLine {
  account_number: string;
  account_description: string;
  party_id: number | null;
  party_name: string | null;
  description: string;
  debit: string;
  credit: string;
}

export interface FxRevaluationPreview {
  company_id: number;
  as_of_date: string;
  closing_rates: FxClosingRate[];
  items: FxRevaluationItem[];
  total_unrealized_gain: string;
  total_unrealized_loss: string;
  net_fx_effect: string;
  total_debit: string;
  total_credit: string;
  lines: FxRevaluationVoucherLine[];
  warnings: string[];
}

export interface PostFxRevaluationPayload {
  as_of_date: string;
  rates?: Record<string, string> | null;
  description?: string | null;
}

export interface FxRevaluationBooked extends FxRevaluationPreview {
  voucher_id: number;
  voucher_no: string;
  journal_id: string;
  voucher_type: string;
  description: string;
}

export const previewFxRevaluation = (
  companyId: number,
  asOfDate?: string | null,
): Promise<FxRevaluationPreview> => {
  const params = new URLSearchParams();
  if (asOfDate) params.set('as_of_date', asOfDate);
  const query = params.toString();
  return request<FxRevaluationPreview>(
    `/api/v1/companies/${companyId}/leverandorfaktura/valutavurdering${query ? `?${query}` : ''}`,
  );
};

export const postFxRevaluation = (
  companyId: number,
  payload: PostFxRevaluationPayload,
): Promise<FxRevaluationBooked> =>
  json<FxRevaluationBooked>(
    `/api/v1/companies/${companyId}/leverandorfaktura/valutavurdering`,
    'POST',
    payload,
  );

// --- Extended payment-service settlement providers (incl. Zettle/SumUp/Shopify) ---

export type ExtendedPaymentProvider =
  | 'vipps'
  | 'stripe'
  | 'klarna'
  | 'zettle'
  | 'sumup'
  | 'shopify';
export type ExtendedProviderChoice = 'auto' | ExtendedPaymentProvider;

export interface ParsedSettlementExtended {
  provider: ExtendedPaymentProvider;
  provider_label: string;
  settlement_reference: string;
  settlement_date: string;
  currency: string;
  gross_sales: string;
  refunds: string;
  fees: string;
  net_payout: string;
  reported_net_payout: string | null;
  discrepancy: string;
  transaction_count: number;
  rows: SettlementRow[];
  warnings: string[];
}

export interface SettlementPreviewExtended {
  provider: ExtendedPaymentProvider;
  settlement_reference: string;
  settlement_date: string;
  description: string;
  currency: string;
  gross_sales: string;
  refunds: string;
  net_sales_gross: string;
  net_sales_ex_vat: string;
  vat_amount: string;
  fees: string;
  net_payout: string;
  tax_code: string;
  income_account: string;
  payout_account: string;
  fee_account: string;
  total_debit: string;
  total_credit: string;
  lines: OppgjorVoucherLine[];
  warnings: string[];
  will_create_accounts: string[];
}

export interface SettlementParsePreviewExtended {
  company_id: number;
  parsed: ParsedSettlementExtended;
  preview: SettlementPreviewExtended;
}

export interface ParseSettlementExtendedOptions {
  provider?: ExtendedProviderChoice;
  tax_code?: string | null;
  income_account?: string | null;
  payout_account?: string;
  fee_account?: string;
  use_clearing_account?: boolean;
  description?: string | null;
}

export interface BookSettlementExtendedRequest {
  provider: ExtendedPaymentProvider;
  settlement_reference?: string;
  settlement_date: string;
  gross_sales: string;
  refunds?: string;
  fees?: string;
  tax_code?: string | null;
  income_account?: string | null;
  payout_account?: string;
  fee_account?: string;
  use_clearing_account?: boolean;
  description?: string | null;
}

export const parsePaymentSettlementExtended = (
  companyId: number,
  file: File,
  options: ParseSettlementExtendedOptions = {},
): Promise<SettlementParsePreviewExtended> => {
  const form = new FormData();
  form.append('file', file);
  form.append('provider', options.provider ?? 'auto');
  if (options.tax_code !== undefined && options.tax_code !== null && options.tax_code !== '') {
    form.append('tax_code', options.tax_code);
  }
  if (
    options.income_account !== undefined &&
    options.income_account !== null &&
    options.income_account !== ''
  ) {
    form.append('income_account', options.income_account);
  }
  if (options.payout_account !== undefined && options.payout_account !== '') {
    form.append('payout_account', options.payout_account);
  }
  if (options.fee_account !== undefined && options.fee_account !== '') {
    form.append('fee_account', options.fee_account);
  }
  if (options.use_clearing_account !== undefined) {
    form.append('use_clearing_account', options.use_clearing_account ? 'true' : 'false');
  }
  if (
    options.description !== undefined &&
    options.description !== null &&
    options.description.trim() !== ''
  ) {
    form.append('description', options.description.trim());
  }
  return request<SettlementParsePreviewExtended>(
    `/api/v1/companies/${companyId}/oppgjor/betaling/les`,
    { method: 'POST', body: form },
  );
};

export const bookPaymentSettlementExtended = (
  companyId: number,
  payload: BookSettlementExtendedRequest,
): Promise<BookedOppgjorVoucher> =>
  json<BookedOppgjorVoucher>(
    `/api/v1/companies/${companyId}/oppgjor/betaling/bokfor`,
    'POST',
    payload,
  );

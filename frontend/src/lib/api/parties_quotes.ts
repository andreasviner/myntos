import { activeCompanyId } from '../tenant';
import { API_BASE_URL, json, request, WrongCompanyError } from './core';
import type { InvoiceLanguage } from './faktura';

// --- Customers and suppliers -------------------------------------------------------

export type PartyType = 'kunde' | 'leverandor';

export interface Party {
  id: number;
  party_type: PartyType;
  party_id: string;
  name: string;
  orgnr: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  country: string;
  /** Optional billing/contact e-mail used as default recipient for invoices, quotes, and reminders. */
  email?: string | null;
  invoice_language?: InvoiceLanguage | null;
  /** The customer's standing "Deres referanse", filled in on new invoice drafts. */
  default_buyer_reference?: string | null;
  /** The customer's standing PO number (BT-13), filled in on new invoice drafts. */
  default_order_reference?: string | null;
  /** Issue refuses an invoice to this customer without a reference or PO number. */
  reference_required?: boolean;
  /** Explicit B2B/private flag for customers without orgnr (`false` = private consumer). */
  is_business?: boolean | null;
  balance_account_id: number;
}

export const listParties = (companyId: number): Promise<Party[]> =>
  request<Party[]>(`/api/v1/companies/${companyId}/parties`);

export const createParty = (
  companyId: number,
  payload: {
    party_type: PartyType;
    name: string;
    orgnr?: string | null;
    /** The number the party is known by; generated when left out. */
    party_id?: string | null;
    address_line?: string | null;
    postal_code?: string | null;
    city?: string | null;
    country?: string | null;
    email?: string | null;
    invoice_language?: InvoiceLanguage | null;
    default_buyer_reference?: string | null;
  /** The customer's standing PO number (BT-13), filled in on new invoice drafts. */
  default_order_reference?: string | null;
    reference_required?: boolean;
    is_business?: boolean | null;
  },
): Promise<Party> => json<Party>(`/api/v1/companies/${companyId}/parties`, 'POST', payload);

export const updateParty = (
  companyId: number,
  partyPk: number,
  payload: {
    name: string;
    orgnr?: string | null;
    address_line?: string | null;
    postal_code?: string | null;
    city?: string | null;
    country?: string | null;
    email?: string | null;
    invoice_language?: InvoiceLanguage | null;
    /** Left out = unchanged; null = cleared. */
    default_buyer_reference?: string | null;
  /** The customer's standing PO number (BT-13), filled in on new invoice drafts. */
  default_order_reference?: string | null;
    reference_required?: boolean;
    /** Left out = unchanged; null = unset; false = private consumer; true = business. */
    is_business?: boolean | null;
  },
): Promise<Party> =>
  json<Party>(`/api/v1/companies/${companyId}/parties/${partyPk}`, 'PATCH', payload);

// --- Quotes and order confirmations (tilbud og ordrebekreftelse) ------------

export type QuoteKind = 'tilbud' | 'ordrebekreftelse';
export type QuoteStatus = 'utkast' | 'sendt' | 'akseptert' | 'avslatt' | 'utlopt' | 'fakturert';
export type QuoteStatusAction =
  | 'utkast'
  | 'sendt'
  | 'akseptert'
  | 'avslatt'
  | 'utlopt'
  | 'ordrebekreftelse';

export interface QuoteLinePayload {
  product_id?: number | null;
  description: string;
  quantity: string;
  unit?: string;
  unit_price: string;
  discount_percent?: string;
  tax_code: string;
  income_account_number?: string | null;
}

export interface QuoteLineResponse {
  line_no: number;
  product_id: number | null;
  description: string;
  quantity: string;
  unit: string;
  unit_price: string;
  discount_percent: string;
  tax_code: string;
  tax_rate_percent: string;
  income_account_number: string;
  net_amount: string;
  vat_amount: string;
}

export interface QuoteTaxSubtotalResponse {
  category: string;
  rate_percent: string;
  reason: string | null;
  taxable_amount: string;
  tax_amount: string;
}

export interface QuoteResponse {
  id: number;
  company_id: number;
  quote_number: string;
  kind: QuoteKind;
  status: QuoteStatus;
  is_expired: boolean;
  party_id: number | null;
  buyer_name: string;
  buyer_orgnr: string | null;
  buyer_address_line: string | null;
  buyer_postal_code: string | null;
  buyer_city: string | null;
  buyer_country: string;
  buyer_is_business: boolean;
  buyer_reference: string | null;
  issue_date: string;
  valid_until: string | null;
  delivery_date: string | null;
  language: InvoiceLanguage;
  document_discount_percent: string;
  document_discount_amount: string;
  intro_text: string | null;
  terms_text: string | null;
  lines: QuoteLineResponse[];
  subtotals: QuoteTaxSubtotalResponse[];
  line_total: string;
  allowance_total: string;
  net_total: string;
  vat_total: string;
  gross_total: string;
  converted_invoice_id: number | null;
  sent_at: string | null;
  accepted_at: string | null;
  declined_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateQuotePayload {
  kind?: QuoteKind;
  party_id?: number | null;
  buyer_name?: string | null;
  buyer_orgnr?: string | null;
  buyer_address_line?: string | null;
  buyer_postal_code?: string | null;
  buyer_city?: string | null;
  buyer_country?: string | null;
  buyer_is_business?: boolean;
  buyer_reference?: string | null;
  issue_date?: string | null;
  valid_until?: string | null;
  delivery_date?: string | null;
  language?: InvoiceLanguage | null;
  document_discount_percent?: string;
  document_discount_amount?: string;
  intro_text?: string | null;
  terms_text?: string | null;
  lines: QuoteLinePayload[];
}

export interface UpdateQuotePayload {
  kind?: QuoteKind;
  party_id?: number | null;
  buyer_name?: string | null;
  buyer_orgnr?: string | null;
  buyer_address_line?: string | null;
  buyer_postal_code?: string | null;
  buyer_city?: string | null;
  buyer_country?: string | null;
  buyer_is_business?: boolean;
  buyer_reference?: string | null;
  issue_date?: string;
  valid_until?: string | null;
  delivery_date?: string | null;
  language?: InvoiceLanguage;
  document_discount_percent?: string;
  document_discount_amount?: string;
  intro_text?: string | null;
  terms_text?: string | null;
  lines?: QuoteLinePayload[];
}

export interface ConvertQuoteResponse {
  quote: QuoteResponse;
  invoice_id: number;
  invoice_status: string;
  invoice_net_total: string;
  invoice_vat_total: string;
  invoice_gross_total: string;
}

export const listQuotes = (
  companyId: number,
  filters: { status?: QuoteStatus; kind?: QuoteKind; sok?: string } = {},
): Promise<QuoteResponse[]> => {
  const params = new URLSearchParams();
  if (filters.status) params.set('status', filters.status);
  if (filters.kind) params.set('kind', filters.kind);
  if (filters.sok?.trim()) params.set('sok', filters.sok.trim());
  const qs = params.toString();
  return request<QuoteResponse[]>(`/api/v1/companies/${companyId}/tilbud${qs ? `?${qs}` : ''}`);
};

export const createQuote = (
  companyId: number,
  payload: CreateQuotePayload,
): Promise<QuoteResponse> =>
  json<QuoteResponse>(`/api/v1/companies/${companyId}/tilbud`, 'POST', payload);

export const updateQuote = (
  companyId: number,
  quoteId: number,
  payload: UpdateQuotePayload,
): Promise<QuoteResponse> =>
  json<QuoteResponse>(`/api/v1/companies/${companyId}/tilbud/${quoteId}`, 'PATCH', payload);

export const deleteQuote = (companyId: number, quoteId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/tilbud/${quoteId}`, { method: 'DELETE' });

export const updateQuoteStatus = (
  companyId: number,
  quoteId: number,
  status: QuoteStatusAction,
  deliveryDate?: string | null,
): Promise<QuoteResponse> =>
  json<QuoteResponse>(`/api/v1/companies/${companyId}/tilbud/${quoteId}/status`, 'POST', {
    status,
    ...(deliveryDate !== undefined ? { delivery_date: deliveryDate } : {}),
  });

export const convertQuoteToInvoice = (
  companyId: number,
  quoteId: number,
  payload: { due_date?: string | null; delivery_date?: string | null; note?: string | null } = {},
): Promise<ConvertQuoteResponse> =>
  json<ConvertQuoteResponse>(
    `/api/v1/companies/${companyId}/tilbud/${quoteId}/til-faktura`,
    'POST',
    payload,
  );

export const quotePdfUrl = (companyId: number, quoteId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/tilbud/${quoteId}/pdf`;

export const fetchQuotePdf = async (companyId: number, quoteId: number): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/tilbud/${quoteId}/pdf`;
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
    const type = response.headers.get('Content-Type') ?? '';
    if (!response.ok || !type.startsWith('application/pdf')) return null;
    return await response.blob();
  } catch {
    return null;
  }
};

// --- Counterparty register and VAT warnings (Tier 3 #39) -------------------------

export type RegisterWarningSeverity = 'kritisk' | 'hoy' | 'info';

export type CounterpartyRegisterStatus =
  | 'ok'
  | 'advarsel'
  | 'ikke_funnet'
  | 'slettet'
  | 'mangler_orgnr'
  | 'utilgjengelig';

export interface RegisterWarningItem {
  code: string;
  severity: RegisterWarningSeverity;
  title: string;
  message: string;
}

export interface RegisterCheckItem {
  party_pk: number | null;
  party_name: string | null;
  party_type: PartyType | null;
  orgnr: string | null;
  checked: boolean;
  register_status: CounterpartyRegisterStatus;
  registered_name: string | null;
  organisation_form: string | null;
  registered_in_vat_register: boolean | null;
  bankrupt: boolean | null;
  under_liquidation: boolean | null;
  under_forced_liquidation: boolean | null;
  deleted_on: string | null;
  unavailable_message: string | null;
  warnings: RegisterWarningItem[];
}

export interface RegisterCheckResponse extends RegisterCheckItem {
  company_id: number;
}

export interface BatchRegisterCheckResponse {
  company_id: number;
  checked_count: number;
  warning_count: number;
  unavailable_count: number;
  results: RegisterCheckItem[];
}

/** Check one customer, supplier, or organisasjonsnummer in Brønnøysundregistrene. */
export const checkPartyRegister = (
  companyId: number,
  params: { orgnr?: string; party_pk?: number; med_mva?: boolean },
): Promise<RegisterCheckResponse> => {
  const query = new URLSearchParams();
  if (params.orgnr !== undefined && params.orgnr.trim() !== '') {
    query.set('orgnr', params.orgnr.trim());
  }
  if (params.party_pk !== undefined) {
    query.set('party_pk', String(params.party_pk));
  }
  if (params.med_mva === true) {
    query.set('med_mva', 'true');
  }
  return request<RegisterCheckResponse>(
    `/api/v1/companies/${companyId}/parter/registerkontroll?${query.toString()}`,
  );
};

/** Batch-check up to 50 company parties against Enhetsregisteret. */
export const checkPartiesRegisterBatch = (
  companyId: number,
  partyIds: number[],
  medMva = false,
): Promise<BatchRegisterCheckResponse> =>
  json<BatchRegisterCheckResponse>(
    `/api/v1/companies/${companyId}/parter/registerkontroll`,
    'POST',
    {
      party_ids: partyIds,
      med_mva: medMva,
    },
  );

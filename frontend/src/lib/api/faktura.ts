import type { BookingContextPayload } from './cashflow';
import { json, request } from './core';
import type { KiLevel } from './ki';

// --- Faktura ---------------------------------------------------------------------
//
// The lifecycle, not CRUD: a draft is free to edit, issuing is one irreversible
// call, and after it the only route is /kreditnota. That shape comes from
// bokføringsforskriften § 5-2-7, not from a preference about REST.

export type DocumentType = 'faktura' | 'kreditnota';
export type InvoiceStatus = 'utkast' | 'utstedt';
export type InvoiceLanguage = 'nb' | 'en';
export type RecurringInterval = 'maanedlig' | 'kvartalsvis' | 'halvaarlig' | 'aarlig';

/** Whether a finding stops the document from being issued, or is only worth knowing. */
export type Severity = 'blokkerende' | 'advarsel';

export interface Violation {
  /** The legal reference, e.g. "bokføringsforskriften § 5-1-1 nr. 4". */
  rule: string;
  /** Which field to go and fill in, so the form can point at it. */
  field: string;
  message: string;
  severity: Severity;
}

export interface SalesTaxOption {
  tax_code: string;
  label: string;
  income_account: string;
  note: string;
  rate_percent: string;
}

export interface Unit {
  code: string;
  label: string;
}

export interface FakturaCatalogue {
  tax_options: SalesTaxOption[];
  units: Unit[];
  default_unit: string;
  default_payment_term_days: number;
  /** When e-invoicing to a business customer stops being advisory. */
  e_invoice_mandatory_from: string;
  /**
   * Whether this deployment has a model configured at all.
   *
   * False means the deployment has opted out (no `LOYND_KEY`), not that
   * something is broken, so the form leaves the box out rather than offering a
   * button that always fails.
   */
  ai_available: boolean;
  /** The longest text `draftFakturaStreaming` accepts. */
  ai_max_chars: number;
  /** Non-null during the first 15 Norwegian business days of a month (§ 5-1-3). */
  previous_month_end_lawful_date?: string | null;
}

export interface InvoiceLine {
  line_no: number;
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  discount_percent: string;
  tax_code: string;
  tax_rate_percent: string;
  income_account_number?: string;
  net_amount: string;
  vat_amount: string;
}

/** One § 5-1-5 group: taxable, zero-rated and exempt each summed for itself. */
export interface TaxSubtotal {
  category: string;
  rate_percent: string;
  reason: string | null;
  taxable_amount: string;
  tax_amount: string;
  taxable_amount_nok?: string | null;
  tax_amount_nok?: string | null;
}

export interface CreditNoteRefund {
  voucher_id: number;
  voucher_no: string;
  refunded_on: string;
  amount: string;
  payment_account: string;
  paid_nok: string;
  settled_nok: string;
  fx_gain_loss: string;
}

export interface ExchangeRate {
  currency_code: string;
  quoted_on: string;
  exchange_rate: string;
  source: string;
}

export interface InvoiceAttachmentSummary {
  id: number;
  filename: string;
  content_type: string;
  size_bytes: number;
  description?: string | null;
  ehf_compatible: boolean;
  included_in_ehf: boolean;
  created_at: string;
}

export interface Faktura {
  id: number;
  document_type: DocumentType;
  status: InvoiceStatus;
  /** Null until issued. Numbering a draft is how a series acquires gaps. */
  document_number: string | null;

  party_id: number | null;
  buyer_name: string;
  buyer_orgnr: string | null;
  buyer_address_line: string | null;
  buyer_postal_code: string | null;
  buyer_city: string | null;
  buyer_country?: string;
  buyer_is_business: boolean;

  seller_name: string;
  seller_orgnr: string | null;
  seller_vat_registered: boolean;
  seller_in_foretaksregisteret: boolean;
  /** What the document *says*, snapshotted at issue. Eleven digits, or null. */
  seller_bank_account: string | null;
  seller_iban?: string | null;
  seller_bic?: string | null;
  /**
   * Which of the company's accounts this document is paid into.
   *
   * Null means "whichever is primary", which is the answer for a company with
   * one account and for a draft nobody has picked for. On an issued document it
   * can also mean the account has since been closed: the number above is what
   * the customer was told, and it does not move.
   */
  bank_account_id: number | null;

  issue_date: string | null;
  delivery_date: string | null;
  delivery_place: string | null;
  due_date: string | null;
  currency_code: string;
  exchange_rate?: string | null;
  exchange_rate_date?: string | null;
  buyer_reference: string | null;
  /** The buyer's purchase order number (BT-13), «Bestillingsnummer (PO)». */
  order_reference: string | null;
  /** Our own quote/order number (BT-14), set when made from a quote. */
  sales_order_reference?: string | null;
  /** The project code (BT-11), set when made from hours or linked to a project. */
  project_reference?: string | null;
  /** Linked time/project record ID (automatically tagged onto PROSJEKT dimension at issue). */
  project_id?: number | null;
  project_code?: string | null;
  project_name?: string | null;
  /** Analytical dimensions (avdeling, prosjekt, driftsgren) stamped onto 3xxx revenue lines. */
  dimension_value_ids?: number[];
  /** The KID. Null on a draft even when one is coming, since it carries the invoice number. */
  payment_reference: string | null;
  /** Whether issuing assigns that KID from the invoice number. */
  payment_reference_auto: boolean;
  note: string | null;
  /** Strictly internal human note («Internt notat»); never shown on customer PDF or EHF. */
  internal_note?: string | null;
  reverse_charge: boolean;
  document_discount_percent?: string;
  document_discount_amount?: string;
  language?: InvoiceLanguage;
  pdf_style?: PdfStyle;

  lines: InvoiceLine[];
  subtotals: TaxSubtotal[];
  line_total?: string;
  allowance_total?: string;
  net_total: string;
  vat_total: string;
  gross_total: string;
  net_total_nok?: string | null;
  vat_total_nok?: string | null;
  gross_total_nok?: string | null;

  /** The sentences the document itself carries, so the UI shows the same text. */
  markings: string[];
  violations: Violation[];

  voucher_id: number | null;
  credits_document_id: number | null;
  credited_by_document_id: number | null;
  credited_by_document_ids?: number[];
  credited_amount?: string;
  remaining_creditable?: string | null;
  has_ehf: boolean;
  /** Supplementary attachments (PDF, images, spreadsheets); draft EHF-compatible files are embedded in EHF at issue. */
  attachments?: InvoiceAttachmentSummary[];
  /** The latest send of the EHF over Peppol, as last stored; null if never sent. */
  ehf_sending: EhfSending | null;

  /**
   * Whether the customer has paid, read by the server off the ledger. Null on a
   * draft and on a kreditnota, which nobody owes anything on. Never worked out
   * here from the due date: an invoice is paid when the money came, and only
   * the books know that.
   */
  payment_state: PaymentState | null;
  paid_amount: string | null;
  /** What is still owed. Negative only on a credited invoice paid before the credit. */
  outstanding: string | null;
  paid_nok?: string | null;
  outstanding_nok?: string | null;
  overpayment_amount?: string;
  /** Past the due date with something still owed, by Norway's calendar. */
  overdue: boolean;
  /** The payments that stand, each its own voucher in «Inn- og utbetalinger». */
  payments: InvoicePayment[];
  /** Credit-note refund tracking (populated on issued credit notes). */
  refunded_amount?: string | null;
  remaining_refundable?: string | null;
  refunded_nok?: string | null;
  remaining_refundable_nok?: string | null;
  refunds?: CreditNoteRefund[];
}

export type PaymentState = 'ubetalt' | 'delvis_betalt' | 'betalt' | 'kreditert' | 'tapsfort';

export interface InvoicePayment {
  /** Reversing this voucher is how a payment registered by mistake is undone. */
  voucher_id: number;
  voucher_no: string;
  paid_on: string;
  amount: string;
  /** 1920 for the bank, 1900 for cash. */
  payment_account: string;
  paid_nok?: string;
  settled_nok?: string;
  fx_gain_loss?: string;
  overpayment_amount?: string;
}

/**
 * One send of an invoice's EHF over Peppol and where it stands.
 *
 * `pending` is handed to the network with no receipt from the customer's side
 * yet; `delivered` is the customer's access point acknowledging it; `failed`
 * did not arrive, and is the only state that may be sent again.
 */
export interface EhfSending {
  status: 'pending' | 'delivered' | 'failed';
  /** `0192:` and the customer's orgnr, which is their address on Peppol. */
  recipient: string;
  sent_at: string;
  status_checked_at: string | null;
  failure_category: string | null;
  failure_message: string | null;
}

export interface LinePayload {
  description: string;
  quantity: string;
  unit_price: string;
  tax_code: string;
  unit_code?: string;
  discount_percent?: string;
  income_account_number?: string | null;
}

export interface FakturaPayload {
  party_id?: number | null;
  buyer_name?: string | null;
  buyer_orgnr?: string | null;
  buyer_address_line?: string | null;
  buyer_postal_code?: string | null;
  buyer_city?: string | null;
  buyer_country?: string | null;
  buyer_is_business?: boolean;
  issue_date?: string | null;
  delivery_date?: string | null;
  delivery_place?: string | null;
  due_date?: string | null;
  currency_code?: string;
  exchange_rate?: string | null;
  exchange_rate_date?: string | null;
  buyer_reference?: string | null;
  order_reference?: string | null;
  sales_order_reference?: string | null;
  project_reference?: string | null;
  project_id?: number | null;
  dimension_value_ids?: number[] | null;
  /**
   * A KID to use. The empty string clears it, and `null` means "leave it alone"
   * throughout this payload, so it could not otherwise be removed once set.
   * Sending one turns `payment_reference_auto` off.
   */
  payment_reference?: string | null;
  payment_reference_auto?: boolean;
  /**
   * Which account to be paid into. Omitted leaves it alone, and a draft that
   * has never named one follows the company's primary.
   */
  bank_account_id?: number | null;
  note?: string | null;
  internal_note?: string | null;
  booking_context?: BookingContextPayload | null;
  reverse_charge?: boolean;
  document_discount_percent?: string;
  document_discount_amount?: string;
  language?: InvoiceLanguage;
  pdf_style?: PdfStyle;
  lines?: LinePayload[];
}

export interface CreditNotePayload {
  note?: string | null;
  lines?: LinePayload[] | null;
  document_discount_percent?: string | null;
  document_discount_amount?: string | null;
}

export type LogoLayout = 'side_by_side' | 'stacked' | 'compact_name' | 'none';

export type EmailLogoLayout = LogoLayout | 'top_right';

export type PdfStyle = 'standard' | 'moderne' | 'klassisk' | 'minimalistisk' | 'kontrast';

/** One line a model proposed, in the same shape `LinePayload` takes back. */
export interface DraftedLine {
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  tax_code: string;
  discount_percent?: string | null;
  income_account_number?: string | null;
}

/**
 * How a proposal found the registered customer it names: by organisasjonsnummer,
 * by the whole name, or by part of a name that fits that customer and no other.
 */
export type PartyMatch = 'orgnr' | 'navn' | 'delvis';

/**
 * One unambiguous active AS company in Enhetsregisteret matching
 * `"<buyer_name> AS"` when the pasted text omitted a legal form.
 * Never applied silently; the caller asks the user to confirm first.
 */
export interface RegisterBuyerSuggestion {
  orgnr: string;
  name: string;
  organisation_form: string | null;
  organisation_form_description: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  country: string | null;
  bankrupt: boolean;
  under_liquidation: boolean;
}

export interface ClarificationPatch {
  party_id?: number | null;
  clear_party?: boolean;
  buyer_name?: string | null;
  buyer_orgnr?: string | null;
  clear_buyer_orgnr?: boolean;
  buyer_orgnr_source?: 'tekst' | 'enhetsregisteret' | null;
  buyer_is_business?: boolean | null;
  buyer_address_line?: string | null;
  buyer_postal_code?: string | null;
  buyer_city?: string | null;
  buyer_country?: string | null;
  invoice_email?: string | null;
  delivery_date?: string | null;
  delivery_place?: string | null;
  due_date?: string | null;
  buyer_reference?: string | null;
  order_reference?: string | null;
  project_reference?: string | null;
  project_id?: number | null;
  dimension_value_ids?: number[] | null;
  currency_code?: string | null;
  language?: 'nb' | 'en' | null;
  note?: string | null;
  line_index?: number | null;
  tax_code?: string | null;
  unit_price?: string | null;
  lines?: DraftedLine[] | null;
  buyer_suggestion_choice?: 'accept' | 'dismiss' | null;
}

export interface ClarificationOption {
  id: string;
  label: string;
  detail?: string | null;
  style?: 'primary' | 'secondary';
  patch?: ClarificationPatch | null;
  reply_text?: string | null;
}

export interface DraftClarification {
  key: string;
  kind: 'confirm' | 'choice' | 'input';
  question: string;
  meta?: string | null;
  blocking?: boolean;
  options?: ClarificationOption[];
  allow_free_text?: boolean;
  input_placeholder?: string | null;
  input_submit_label?: string | null;
}

/**
 * A proposed invoice, named field for field as a draft takes it.
 *
 * Every field the pasted text did not state is null: nothing is filled in by
 * guess. `party_id` is a registered customer of this company, chosen by the
 * backend against its own register and not by the model; the `buyer_*` fields
 * are what the text says either way.
 */
export interface FakturaDraft {
  party_id: number | null;
  party_match: PartyMatch | null;
  buyer_name: string | null;
  buyer_orgnr: string | null;
  /**
   * Where `buyer_orgnr` came from: the text, by its check digit, or
   * Enhetsregisteret, because exactly one unit there has the name the text gave.
   */
  buyer_orgnr_source: 'tekst' | 'enhetsregisteret' | null;
  /**
   * Suggested active AS company in Enhetsregisteret when the text gave a bare
   * name without a legal form and no registered customer matched.
   */
  buyer_register_suggestion?: RegisterBuyerSuggestion | null;
  buyer_address_line: string | null;
  buyer_postal_code: string | null;
  buyer_city: string | null;
  /** True for an orgnr in the text or the register, or on the matched customer; null proves nothing. */
  buyer_is_business: boolean | null;
  /** Where the text asks for the invoice to be sent. Not on the invoice. */
  invoice_email: string | null;
  delivery_date: string | null;
  delivery_place: string | null;
  due_date: string | null;
  buyer_reference: string | null;
  /** The buyer's purchase order number (BT-13); absent from older backends. */
  order_reference?: string | null;
  /** Optional free text («Fritekst på fakturaen»); absent from older backends. */
  note?: string | null;
  currency_code?: string | null;
  language?: string | null;
  document_discount_percent?: string | null;
  document_discount_amount?: string | null;
  /** Set when revising an existing open invoice draft via multi-turn AI editing. */
  edit_draft_id?: number | null;
  lines: DraftedLine[];
  warnings: string[];
  /** Structured follow-up questions/confirmations rendered generically by every KI surface. */
  clarifications?: DraftClarification[];
  /** The KI level that answered, or null when no model was asked. */
  ki_level?: KiLevel | null;
  /** Concrete model ID and checkpoint revision that actually answered. */
  ki_model?: string | null;
  ki_model_revision?: string | null;
}

/** The number and KID the next issued invoice would get. Reserves nothing. */
export interface ChangeInvoiceDatePayload {
  issue_date: string;
  due_date?: string | null;
  delivery_date?: string | null;
  note?: string | null;
}

export interface ChangeInvoiceDatePreview {
  original_document_number: string;
  original_issue_date: string;
  new_issue_date: string;
  new_due_date: string | null;
  new_delivery_date: string | null;
  credit_note_date: string;
  credit_note_same_period: boolean;
  previous_month_end_lawful_date?: string | null;
  next_credit_note_number: string;
  next_invoice_number: string;
  was_sent_to_customer: boolean;
  sent_channels: string[];
  payments_to_transfer_count: number;
  payments_to_transfer_amount: string;
  payments_to_transfer_nok: string;
  payment_transfer_date: string | null;
  currency_code: string;
  warnings: Violation[];
  blocking: Violation[];
  can_proceed: boolean;
}

export interface ChangeInvoiceDateResponse {
  original: Faktura;
  credit_note: Faktura;
  replacement: Faktura;
  payment_transfer_voucher_id: number | null;
  payment_transfer_voucher_no: string | null;
  transferred_payment_amount: string;
  transferred_payment_nok: string;
  credit_note_date: string;
  credit_note_same_period: boolean;
  was_sent_to_customer: boolean;
  sent_channels: string[];
  warnings: Violation[];
}

export interface NextNumber {
  document_number: string;
  /** The issue date (YYYYMMDD), invoice number and a check digit, the same whoever it is to. */
  payment_reference: string;
  /** Optional configured invoice-series prefix (used by live KID previews). */
  prefix?: string;
}

export type InvoiceNumberFormat = 'year_sequence' | 'sequential';
export type InvoiceYearSeparator = '-' | '';

/** Company invoice numbering configuration, preview, and § 5-1-3 bounds. */
export interface InvoiceNumberSeries {
  number_format: InvoiceNumberFormat;
  prefix?: string;
  can_change_prefix?: boolean;
  sequence_digits: number;
  year_digits: number;
  year_separator: InvoiceYearSeparator;
  sequential_digits: number;
  current_year: number;
  next_number: number;
  next_document_number: string;
  next_payment_reference: string;
  minimum_next_number: number;
  highest_issued_number: number | null;
  sequential_next_number: number;
  sequential_minimum_next_number: number;
  sequential_highest_issued: number | null;
  year_next_number: number;
  year_minimum_next_number: number;
  year_highest_issued: number | null;
  issued_count: number;
}

export interface UpdateInvoiceNumberSeriesPayload {
  number_format?: InvoiceNumberFormat;
  prefix?: string;
  next_number?: number;
  year?: number;
  sequence_digits?: number;
  year_separator?: InvoiceYearSeparator;
}

export interface FakturaListQuery {
  status?: 'utkast' | 'utstedt';
  document_type?: DocumentType;
  party_id?: number;
  payment_state?: PaymentState;
  overdue_only?: boolean;
  exclude_credited?: boolean;
  fra?: string;
  til?: string;
  sok?: string;
  limit?: number;
  offset?: number;
}

/**
 * Preview the next invoice number and its KID.
 *
 * A preview and not a reservation: an invoice issued in between moves the
 * series on, so the interface labels it rather than presenting it as settled.
 */
export const getNextFakturaNumber = (
  companyId: number,
  on?: string,
  bankAccountId?: number | null,
): Promise<NextNumber> => {
  const params = new URLSearchParams();
  if (on) params.set('on', on);
  if (bankAccountId !== null && bankAccountId !== undefined) {
    params.set('bank_account_id', String(bankAccountId));
  }
  const qs = params.toString();
  return request<NextNumber>(
    `/api/v1/companies/${companyId}/faktura/neste-nummer${qs ? `?${qs}` : ''}`,
  );
};

export const getInvoiceNumberSeries = (companyId: number): Promise<InvoiceNumberSeries> =>
  request<InvoiceNumberSeries>(`/api/v1/companies/${companyId}/faktura/nummerserie`);

export const updateInvoiceNumberSeries = (
  companyId: number,
  payload: UpdateInvoiceNumberSeriesPayload,
): Promise<InvoiceNumberSeries> =>
  json<InvoiceNumberSeries>(`/api/v1/companies/${companyId}/faktura/nummerserie`, 'PUT', payload);

export const getFakturaCatalogue = (): Promise<FakturaCatalogue> =>
  request<FakturaCatalogue>('/api/v1/faktura/katalog');

export const listFaktura = (
  companyId: number,
  limitOrQuery: number | FakturaListQuery = 100,
): Promise<Faktura[]> => {
  if (typeof limitOrQuery === 'number') {
    return request<Faktura[]>(`/api/v1/companies/${companyId}/faktura?limit=${limitOrQuery}`);
  }
  const params = new URLSearchParams();
  if (limitOrQuery.status !== undefined) params.set('status', limitOrQuery.status);
  if (limitOrQuery.document_type !== undefined)
    params.set('document_type', limitOrQuery.document_type);
  if (limitOrQuery.party_id !== undefined) params.set('party_id', String(limitOrQuery.party_id));
  if (limitOrQuery.payment_state !== undefined)
    params.set('payment_state', limitOrQuery.payment_state);
  if (limitOrQuery.overdue_only) params.set('overdue_only', 'true');
  if (limitOrQuery.exclude_credited) params.set('exclude_credited', 'true');
  if (limitOrQuery.fra !== undefined && limitOrQuery.fra !== '') params.set('fra', limitOrQuery.fra);
  if (limitOrQuery.til !== undefined && limitOrQuery.til !== '') params.set('til', limitOrQuery.til);
  if (limitOrQuery.sok !== undefined && limitOrQuery.sok.trim() !== '')
    params.set('sok', limitOrQuery.sok.trim());
  params.set('limit', String(limitOrQuery.limit ?? 100));
  if (limitOrQuery.offset !== undefined && limitOrQuery.offset > 0)
    params.set('offset', String(limitOrQuery.offset));
  return request<Faktura[]>(`/api/v1/companies/${companyId}/faktura?${params.toString()}`);
};

export const getFaktura = (companyId: number, documentId: number): Promise<Faktura> =>
  request<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}`);

export const createFaktura = (companyId: number, payload: FakturaPayload): Promise<Faktura> =>
  json<Faktura>(`/api/v1/companies/${companyId}/faktura`, 'POST', payload);

export const updateFaktura = (
  companyId: number,
  documentId: number,
  payload: FakturaPayload,
): Promise<Faktura> =>
  json<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}`, 'PATCH', payload);

export const deleteFaktura = (companyId: number, documentId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/faktura/${documentId}`, {
    method: 'DELETE',
  });

/** Create a fresh unnumbered draft copied from an existing invoice, draft, or credit note. */
export const copyFaktura = (companyId: number, documentId: number): Promise<Faktura> =>
  request<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}/kopier`, {
    method: 'POST',
  });

/**
 * What still stands between this draft and a lawful invoice.
 *
 * Safe to call as often as the form likes: it reads, and it runs exactly the
 * checks issuing will run.
 */
export const checkFaktura = (companyId: number, documentId: number): Promise<Violation[]> =>
  request<Violation[]>(`/api/v1/companies/${companyId}/faktura/${documentId}/kontroll`);

/** Irreversible: numbers the document, posts it, freezes its EHF, files its PDF. */
export const issueFaktura = (
  companyId: number,
  documentId: number,
  payload?: { issue_date?: string | null },
): Promise<Faktura> =>
  payload?.issue_date
    ? json<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}/utsted`, 'POST', payload)
    : request<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}/utsted`, {
        method: 'POST',
      });

export const previewChangeFakturaDate = (
  companyId: number,
  documentId: number,
  payload: ChangeInvoiceDatePayload,
): Promise<ChangeInvoiceDatePreview> =>
  json<ChangeInvoiceDatePreview>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/endre-dato/forhandsvis`,
    'POST',
    payload,
  );

export const changeFakturaDate = (
  companyId: number,
  documentId: number,
  payload: ChangeInvoiceDatePayload,
): Promise<ChangeInvoiceDateResponse> =>
  json<ChangeInvoiceDateResponse>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/endre-dato`,
    'POST',
    payload,
  );

export const changeFakturaDueDate = (
  companyId: number,
  documentId: number,
  dueDate: string,
): Promise<Faktura> =>
  json<Faktura>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/forfallsdato`,
    'PATCH',
    { due_date: dueDate },
  );

export const creditFaktura = (
  companyId: number,
  documentId: number,
  noteOrPayload?: string | CreditNotePayload | null,
): Promise<Faktura> => {
  const body: CreditNotePayload =
    typeof noteOrPayload === 'string' || noteOrPayload === null || noteOrPayload === undefined
      ? { note: noteOrPayload ?? null }
      : noteOrPayload;
  return json<Faktura>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/kreditnota`,
    'POST',
    body,
  );
};

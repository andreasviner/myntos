import {
  API_BASE_URL,
  fetchCompanyBlob,
  json,
  queryString,
  request,
  requestBlob,
} from './core';

// --- Cash flow ------------------------------------------------------------------

export type Direction = 'inn' | 'ut';

export interface CashFlowType {
  code: string;
  label: string;
  direction: Direction;
  account_number: string;
  default_tax_code: string;
  note: string;
  /**
   * The category this one reverses, when it is a refund or a kreditnota.
   *
   * A reversal does not book where its own direction suggests: a refund is
   * money in that goes back to the account the purchase came from, and a
   * kreditnota is money out that goes back to the account the sale came from.
   * Sixteen of the first and six of the second, so both are grouped apart in
   * the list rather than left to bury the ordinary ways money moves.
   */
  reverses: string | null;
  /** Only in a company's own catalogue: the type of the category's account. */
  account_type?: AccountType | null;
  /**
   * The add-on the category belongs to (`landbruk`), or null for the ones every
   * business has. Only an add-on the company has switched on reaches the page.
   */
  segment?: string | null;
  /**
   * The side of the trade: `inn` a sale, `ut` a purchase. The same as
   * `direction` except on a reversal, where the bank moved the other way.
   * «Mva-kode» offers the codes of this side (lib/taxcodes.ts).
   */
  books_as: Direction;
  /**
   * Whether posting under this category normally requires an attached
   * document (receipt or invoice) under bokføringsloven.
   */
  requires_bilag?: boolean;
}

export type AccountType = 'eiendel' | 'gjeld' | 'egenkapital' | 'inntekt' | 'kostnad';

/** What a code is in the MVA-melding: output VAT, input VAT, or reverse charge. */
export type TaxCodeKind = 'utgaaende' | 'inngaaende' | 'omvendt';

export interface TaxCode {
  code: string;
  description: string;
  rate_percent: string;
  /** Null for 0, which goes with either side; absent on a code kept only for a correction. */
  kind?: TaxCodeKind | null;
}

export interface Catalogue {
  types: CashFlowType[];
  tax_codes: TaxCode[];
  max_attachment_bytes: number;
}

/**
 * The catalogue as one company's books see it today.
 *
 * The default VAT codes follow the company's registration status, only the codes
 * it may use are offered, and a category whose account has been deactivated is
 * left out. The entry form loads this one; the shared catalogue is for signup.
 */
export interface CompanyCatalogue extends Catalogue {
  vat_registered: boolean;
  vat_registered_from: string | null;
  vat_registered_until: string | null;
  /** Active accounts a category may be moved to, beside its own. */
  accounts: { number: string; description: string; account_type: AccountType }[];
  /** Standard NS 4102 accounts not yet in the chart that auto-seed on direct booking (e.g. 8079). */
  standard_accounts?: { number: string; description: string; account_type: AccountType }[];
  /** The add-ons these books have (`landbruk`), whose categories are in `types`. */
  segments: string[];
}

export interface AttachmentInfo {
  id: number;
  filename: string;
  /** Sniffed on upload, not taken from the browser. Decides the badge. */
  content_type: string;
  byte_size: number;
  sha256: string;
}

export interface RemovedAttachmentInfo {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
  removed_at: string;
  removed_by_name: string | null;
  removed_reason: string | null;
}

/** One structured clarification or confirmation choice captured during entry creation. */
export interface BookingContextChoice {
  key: string;
  question?: string;
  answer?: string | null;
  action?: string | null;
  kind?: 'option' | 'free_text' | 'skipped' | 'bypass';
}

/** Field-level diff where the final saved value differed from KI's proposal. */
export interface BookingFieldOverride {
  proposed?: string | null;
  chosen?: string | null;
}

/** Structured internal provenance saved alongside a voucher or invoice draft. */
export interface BookingContextPayload {
  entry_source?:
    | 'manual'
    | 'ki_prefill'
    | 'ki_chat'
    | 'mottak_ai'
    | 'leverandor_ai'
    | 'faktura_ai'
    | 'import'
    | 'recurring';
  ki_level?: string | null;
  ki_model?: string | null;
  ki_model_revision?: string | null;
  human_note?: string | null;
  user_prompt?: string | null;
  ki_note?: string | null;
  choices?: BookingContextChoice[];
  was_manually_edited?: boolean;
  edited_fields?: string[];
  ki_overrides?: Record<string, BookingFieldOverride>;
}

export interface CashFlowEntry {
  id: number;
  voucher_no: string;
  occurred_on: string;
  direction: Direction;
  type_code: string | null;
  type_label: string | null;
  gross_amount: string;
  net_amount: string;
  vat_amount: string;
  account_number: string;
  account_description: string;
  tax_code: string | null;
  party_id: number | null;
  party_name: string | null;
  payment_account: string;
  description: string;
  is_reversal: boolean;
  reversed_by_id: number | null;
  /**
   * The entry this one was posted to replace, when it came from an edit.
   *
   * An edit leaves three vouchers: the original, its reversal and this one.
   * The link is what lets the register show them as one correction rather than
   * as three unrelated payments, and it comes from the database rather than
   * from matching dates and amounts, which would eventually pair two genuine
   * payments made the same day.
   */
  corrects_id: number | null;
  /**
   * Who entered it, from the session that posted the voucher.
   *
   * `null` for an entry made before the backend recorded this, and for one
   * whose author has since been erased: the entry outlives the account, which
   * is bokføringsloven working as intended. Both cases read as «ukjent». See
   * `lib/authors.ts`, which is also where the rule about *when* to show the
   * mark lives.
   *
   * The id comes along so two colleagues who share a name can still be told
   * apart, and so grouping never matches on a string a person typed.
   */
  created_by_id: number | null;
  created_by_name: string | null;
  /**
   * The key the author worked through, by the name its person gave it, when
   * the entry came from an agent or an integration rather than a page.
   * `null` for everything typed by hand. See docs/agents-and-api.md rule 6.
   */
  created_via: string | null;
  attachments: AttachmentInfo[];
  /** Files previously attached to this voucher and marked removed in the § 13 audit trail. */
  removed_attachments?: RemovedAttachmentInfo[];
  /**
   * The lines of a composite entry (`type_code` `sammensatt`): one payment,
   * several trades behind it. Empty for an ordinary entry. On a composite entry
   * `tax_code` is null, since each line has its own.
   */
  parts: CashFlowPart[];
  /**
   * The avdeling, prosjekt or driftsgren the entry is on, at most one value per
   * dimension (`listDimensions`). Empty on a composite entry, whose lines each
   * carry their own in `parts`.
   */
  dimension_value_ids: number[];
  /** Optional human-written internal note («Internt notat») for edit prefill and review. */
  internal_note?: string | null;
}

/** One line of a composite entry. */
export interface CashFlowPart {
  type_code: string | null;
  type_label: string | null;
  /** Which way this line moved money, which on a settlement differs per line. */
  direction: Direction;
  gross_amount: string;
  net_amount: string;
  vat_amount: string;
  account_number: string;
  account_description: string;
  tax_code: string | null;
  description: string;
  dimension_value_ids: number[];
  /** Optional human-written internal note («Internt notat») for edit prefill and review. */
  internal_note?: string | null;
}

/** The voucher type of a composite entry, as the register reads it back. */
export const COMPOSITE_TYPE = 'sammensatt';

/**
 * The voucher type of a customer's payment of an invoice, registered on
 * /faktura/ or from a bank line. Its 1500 line names the invoice, and a
 * correction would have to carry that name through a form that does not know
 * invoices exist, so the server refuses one: the register offers «Reverser»
 * only, and the payment is registered again where it came from.
 */
export const INVOICE_PAYMENT_TYPE = 'innbetaling_faktura';

/** Where the payment moved through in In and out (`1920`, `2385`, or `1900`). */
export type CashFlowPaymentMethod = 'bank' | 'kredittkort' | 'kontant';

/** What a composite entry is posted with. */
export interface CompositeEntry {
  occurred_on: string;
  description: string;
  payment_method: CashFlowPaymentMethod;
  party_id?: number | null;
  internal_note?: string | null;
  booking_context?: BookingContextPayload | null;
  lines: {
    type_code: string;
    gross_amount: string;
    tax_code?: string | null;
    account_number?: string | null;
    description?: string | null;
    project_id?: number | null;
    /** Per line, because one settlement can be several driftsgrener. */
    dimension_value_ids?: number[];
  }[];
}

export interface TypeTotal {
  type_code: string | null;
  type_label: string | null;
  direction: Direction;
  total: string;
  count: number;
}

export interface Summary {
  financial_year: number;
  total_in: string;
  total_out: string;
  net: string;
  entry_count: number;
  /** The year's VAT on sales and purchases, settlements of filed terms left out. */
  output_vat: string;
  input_vat: string;
  /**
   * What is owed now, across every year: open terms plus filed terms not yet
   * paid (2700, 2710 and 2740). Positive is owed to Skatteetaten.
   */
  vat_position: string;
  /** The part of `vat_position` filed and settled onto 2740, its payment not yet posted. */
  vat_settled: string;
  /** What the bank accounts and the cash box hold, across every year. */
  cash_position: string;
  /** Open balance on 2385 Kredittkortgjeld across every year (positive = owed). */
  credit_card_balance: string;
  /** Open balance on 2930/2600/2770 payroll liabilities not yet paid out from bank. */
  payroll_payable?: string;
  /** The date of the last voucher in the books, any year, or null when nothing is posted. */
  books_through: string | null;
  /**
   * `books_through` when the VAT deadline of the period the books stop in has
   * passed with nothing posted since: `vat_position` is that day's, not
   * today's. Null while the books are current, including on 1 January.
   */
  positions_as_of: string | null;
  by_type: TypeTotal[];
}

/** One active voucher in this company that already holds a file with the same SHA-256. */
export interface DuplicateDocumentMatch {
  sha256: string;
  attachment_id: number;
  filename: string;
  uploaded_at: string;
  voucher_id: number;
  voucher_no: string;
  financial_year: number;
  occurred_on: string;
  description: string;
  journal_id: string;
}

export interface DuplicateDocumentCheckResult {
  matches: DuplicateDocumentMatch[];
}

export const getCompanyCatalogue = (
  companyId: number,
  dato?: string,
): Promise<CompanyCatalogue> => {
  const query = dato ? `?dato=${encodeURIComponent(dato)}` : '';
  return request<CompanyCatalogue>(`/api/v1/companies/${companyId}/cashflow/types${query}`);
};

export interface CashFlowListFilter {
  financial_year?: number;
  direction?: Direction;
  fra?: string;
  til?: string;
  party_id?: number;
  sok?: string;
  include_reversed?: boolean;
  limit?: number;
  offset?: number;
}

export const listCashFlow = (
  companyId: number,
  limitOrFilter: number | CashFlowListFilter = 100,
): Promise<CashFlowEntry[]> => {
  if (typeof limitOrFilter === 'number') {
    return request<CashFlowEntry[]>(
      `/api/v1/companies/${companyId}/cashflow?limit=${limitOrFilter}`,
    );
  }
  const qs = queryString({
    financial_year:
      limitOrFilter.financial_year === undefined ? undefined : String(limitOrFilter.financial_year),
    direction: limitOrFilter.direction,
    fra: limitOrFilter.fra,
    til: limitOrFilter.til,
    party_id: limitOrFilter.party_id === undefined ? undefined : String(limitOrFilter.party_id),
    sok: limitOrFilter.sok,
    include_reversed: limitOrFilter.include_reversed,
    limit: String(limitOrFilter.limit ?? 200),
    offset: limitOrFilter.offset === undefined ? undefined : String(limitOrFilter.offset),
  });
  return request<CashFlowEntry[]>(`/api/v1/companies/${companyId}/cashflow${qs}`);
};

export const getSummary = (companyId: number, financialYear?: number): Promise<Summary> =>
  request<Summary>(
    `/api/v1/companies/${companyId}/cashflow/summary` +
      (financialYear === undefined ? '' : `?financial_year=${financialYear}`),
  );

export const recordCashFlow = (
  companyId: number,
  payload: {
    type_code: string;
    occurred_on: string;
    gross_amount: string;
    description: string;
    tax_code?: string | null;
    vat_amount?: string | null;
    payment_method: CashFlowPaymentMethod;
    payment_account_number?: string | null;
    party_id?: number | null;
    account_number?: string | null;
    dimension_value_ids?: number[];
    internal_note?: string | null;
    booking_context?: BookingContextPayload | null;
  },
): Promise<CashFlowEntry> =>
  json<CashFlowEntry>(`/api/v1/companies/${companyId}/cashflow`, 'POST', payload);

/**
 * Change a registered payment.
 *
 * A posted voucher cannot be altered, so the backend reverses the original and
 * posts the corrected version, both in one transaction. The register ends up
 * showing three entries; the user sees one edit. Returns the corrected entry.
 */
/** Post one payment that is several trades: a settlement, a payout less fees. */
export const recordComposite = (
  companyId: number,
  payload: CompositeEntry,
): Promise<CashFlowEntry> =>
  json<CashFlowEntry>(`/api/v1/companies/${companyId}/cashflow/sammensatt`, 'POST', payload);

/**
 * Replace a posted entry, ordinary or composite, with a composite one: the
 * original is reversed and the replacement posted in the same request, as for
 * `editCashFlow`.
 */
export const editComposite = (
  companyId: number,
  voucherId: number,
  payload: CompositeEntry,
): Promise<CashFlowEntry> =>
  json<CashFlowEntry>(
    `/api/v1/companies/${companyId}/cashflow/sammensatt/${voucherId}`,
    'PUT',
    payload,
  );

export const editCashFlow = (
  companyId: number,
  voucherId: number,
  payload: {
    type_code: string;
    occurred_on: string;
    gross_amount: string;
    description: string;
    tax_code?: string | null;
    vat_amount?: string | null;
    payment_method: CashFlowPaymentMethod;
    payment_account_number?: string | null;
    party_id?: number | null;
    account_number?: string | null;
    dimension_value_ids?: number[];
    internal_note?: string | null;
    booking_context?: BookingContextPayload | null;
  },
): Promise<CashFlowEntry> =>
  json<CashFlowEntry>(`/api/v1/companies/${companyId}/cashflow/${voucherId}`, 'PUT', payload);

export const reverseCashFlow = (companyId: number, voucherId: number): Promise<CashFlowEntry> =>
  request<CashFlowEntry>(`/api/v1/companies/${companyId}/cashflow/${voucherId}/reversal`, {
    method: 'POST',
  });

export interface CashFlowImportRow {
  row_number: number;
  occurred_on: string | null;
  direction: Direction | null;
  type_code: string | null;
  type_label: string | null;
  account_number: string | null;
  tax_code: string | null;
  description: string;
  party_name: string | null;
  party_action: string;
  payment_method: CashFlowPaymentMethod;
  net_amount: string;
  vat_amount: string;
  gross_amount: string;
  explicit_vat_amount: string | null;
  vat_free_amount: string;
  high_vat_warning?: boolean;
  reverse_charge?: boolean;
  reverse_charge_deductible?: boolean;
  requires_bilag: boolean;
  possible_duplicate: boolean;
  status: string;
  message: string;
  voucher_id: number | null;
  voucher_no: string | null;
}

export interface CashFlowImportResponse {
  company_id: number;
  dry_run: boolean;
  total_rows: number;
  valid_count: number;
  booked_count: number;
  error_count: number;
  duplicate_warning_count: number;
  high_vat_warning_count?: number;
  missing_bilag_count: number;
  total_in: string;
  total_out: string;
  net: string;
  total_vat: string;
  total_reverse_charge_vat?: string;
  reverse_charge_count?: number;
  total_credit_card: string;
  rows: CashFlowImportRow[];
}

export interface CashFlowImportRowInput {
  row_number: number;
  occurred_on?: string | null;
  direction?: Direction | null;
  type_code?: string | null;
  account_number?: string | null;
  tax_code?: string | null;
  description?: string;
  party_name?: string | null;
  orgnr?: string | null;
  payment_method?: CashFlowPaymentMethod;
  gross_amount?: string | null;
  explicit_vat_amount?: string | null;
}

export interface CashFlowImportRowsPayload {
  create_missing_parties: boolean;
  rows: CashFlowImportRowInput[];
}

export const downloadCashFlowImportTemplate = (
  companyId: number,
  lang?: 'nb' | 'en',
): Promise<Blob> => {
  const qs = lang ? `?lang=${encodeURIComponent(lang)}` : '';
  return requestBlob(`/api/v1/companies/${companyId}/cashflow/import/mal.xlsx${qs}`);
};

export const previewCashFlowImport = (
  companyId: number,
  file: File,
  options: { createMissingParties?: boolean } = {},
): Promise<CashFlowImportResponse> => {
  const qs = new URLSearchParams({
    create_missing_parties: options.createMissingParties === false ? 'false' : 'true',
  });
  const form = new FormData();
  form.append('file', file);
  return request<CashFlowImportResponse>(
    `/api/v1/companies/${companyId}/cashflow/import/kontroll?${qs.toString()}`,
    { method: 'POST', body: form },
  );
};

export const previewCashFlowImportRows = (
  companyId: number,
  payload: CashFlowImportRowsPayload,
): Promise<CashFlowImportResponse> =>
  json<CashFlowImportResponse>(
    `/api/v1/companies/${companyId}/cashflow/import/rader/kontroll`,
    'POST',
    payload,
  );

export const importCashFlowRows = (
  companyId: number,
  payload: CashFlowImportRowsPayload,
): Promise<CashFlowImportResponse> =>
  json<CashFlowImportResponse>(
    `/api/v1/companies/${companyId}/cashflow/import/rader`,
    'POST',
    payload,
  );

export const uploadDocument = (
  companyId: number,
  voucherId: number,
  file: File,
): Promise<AttachmentInfo> => {
  const form = new FormData();
  form.append('file', file);
  // No Content-Type header: the browser must set the multipart boundary itself.
  return request<AttachmentInfo>(`/api/v1/companies/${companyId}/cashflow/${voucherId}/dokument`, {
    method: 'POST',
    body: form,
  });
};

/**
 * Check whether any of the given SHA-256 digests already exist on an active
 * voucher in this company's bilag archive. Advisory preview: stores nothing.
 */
export const checkDuplicateDocuments = (
  companyId: number,
  sha256: string[],
): Promise<DuplicateDocumentCheckResult> =>
  json<DuplicateDocumentCheckResult>(`/api/v1/companies/${companyId}/dokument/duplikatsjekk`, 'POST', {
    sha256,
  });

export const documentUrl = (companyId: number, attachmentId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/dokument/${attachmentId}`;

/**
 * Mark a mistakenly uploaded bilag attachment as removed while preserving the
 * underlying file and metadata for the five-year bokføringsloven § 13 audit trail.
 */
export const removeDocument = (
  companyId: number,
  attachmentId: number,
  reason?: string | null,
): Promise<RemovedAttachmentInfo> =>
  json<RemovedAttachmentInfo>(`/api/v1/companies/${companyId}/dokument/${attachmentId}/fjern`, 'POST', {
    reason: reason ?? null,
  });

// --- Document archive (dokumentarkiv) ---------------------------------------------

/**
 * One paper in the company's document archive: a loan agreement, a contract,
 * a lease. Unlike a bilag on a voucher it can be renamed, refiled and deleted.
 * Each link is null when it is not filed there, including after the customer,
 * loan or contract it was filed under has been deleted.
 */
export interface ArchiveDocument {
  id: number;
  company_id: number;
  title: string;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
  uploaded_at: string;
  uploaded_by_user_id: number | null;
  uploaded_by_name: string | null;
  party_id: number | null;
  party_name: string | null;
  loan_id: number | null;
  loan_name: string | null;
  contract_id: number | null;
  contract_title: string | null;
}

/** What a document is filed under. A key left out is not sent. */
export interface ArchiveFiling {
  party_id?: number | null;
  loan_id?: number | null;
  contract_id?: number | null;
}

export const listArchiveDocuments = (companyId: number): Promise<ArchiveDocument[]> =>
  request<ArchiveDocument[]>(`/api/v1/companies/${companyId}/dokumentarkiv`);

export const uploadArchiveDocument = (
  companyId: number,
  file: File,
  options: { title?: string } & ArchiveFiling = {},
): Promise<ArchiveDocument> => {
  const form = new FormData();
  form.append('file', file);
  const title = options.title?.trim();
  if (title) form.append('title', title);
  // A form field cannot be null: an absent link is simply not sent.
  for (const key of ['party_id', 'loan_id', 'contract_id'] as const) {
    const value = options[key];
    if (typeof value === 'number') form.append(key, String(value));
  }
  // No Content-Type header: the browser must set the multipart boundary itself.
  return request<ArchiveDocument>(`/api/v1/companies/${companyId}/dokumentarkiv`, {
    method: 'POST',
    body: form,
  });
};

export const updateArchiveDocument = (
  companyId: number,
  documentId: number,
  changes: { title?: string } & ArchiveFiling,
): Promise<ArchiveDocument> =>
  json<ArchiveDocument>(
    `/api/v1/companies/${companyId}/dokumentarkiv/${documentId}`,
    'PATCH',
    changes,
  );

export const deleteArchiveDocument = (companyId: number, documentId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/dokumentarkiv/${documentId}`, {
    method: 'DELETE',
  });

/** A plain link to the file. Always served as a download, never shown in the page. */
export const archiveDocumentUrl = (companyId: number, documentId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/dokumentarkiv/${documentId}/fil`;

const PREVIEWABLE_DOCUMENT_TYPES = new Set([
  'application/pdf',
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/gif',
  'image/heic',
  'image/heif',
]);

const THUMBNAIL_IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp']);

/**
 * Fetch a voucher attachment (`application/pdf` or safe raster `image/*`) as a
 * Blob for inline preview inside a page (docs/frontend-conventions.md).
 *
 * Runs the company-wall check first and returns `null` unless the response
 * carries an expected non-scriptable media type (rejects HTML and SVG so an
 * object URL on the site's origin can never run scripts).
 */
export const fetchDocumentBlob = (
  companyId: number,
  attachmentId: number,
  signal?: AbortSignal,
): Promise<Blob | null> =>
  fetchCompanyBlob(companyId, `/api/v1/companies/${companyId}/dokument/${attachmentId}`, {
    allowedTypes: PREVIEWABLE_DOCUMENT_TYPES,
    init: { signal },
    rethrowAbort: true,
  });

/**
 * The thumbnail of a photographed bilag, or null when there is none.
 *
 * Fetched rather than set as an `<img src>`, because an image tag is a request
 * the company wall never sees: a stale id in a listing would paint another
 * company's receipt under this company's name. So the same outward check as
 * `request()` runs first, and the picture arrives as a blob the page turns into
 * an object URL.
 *
 * Null for a 404, which is the ordinary answer for a PDF (no thumbnail is made
 * of one) and for a photo no decoder would open. The page shows the badge it
 * always showed. Any other failure is null too: a thumbnail is decoration, and
 * a register that fails to list because a picture did not load is worse.
 */
export const fetchThumbnail = (
  companyId: number,
  attachmentId: number,
): Promise<Blob | null> =>
  fetchCompanyBlob(companyId, `/api/v1/companies/${companyId}/dokument/${attachmentId}/miniatyr`, {
    allowedTypes: THUMBNAIL_IMAGE_TYPES,
  });

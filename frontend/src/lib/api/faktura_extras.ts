import { reportClientError } from '../clienterrors';
import { type AppLanguage, applyLanguageHeader, currentLanguage } from '../i18n';
import { activeCompanyId } from '../tenant';
import { API_BASE_URL, ApiError, json, messageFrom, request, WrongCompanyError } from './core';
import type {
  EhfSending,
  ExchangeRate,
  Faktura,
  InvoiceLanguage,
  LinePayload,
  LogoLayout,
  PaymentState,
  PdfStyle,
  RecurringInterval,
} from './faktura';

export type ReminderKind = 'betalingspaminnelse' | 'purring' | 'inkassovarsel';

export interface InvoiceReminder {
  id: number;
  sales_document_id: number;
  kind: ReminderKind;
  sequence_no: number;
  sent_date: string;
  new_due_date: string;
  principal_amount: string;
  fee_amount: string;
  interest_amount: string;
  /** Annual interest rate fraction, e.g. "0.120000" for 12 %. */
  interest_rate: string;
  total_amount: string;
  voucher_id: number | null;
  voucher_no: string | null;
  voucher_reversed: boolean;
  pdf_sha256: string;
  created_at: string;
}

export interface ReminderEligibility {
  can_remind: boolean;
  reason_not_eligible: string | null;
  payment_state: PaymentState;
  invoice_total: string;
  paid: string;
  reminder_charges: string;
  written_off: string;
  remaining_principal: string;
  outstanding: string;
  due_date: string | null;
  as_of_date: string;
  days_overdue: number;
  inkassosats: string;
  max_legal_fee: string;
  fee_allowed: boolean;
  fee_reason: string | null;
  inkassovarsel_allowed: boolean;
  inkassovarsel_reason: string | null;
  statutory_interest_rate: string;
  interest_days: number;
  suggested_interest: string;
  fee_bearing_notices_sent: number;
  can_write_off: boolean;
  write_off_voucher_id: number | null;
  write_off_voucher_no: string | null;
  write_off_date: string | null;
}

export interface ReminderOverview {
  document_id: number;
  document_number: string | null;
  buyer_name: string;
  eligibility: ReminderEligibility;
  reminders: InvoiceReminder[];
}

export interface ReminderPreviewRequest {
  kind: ReminderKind;
  sent_date?: string | null;
  new_due_date?: string | null;
  fee_amount?: string | null;
  include_interest?: boolean;
  interest_rate_override?: string | null;
}

export interface ReminderPreviewResponse {
  kind: ReminderKind;
  sequence_no: number;
  sent_date: string;
  new_due_date: string;
  days_overdue: number;
  invoice_total: string;
  previously_paid: string;
  prior_charges: string;
  principal_amount: string;
  max_legal_fee: string;
  fee_amount: string;
  interest_days: number;
  interest_rate: string;
  interest_amount: string;
  total_amount: string;
  will_post_voucher: boolean;
  statutory_notice: string | null;
  warnings: string[];
  allowed: boolean;
  blocking_reason: string | null;
}

export interface CreateReminderRequest extends ReminderPreviewRequest {
  note?: string | null;
}

export interface WriteOffRequest {
  written_off_on?: string | null;
  reclaim_vat?: boolean;
  reason?: string | null;
}

export interface WriteOffVatLine {
  input_tax_code: string;
  rate: string;
  net_amount: string;
  vat_amount: string;
}

export interface WriteOffResponse {
  document_id: number;
  document_number: string | null;
  voucher_id: number;
  voucher_no: string;
  written_off_on: string;
  gross_written_off: string;
  net_loss: string;
  vat_reclaimed: string;
  vat_lines: WriteOffVatLine[];
  payment_state: PaymentState;
}

export interface PdfStyleStatus {
  invoice_pdf_style: PdfStyle;
}

export interface LogoStatus {
  has_logo: boolean;
  logo_version?: string | null;
  logo_layout?: LogoLayout;
  content_type: string | null;
  width_px: number | null;
  height_px: number | null;
}

export interface CompanyLogoItem {
  company_id: number;
  logo_version: string;
  content_type: string;
  data_url: string;
}

export interface CompanyLogosResponse {
  logos: CompanyLogoItem[];
}

export interface Product {
  id: number;
  product_number: string;
  name: string;
  description: string | null;
  unit: string;
  unit_code: string;
  unit_price: string;
  cost_price: string | null;
  tax_code: string;
  sales_account_number: string;
  active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProductPayload {
  product_number?: string | null;
  name?: string;
  description?: string | null;
  unit?: string;
  unit_price?: string;
  cost_price?: string | null;
  tax_code?: string;
  sales_account_number?: string | null;
  active?: boolean;
}

export interface RecurringInvoice {
  id: number;
  party_id: number;
  party_name: string;
  title: string;
  interval: RecurringInterval;
  next_issue_date: string;
  end_date: string | null;
  payment_terms_days: number;
  language: InvoiceLanguage;
  delivery_place: string | null;
  buyer_reference: string | null;
  order_reference: string | null;
  note: string | null;
  document_discount_percent: string;
  document_discount_amount: string;
  lines: LinePayload[];
  active: boolean;
  last_generated_at: string | null;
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
  delivery_place?: string | null;
  buyer_reference?: string | null;
  order_reference?: string | null;
  note?: string | null;
  document_discount_percent?: string;
  document_discount_amount?: string;
  lines?: LinePayload[];
  active?: boolean;
}

export interface GeneratedRecurringResult {
  draft: Faktura;
  template: RecurringInvoice;
}

// --- Invoice logo ---------------------------------------------------------------

export const fetchFakturaLogo = async (companyId: number): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/faktura/logo`;
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    reportClientError(
      'wrong_company',
      new WrongCompanyError('Logo request blocked across company boundary', active, companyId),
    );
    return null;
  }
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, { credentials: 'include' });
    if (!response.ok) {
      if (response.status >= 500) {
        const ct = response.headers.get('content-type') ?? '';
        if (!ct.toLowerCase().includes('application/json')) {
          reportClientError(
            'api_unexpected_5xx',
            new ApiError(response.status, messageFrom(response.status, null), null),
          );
        }
      }
      return null;
    }
    const contentType = (response.headers.get('content-type') ?? '').split(';')[0].trim().toLowerCase();
    if (contentType !== 'image/png' && contentType !== 'image/jpeg') return null;
    return new Blob([await response.arrayBuffer()], { type: contentType });
  } catch {
    return null;
  }
};

export const uploadFakturaLogo = (companyId: number, file: File): Promise<LogoStatus> => {
  const form = new FormData();
  form.append('file', file);
  return request<LogoStatus>(`/api/v1/companies/${companyId}/faktura/logo`, {
    method: 'PUT',
    body: form,
  });
};

export const updateFakturaLogoLayout = (
  companyId: number,
  logoLayout: LogoLayout,
): Promise<LogoStatus> =>
  json<LogoStatus>(`/api/v1/companies/${companyId}/faktura/logo`, 'PATCH', {
    logo_layout: logoLayout,
  });

export const deleteFakturaLogo = (companyId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/faktura/logo`, {
    method: 'DELETE',
  });

export const updateFakturaPdfStyle = (
  companyId: number,
  pdfStyle: PdfStyle,
): Promise<PdfStyleStatus> =>
  json<PdfStyleStatus>(`/api/v1/companies/${companyId}/faktura/utseende`, 'PATCH', {
    invoice_pdf_style: pdfStyle,
  });

export const fakturaStyleExamplePdfUrl = (
  companyId: number,
  pdfStyle: PdfStyle,
  language: AppLanguage = currentLanguage(),
  logoLayout?: LogoLayout,
): string => {
  const qs = new URLSearchParams({ stil: pdfStyle, spraak: language });
  if (logoLayout !== undefined) qs.set('logo_utforming', logoLayout);
  return `${API_BASE_URL}/api/v1/companies/${companyId}/faktura/utseende/eksempel?${qs.toString()}`;
};

/**
 * Fetch an unsaved sample invoice PDF for a visual style preset (and optional
 * logo header layout override) as a Blob.
 *
 * Uses the same tenant-wall guard and strict `application/pdf` check as
 * `fetchFakturaPdf` so the example can be framed safely inside a preview
 * `<dialog>` without ever framing an API origin directly.
 */
export const fetchFakturaStyleExamplePdf = async (
  companyId: number,
  pdfStyle: PdfStyle,
  language: AppLanguage = currentLanguage(),
  logoLayout?: LogoLayout,
): Promise<Blob | null> => {
  const qs = new URLSearchParams({ stil: pdfStyle, spraak: language, inline: '1' });
  if (logoLayout !== undefined) qs.set('logo_utforming', logoLayout);
  const path = `/api/v1/companies/${companyId}/faktura/utseende/eksempel?${qs.toString()}`;
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    throw new WrongCompanyError(
      'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
      active,
      companyId,
    );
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

/**
 * Fetch logos for one or more companies on the signed-in account in a single request.
 *
 * Uses the user-level `/api/v1/companies/logos` endpoint rather than per-company
 * `/companies/{id}/...` paths so the multi-company selector and `/klienter/` can
 * display sibling company logos without weakening the single-company tenant wall.
 */
export const getCompanyLogos = (companyIds?: readonly number[]): Promise<CompanyLogosResponse> => {
  const qs =
    companyIds !== undefined && companyIds.length > 0
      ? `?company_ids=${encodeURIComponent(companyIds.join(','))}`
      : '';
  return request<CompanyLogosResponse>(`/api/v1/companies/logos${qs}`);
};

// --- Products register (produktregister) ----------------------------------------

export const listProducts = (
  companyId: number,
  options?: { activeOnly?: boolean; search?: string },
): Promise<Product[]> => {
  const params = new URLSearchParams();
  if (options?.activeOnly) params.set('active_only', 'true');
  if (options?.search && options.search.trim()) params.set('sok', options.search.trim());
  const qs = params.toString();
  return request<Product[]>(`/api/v1/companies/${companyId}/produkter${qs ? `?${qs}` : ''}`);
};

export const createProduct = (
  companyId: number,
  payload: ProductPayload & { name: string; unit_price: string },
): Promise<Product> => json<Product>(`/api/v1/companies/${companyId}/produkter`, 'POST', payload);

export const updateProduct = (
  companyId: number,
  productId: number,
  payload: ProductPayload,
): Promise<Product> =>
  json<Product>(`/api/v1/companies/${companyId}/produkter/${productId}`, 'PATCH', payload);

export const deleteProduct = (companyId: number, productId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/produkter/${productId}`, {
    method: 'DELETE',
  });

// --- Recurring invoice templates (faste fakturaer) ------------------------------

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

export interface RegisterPaymentPayload {
  paid_on: string;
  amount?: string | null;
  paid_nok?: string | null;
  settled_foreign_amount?: string | null;
  allow_overpayment?: boolean;
  payment_method: 'bank' | 'kontant';
}

export interface RegisterCreditNoteRefundPayload {
  refunded_on: string;
  amount?: string | null;
  paid_nok?: string | null;
  settled_foreign_amount?: string | null;
  payment_method: 'bank' | 'kontant';
}

/** Look up Norges Bank's published midkurs for a currency on or before `dateIso`. */
export const getExchangeRate = (
  companyId: number,
  currencyCode: string,
  dateIso?: string,
): Promise<ExchangeRate> => {
  const params = new URLSearchParams({ valuta: currencyCode });
  if (dateIso) params.set('dato', dateIso);
  return request<ExchangeRate>(
    `/api/v1/companies/${companyId}/faktura/valutakurs?${params.toString()}`,
  );
};

/**
 * The customer paid, in full or in part, on `paid_on`. Final: undone only by
 * reversing the payment voucher (`reverseInvoicePayment` / `reverseAllInvoicePayments`).
 * Amounts are decimal strings, never JS floats.
 */
export const registerInvoicePayment = (
  companyId: number,
  documentId: number,
  payload: RegisterPaymentPayload,
): Promise<Faktura> =>
  json<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}/innbetalinger`, 'POST', payload);

/**
 * Undo one customer payment on an issued invoice by posting its immutable
 * mirror reversal voucher, returning the refreshed invoice state.
 */
export const reverseInvoicePayment = (
  companyId: number,
  documentId: number,
  voucherId: number,
): Promise<Faktura> =>
  request<Faktura>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/innbetalinger/${voucherId}/reverser`,
    { method: 'POST' },
  );

/**
 * Mark a paid or partially paid invoice unpaid by atomically reversing all
 * standing payment vouchers on the invoice, returning the refreshed invoice.
 */
export const reverseAllInvoicePayments = (
  companyId: number,
  documentId: number,
): Promise<Faktura> =>
  request<Faktura>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/innbetalinger/reverser`,
    { method: 'POST' },
  );

/** Book a bank or cash refund paid back to the customer on an issued credit note. */
export const registerCreditNoteRefund = (
  companyId: number,
  documentId: number,
  payload: RegisterCreditNoteRefundPayload,
): Promise<Faktura> =>
  json<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}/refusjon`, 'POST', payload);

/** Reminder history and live Norwegian statutory eligibility for one issued invoice. */
export const getInvoiceReminders = (
  companyId: number,
  documentId: number,
  dateIso?: string,
): Promise<ReminderOverview> => {
  const query = dateIso ? `?dato=${encodeURIComponent(dateIso)}` : '';
  return request<ReminderOverview>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/purringer${query}`,
  );
};

/** Preview a payment reminder, purring, or inkassovarsel without persisting or posting. */
export const previewInvoiceReminder = (
  companyId: number,
  documentId: number,
  payload: ReminderPreviewRequest,
): Promise<ReminderPreviewResponse> =>
  json<ReminderPreviewResponse>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/purringer/forhandsvis`,
    'POST',
    payload,
  );

/** Issue a reminder, archive its PDF, and post a fee/interest voucher when non-zero. */
export const createInvoiceReminder = (
  companyId: number,
  documentId: number,
  payload: CreateReminderRequest,
): Promise<InvoiceReminder> =>
  json<InvoiceReminder>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/purringer`,
    'POST',
    payload,
  );

/** Direct download URL for an archived reminder PDF. */
export const reminderPdfUrl = (
  companyId: number,
  documentId: number,
  reminderId: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/faktura/${documentId}/purringer/${reminderId}/pdf`;

/** Write off the open balance on an unpaid invoice as bad debt (tap på fordring, 7830). */
export const writeOffInvoice = (
  companyId: number,
  documentId: number,
  payload: WriteOffRequest,
): Promise<WriteOffResponse> =>
  json<WriteOffResponse>(
    `/api/v1/companies/${companyId}/faktura/${documentId}/tapsfor`,
    'POST',
    payload,
  );

export const fakturaPdfUrl = (companyId: number, documentId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/faktura/${documentId}/pdf`;

/**
 * An invoice's PDF as a blob, for showing inside the page, or null.
 *
 * `fakturaPdfUrl` is a download: the API answers it with `Content-Disposition:
 * attachment` and, like every API answer, `X-Frame-Options: DENY`, so the page
 * cannot frame it from the API's origin. Fetched instead and handed back for
 * an object URL, which a frame on the page's own origin may show. The outward
 * check from `request()` runs first, for the reason `fetchThumbnail` gives.
 *
 * Null unless the answer says it is a PDF. An object URL takes the page's
 * origin, so anything else framed through one, an HTML error page from a proxy
 * say, would run as myntos.no. Null for any other failure too: the preview is
 * a convenience, and the download link beside it still works.
 */
export const fetchFakturaPdf = async (
  companyId: number,
  documentId: number,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/faktura/${documentId}/pdf`;
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    throw new WrongCompanyError(
      'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
      active,
      companyId,
    );
  }
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      cache: 'no-store',
    });
    const type = response.headers.get('Content-Type') ?? '';
    if (!response.ok || !type.startsWith('application/pdf')) return null;
    return await response.blob();
  } catch {
    return null;
  }
};

export const fakturaEhfUrl = (companyId: number, documentId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/faktura/${documentId}/ehf`;

/**
 * Sends the issued document's frozen EHF to the customer over Peppol.
 *
 * Nothing is e-mailed: a customer who cannot receive over Peppol is refused
 * with `recipient_not_on_peppol`, and the seller sends the PDF themselves.
 */
export const sendFaktura = (companyId: number, documentId: number): Promise<EhfSending> =>
  request<EhfSending>(`/api/v1/companies/${companyId}/faktura/${documentId}/send`, {
    method: 'POST',
  });

/** The latest send, asking the access point again while it is pending. */
export const getForsendelse = (companyId: number, documentId: number): Promise<EhfSending> =>
  request<EhfSending>(`/api/v1/companies/${companyId}/faktura/${documentId}/forsendelse`);

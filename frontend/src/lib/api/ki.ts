import type { ChatActionProposal } from '../api_autopost';
import { reportClientError } from '../clienterrors';
import { t } from '../i18n';
import { activeCompanyId } from '../tenant';
import {
  API_BASE_URL,
  ApiError,
  assertCompanyScope,
  companyInPath,
  json,
  messageFrom,
  request,
  withLanguageInit,
  WrongCompanyError,
} from './core';
import type { FakturaDraft } from './faktura';
import type { RecurringFakturaDraft } from './faktura_recurring';

// --- KI: levels, plans, subscriptions, invoices, file reading, and chat -----------

/**
 * The four levels beside every KI text box, cheapest first. `free` is unlimited
 * for every company with KI on; `medium` and `thinking` require an active KI plan
 * with weekly quota left; `ultra` runs on Google Cloud Vertex AI in the EU and
 * requires `KI Pro` or `KI Ekspert`. A paid level asked for without eligibility
 * falls back gracefully with a warning, never refused.
 */
export type KiLevel = 'free' | 'medium' | 'thinking' | 'ultra';
export type KiBillingInterval = 'monthly' | 'yearly';

/** A one-off Mollie month bought, or a checkout started. */
export interface KiPeriod {
  reference: string;
  plan: string;
  plan_name: string;
  status: 'open' | 'paid' | 'failed' | 'canceled' | 'expired';
  remaining_percent: number;
  used_percent: number;
  amount: string;
  starts_at: string | null;
  ends_at: string | null;
  /** Paid in Mollie's test mode: no money moved. */
  test: boolean;
}

export interface KiSubscription {
  plan: string;
  plan_name: string;
  billing_interval?: KiBillingInterval;
  current_period_interval?: KiBillingInterval;
  status: 'active' | 'canceling' | 'canceled';
  quota_label: string;
  price_excl_vat: string;
  vat_amount: string;
  price_incl_vat: string;
  /** Total amount (excl. VAT) already invoiced in this running billing period. */
  billed_excl_vat?: string;
  currency: string;
  billing_email: string | null;
  started_at: string;
  current_period_start: string;
  current_period_end: string;
  cancel_at_period_end: boolean;
  canceled_at: string | null;
  terms_accepted_at?: string | null;
  terms_version?: string | null;
}

export interface KiWeeklyUsage {
  week_start: string;
  resets_at: string;
  remaining_percent: number;
  used_percent: number;
}

export interface KiBillingInvoice {
  id: number;
  plan: string;
  plan_name: string;
  period_start: string;
  period_end: string;
  invoice_number: string | null;
  amount_excl_vat: string;
  vat_amount: string;
  amount_incl_vat: string;
  currency: string;
  issued_on: string;
  due_date: string;
  delivery_method: 'ehf' | 'email' | 'portal' | string;
  delivery_status: 'pending' | 'sent' | 'delivered' | 'failed' | string;
  delivered_at: string | null;
  has_pdf: boolean;
}

export interface KiSubscriptionActivation {
  subscription: KiSubscription;
  invoice: KiBillingInvoice | null;
  weekly: KiWeeklyUsage;
}

export interface KiLevelState {
  level: KiLevel;
  name: string;
  /** Whether a request asking for this level gets it now. */
  available: boolean;
}

export interface KiCustomBackendSummary {
  enabled: boolean;
  provider: 'loynd' | 'custom' | string;
  levels: KiLevel[];
}

export interface KiStatus {
  ki_enabled: boolean;
  model_available: boolean;
  /** False where this installation offers no plans: then `free` is all there is. */
  plans_on_sale: boolean;
  /** Whether the signed-in person may activate or buy a plan for this company. */
  can_buy: boolean;
  /** Whether monthly invoiced KI subscriptions are configured on this deployment. */
  subscription_available: boolean;
  /** Whether the signed-in person may manage the company's monthly KI subscription. */
  can_manage_subscription: boolean;
  /** True when this company is the deployment's own billing company (never self-invoiced). */
  is_billing_company?: boolean;
  /** Published version date of `/vilkar/#ki-planer`. */
  terms_version?: string;
  levels: KiLevelState[];
  subscription: KiSubscription | null;
  weekly: KiWeeklyUsage | null;
  current: KiPeriod | null;
  upcoming: KiPeriod[];
  custom_backend?: KiCustomBackendSummary | null;
  connected_mailboxes_count?: number;
}

export type KiCustomBackendProvider = 'loynd' | 'custom';

export interface KiCustomBackend {
  company_id: number;
  configured: boolean;
  available: boolean;
  enabled: boolean;
  provider: KiCustomBackendProvider;
  base_url: string | null;
  has_api_key: boolean;
  api_key_hint: string | null;
  medium_model: string | null;
  medium_base_url: string | null;
  has_medium_api_key: boolean;
  medium_api_key_hint: string | null;
  smart_model: string | null;
  smart_base_url: string | null;
  has_smart_api_key: boolean;
  smart_api_key_hint: string | null;
  free_model: string | null;
  free_base_url: string | null;
  has_free_api_key: boolean;
  free_api_key_hint: string | null;
  extra_body: Record<string, unknown>;
  extra_header_names: string[];
  timeout_seconds: number | null;
  privacy_acknowledged_at: string | null;
  updated_at: string | null;
  resolved_urls: Record<string, string>;
}

export interface UpdateKiCustomBackendPayload {
  enabled: boolean;
  provider: KiCustomBackendProvider;
  base_url?: string | null;
  api_key?: string | null;
  clear_api_key?: boolean;
  medium_model?: string | null;
  medium_base_url?: string | null;
  medium_api_key?: string | null;
  clear_medium_api_key?: boolean;
  smart_model?: string | null;
  smart_base_url?: string | null;
  smart_api_key?: string | null;
  clear_smart_api_key?: boolean;
  free_model?: string | null;
  free_base_url?: string | null;
  free_api_key?: string | null;
  clear_free_api_key?: boolean;
  extra_body?: Record<string, unknown>;
  extra_headers?: Record<string, string> | null;
  clear_extra_headers?: boolean;
  timeout_seconds?: number | null;
  privacy_acknowledged?: boolean;
}

export interface TestKiCustomBackendPayload extends UpdateKiCustomBackendPayload {
  use_saved?: boolean;
  level?: KiLevel | null;
}

export interface KiBackendLevelTestResult {
  level: KiLevel;
  label: string;
  model: string;
  chat_url: string;
  ok: boolean;
  http_status: number | null;
  latency_ms: number | null;
  answered_model: string | null;
  detail: string;
}

export interface KiCustomBackendTestResponse {
  company_id: number;
  ok: boolean;
  results: KiBackendLevelTestResult[];
}

export const getKiStatus = (companyId: number): Promise<KiStatus> =>
  request<KiStatus>(`/api/v1/companies/${companyId}/ki`);

/** Read this company's custom AI backend configuration (admin/owner only). */
export const getKiBackend = (companyId: number): Promise<KiCustomBackend> =>
  request<KiCustomBackend>(`/api/v1/companies/${companyId}/ki/backend`);

/** Save or update this company's custom AI backend (admin/owner only). */
export const updateKiBackend = (
  companyId: number,
  payload: UpdateKiCustomBackendPayload,
): Promise<KiCustomBackend> =>
  json<KiCustomBackend>(`/api/v1/companies/${companyId}/ki/backend`, 'PUT', payload);

/** Send a small probe completion to test custom AI backend settings (admin/owner only). */
export const testKiBackend = (
  companyId: number,
  payload: TestKiCustomBackendPayload,
): Promise<KiCustomBackendTestResponse> =>
  json<KiCustomBackendTestResponse>(`/api/v1/companies/${companyId}/ki/backend/test`, 'POST', payload);

/** Delete this company's custom AI backend and all encrypted keys (admin/owner only). */
export const deleteKiBackend = (companyId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/ki/backend`, { method: 'DELETE' });

export type KiMailboxProvider = 'microsoft' | 'imap';

export interface KiImapPreset {
  id: string;
  name: string;
  host: string;
  port: number;
  use_ssl: boolean;
  note: string;
}

export interface KiMailbox {
  id: number;
  company_id: number;
  provider: KiMailboxProvider;
  label: string;
  email_address: string;
  enabled: boolean;
  imap_host: string | null;
  imap_port: number | null;
  imap_username: string | null;
  imap_use_ssl: boolean;
  imap_folder: string | null;
  credential_hint: string | null;
  microsoft_tenant_id: string | null;
  token_expires_at: string | null;
  privacy_acknowledged_at: string | null;
  last_checked_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface KiMailboxesList {
  company_id: number;
  encryption_available: boolean;
  microsoft_configured: boolean;
  max_mailboxes: number;
  mailboxes: KiMailbox[];
  imap_presets: KiImapPreset[];
}

export interface CreateImapMailboxPayload {
  email_address: string;
  imap_host: string;
  imap_port: number;
  imap_use_ssl: boolean;
  imap_username?: string;
  password: string;
  imap_folder?: string;
  label?: string | null;
  enabled?: boolean;
  privacy_acknowledged: boolean;
}

export interface UpdateKiMailboxPayload {
  label?: string | null;
  enabled?: boolean;
  imap_host?: string | null;
  imap_port?: number | null;
  imap_use_ssl?: boolean;
  imap_username?: string | null;
  password?: string | null;
  imap_folder?: string | null;
  privacy_acknowledged?: boolean;
}

export interface StartMicrosoftMailboxPayload {
  label?: string | null;
  redirect_to?: string | null;
  privacy_acknowledged: boolean;
}

export interface StartMicrosoftMailboxResponse {
  authorize_url: string;
}

export interface KiMailboxTestResponse {
  company_id: number;
  mailbox_id: number;
  ok: boolean;
  provider: KiMailboxProvider;
  email_address: string;
  folder: string | null;
  message_count: number | null;
  latency_ms: number;
  detail: string;
}

/** List connected read-only company mailboxes for KI (admin/owner only). */
export const listKiMailboxes = (companyId: number): Promise<KiMailboxesList> =>
  request<KiMailboxesList>(`/api/v1/companies/${companyId}/ki/epost`);

/** Connect an encrypted IMAP mailbox for read-only KI search (admin/owner only). */
export const connectImapMailbox = (
  companyId: number,
  payload: CreateImapMailboxPayload,
): Promise<KiMailbox> =>
  json<KiMailbox>(`/api/v1/companies/${companyId}/ki/epost/imap`, 'POST', payload);

/** Update label, active toggle, or IMAP settings on a connected mailbox (admin/owner only). */
export const updateKiMailbox = (
  companyId: number,
  mailboxId: number,
  payload: UpdateKiMailboxPayload,
): Promise<KiMailbox> =>
  json<KiMailbox>(`/api/v1/companies/${companyId}/ki/epost/${mailboxId}`, 'PATCH', payload);

/** Run a live read-only test connection against a saved mailbox (admin/owner only). */
export const testKiMailbox = (
  companyId: number,
  mailboxId: number,
): Promise<KiMailboxTestResponse> =>
  request<KiMailboxTestResponse>(`/api/v1/companies/${companyId}/ki/epost/${mailboxId}/test`, {
    method: 'POST',
  });

/** Disconnect a company mailbox and erase its encrypted credentials (admin/owner only). */
export const disconnectKiMailbox = (companyId: number, mailboxId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/ki/epost/${mailboxId}`, { method: 'DELETE' });

/** Start Microsoft 365 / Outlook OAuth 2.0 Mail.Read connection flow (admin/owner only). */
export const startMicrosoftMailboxOAuth = (
  companyId: number,
  payload: StartMicrosoftMailboxPayload,
): Promise<StartMicrosoftMailboxResponse> =>
  json<StartMicrosoftMailboxResponse>(
    `/api/v1/companies/${companyId}/ki/epost/microsoft/start`,
    'POST',
    payload,
  );

/** Activate or switch the company's monthly or yearly invoiced KI subscription (owner only). */
export const setKiSubscription = (
  companyId: number,
  plan: string,
  billingEmail?: string | null,
  termsAccepted = true,
  billingInterval: KiBillingInterval = 'monthly',
): Promise<KiSubscriptionActivation> =>
  json<KiSubscriptionActivation>(`/api/v1/companies/${companyId}/ki/abonnement`, 'PUT', {
    plan,
    billing_interval: billingInterval,
    terms_accepted: termsAccepted,
    ...(billingEmail !== undefined && billingEmail !== null && billingEmail.trim() !== ''
      ? { billing_email: billingEmail.trim() }
      : {}),
  });

/** Cancel the company's monthly KI subscription at the end of the current period (owner only). */
export const cancelKiSubscription = (companyId: number): Promise<KiSubscription> =>
  request<KiSubscription>(`/api/v1/companies/${companyId}/ki/abonnement`, { method: 'DELETE' });

/** List monthly KI subscription invoices for this company, newest first. */
export const listKiInvoices = (companyId: number): Promise<KiBillingInvoice[]> =>
  request<KiBillingInvoice[]>(`/api/v1/companies/${companyId}/ki/fakturaer`);

/** Direct URL for downloading a monthly KI invoice PDF (session cookie authenticated). */
export const kiInvoicePdfUrl = (companyId: number, invoiceId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/ki/fakturaer/${invoiceId}/pdf`;

/**
 * Start paying for one month of a plan via Mollie. The answer's `checkout_url` is
 * Mollie's page; the browser comes back to `/ki/about/?betaling=<reference>`.
 */
export const startKiPurchase = (
  companyId: number,
  plan: string,
): Promise<{ reference: string; checkout_url: string }> =>
  json(`/api/v1/companies/${companyId}/ki/betaling`, 'POST', { plan });

/** Where a Mollie purchase stands. Asks Mollie first while it is still open. */
export const getKiPurchase = (companyId: number, reference: string): Promise<KiPeriod> =>
  request<KiPeriod>(
    `/api/v1/companies/${companyId}/ki/betaling/${encodeURIComponent(reference)}`,
  );

export interface ReadKiFileResult {
  text: string;
  empty: boolean;
  filename?: string;
  content_type?: string;
  page_count?: number | null;
  truncated?: boolean;
}

export interface KiChatAttachmentInput {
  filename: string;
  text: string;
  content_type?: string | null;
  page_count?: number | null;
  truncated?: boolean;
  /** Ephemeral base64 image data URI sent directly to multimodal chat models on the active turn. */
  image_data_uri?: string | null;
}

export interface KiChatAttachmentSummary {
  filename: string;
  content_type: string | null;
  page_count: number | null;
  char_count: number;
  truncated?: boolean;
}

/**
 * Read a picture, PDF, or text/CSV/JSON/XML file into plain text for a KI text
 * box. Digital PDFs extract locally (0 kr); images and scanned PDFs use the
 * chosen KI level (default `free` / Lite at 0 kr). Stores nothing.
 */
export const readKiFile = (
  companyId: number,
  file: File,
  level?: KiLevel,
): Promise<ReadKiFileResult> => {
  const form = new FormData();
  form.append('file', file);
  if (level !== undefined) {
    form.append('level', level);
  }
  return request(`/api/v1/companies/${companyId}/ki/les`, { method: 'POST', body: form });
};

// --- Front-page KI intent router ---------------------------------------------------

export type KiRouteActionKind =
  | 'inline_answer'
  | 'ki_chat'
  | 'faktura_fyll'
  | 'fast_faktura_fyll'
  | 'tilbud_fyll'
  | 'kontantstrom_fyll'
  | 'manuelt_bilag_fyll'
  | 'navigate';

export interface KiSuggestedLink {
  href: string;
  label: string;
  description: string;
}

export interface TilbudPrefillLine {
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  tax_code: string;
}

export interface TilbudPrefill {
  quote_kind: 'tilbud' | 'ordrebekreftelse';
  party_id: number | null;
  buyer_name: string | null;
  buyer_orgnr: string | null;
  buyer_address_line: string | null;
  buyer_postal_code: string | null;
  buyer_city: string | null;
  buyer_is_business: boolean | null;
  buyer_reference: string | null;
  delivery_date: string | null;
  valid_until: string | null;
  lines: TilbudPrefillLine[];
  warnings: string[];
}

export interface KontantstromPrefill {
  direction: 'inn' | 'ut' | null;
  description: string | null;
  gross_amount: string | null;
  occurred_on: string | null;
  party_id: number | null;
  counterparty_name: string | null;
  type_code: string | null;
  tax_code: string | null;
}

export interface ManueltBilagPrefillLine {
  account_number: string;
  description: string | null;
  debit: string;
  credit: string;
  tax_code: string | null;
}

export interface ManueltBilagPrefill {
  occurred_on: string | null;
  description: string | null;
  explanation: string | null;
  lines: ManueltBilagPrefillLine[];
}

export type KiStatusPhase = 'leser_regnskapet' | 'tenker' | 'bygger_pdf' | 'leser_lovverk';

export interface KiStatusEvent {
  fase: KiStatusPhase;
  leser_regnskapet: boolean;
  detalj?: string | null;
  ferdigheter?: string[];
}

export interface KiRouteFollowupContext {
  previous_question: string;
  previous_answer: string;
}

export interface KiRouteDecision {
  kind: KiRouteActionKind;
  href: string;
  label: string;
  summary: string;
  ki_used: boolean;
  prompt: string | null;
  answer: string | null;
  thinking?: string | null;
  reads_books?: boolean;
  links: KiSuggestedLink[];
  proposed_actions?: ChatActionProposal[];
  ki_level: KiLevel | null;
  notices: string[];
  tilbud: TilbudPrefill | null;
  kontantstrom: KontantstromPrefill | null;
  manuelt_bilag: ManueltBilagPrefill | null;
  faktura?: FakturaDraft | null;
  fast_faktura?: RecurringFakturaDraft | null;
}

export interface KiRouteStreamHandlers {
  onStatus?: (status: KiStatusEvent) => void;
  onThinking?: (text: string) => void;
  onDelta?: (text: string) => void;
  onAction?: (proposal: ChatActionProposal) => void;
  onReset?: () => void;
}

/**
 * Answer a direct question inline on the signed-in front page, or classify a
 * plain-language request into a destination page and validated prefill payload.
 */
export const routeKiIntent = (
  companyId: number,
  text: string,
  level: KiLevel = 'free',
  context?: KiRouteFollowupContext | null,
  attachments?: KiChatAttachmentInput[],
  activeInvoiceDraftId?: number | null,
): Promise<KiRouteDecision> =>
  json<KiRouteDecision>(`/api/v1/companies/${companyId}/ki/ruter`, 'POST', {
    text,
    level,
    ...(context !== undefined && context !== null
      ? {
          previous_question: context.previous_question,
          previous_answer: context.previous_answer,
        }
      : {}),
    ...(activeInvoiceDraftId !== undefined && activeInvoiceDraftId !== null
      ? { active_invoice_draft_id: activeInvoiceDraftId }
      : {}),
    ...(attachments !== undefined && attachments.length > 0 ? { attachments } : {}),
  });

/**
 * Stream a front-page KI intent decision over Server-Sent Events (`status`,
 * optional `tenker` thinking tokens, `delta` answer markdown, and final
 * `ferdig` `KiRouteDecision`).
 */
export const streamRouteKiIntent = async (
  companyId: number,
  text: string,
  level: KiLevel = 'free',
  handlers: KiRouteStreamHandlers = {},
  signal?: AbortSignal,
  context?: KiRouteFollowupContext | null,
  attachments?: KiChatAttachmentInput[],
  activeInvoiceDraftId?: number | null,
): Promise<KiRouteDecision> => {
  const path = `/api/v1/companies/${companyId}/ki/ruter/strom`;
  const scope = companyInPath(path);
  const active = activeCompanyId();
  if (scope !== null && active !== null && scope !== active) {
    const err = new WrongCompanyError(
      'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
      active,
      scope,
    );
    reportClientError('wrong_company', err);
    throw err;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      ...withLanguageInit({
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text,
          level,
          ...(context !== undefined && context !== null
            ? {
                previous_question: context.previous_question,
                previous_answer: context.previous_answer,
              }
            : {}),
          ...(activeInvoiceDraftId !== undefined && activeInvoiceDraftId !== null
            ? { active_invoice_draft_id: activeInvoiceDraftId }
            : {}),
          ...(attachments !== undefined && attachments.length > 0 ? { attachments } : {}),
        }),
        signal,
      }),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }

  if (!response.ok) {
    const bodyText = await response.text();
    let body: unknown = null;
    try {
      body = bodyText ? JSON.parse(bodyText) : null;
    } catch {
      body = null;
    }
    const code =
      typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
        ? (body as { code: string }).code
        : null;
    const err = new ApiError(response.status, messageFrom(response.status, body), code);
    if (response.status >= 500 && body === null) {
      reportClientError('api_unexpected_5xx', err);
    }
    throw err;
  }
  if (response.body === null) {
    throw new ApiError(
      0,
      t('Fikk ikke lest svaret fra serveren.', 'Could not read the response from the server.'),
      'network',
    );
  }

  const state: { decision: KiRouteDecision | null; failure: string | null } = {
    decision: null,
    failure: null,
  };
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const handle = (frame: string): void => {
    let name = '';
    const data: string[] = [];
    for (const line of frame.split('\n')) {
      if (line.startsWith('event: ')) name = line.slice('event: '.length);
      else if (line.startsWith('data: ')) data.push(line.slice('data: '.length));
    }
    if (data.length === 0) return;
    let payload: unknown;
    try {
      payload = JSON.parse(data.join('\n'));
    } catch (error) {
      reportClientError('sse_corrupt_frame', error);
      return;
    }
    if (name === 'status') handlers.onStatus?.(payload as KiStatusEvent);
    else if (name === 'tenker') handlers.onThinking?.((payload as { tekst: string }).tekst);
    else if (name === 'delta') handlers.onDelta?.((payload as { tekst: string }).tekst);
    else if (name === 'forslag') handlers.onAction?.(payload as ChatActionProposal);
    else if (name === 'nullstill') handlers.onReset?.();
    else if (name === 'ferdig') state.decision = payload as KiRouteDecision;
    else if (name === 'feil') state.failure = (payload as { melding: string }).melding;
  };

  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      buffer = buffer.replace(/\r\n/g, '\n');
      let sep = buffer.indexOf('\n\n');
      while (sep !== -1) {
        handle(buffer.slice(0, sep));
        buffer = buffer.slice(sep + 2);
        sep = buffer.indexOf('\n\n');
      }
      if (done) break;
    }
    if (buffer.trim() !== '') handle(buffer);
  } finally {
    reader.releaseLock();
  }

  if (state.failure !== null) {
    throw new ApiError(502, state.failure, 'ki_stream_failed');
  }
  if (state.decision === null) {
    throw new ApiError(
      502,
      t(
        'Svaret ble avbrutt før det ble ferdig. Prøv igjen.',
        'The response was interrupted before it finished. Please try again.',
      ),
      'ki_stream_incomplete',
    );
  }
  if (scope !== null) {
    assertCompanyScope(scope, state.decision);
  }
  return state.decision;
};

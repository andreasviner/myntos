import type { FeedbackKind, FeedbackStatus } from '../feedback';
import { t } from '../i18n';
import type { PublicIncidentView, StatusIncidentImpact, StatusIncidentState } from './auth';
import { ApiError, request, requestBlob } from './core';

// --- Tilbakemelding: feedback from anybody, kept without a name --------------------
//
// Public routes that ask nobody who is calling (docs/feedback.md). The cookie
// goes along like on every request and is not read; the reference in the
// answer is the only way back to the item, so the page shows it once and
// leaves keeping it to the person.

export interface FeedbackSent {
  /** Shown this once and never again: only its digest is stored. */
  reference: string;
  number: number;
  status: FeedbackStatus;
  created_at: string;
  /** /tilbakemelding/#ref=…, where the person follows it. */
  url: string;
}

export interface FeedbackItem {
  number: number;
  kind: FeedbackKind;
  source: 'person' | 'agent';
  text: string;
  page: string | null;
  contact_email: string | null;
  status: FeedbackStatus;
  reply: string | null;
  created_at: string;
  changed_at: string | null;
  resolved_at: string | null;
  has_screenshot?: boolean;
  screenshot_content_type?: string | null;
  screenshot_byte_size?: number | null;
}

const FEEDBACK = '/api/v1/tilbakemeldinger';

/** `source` stays the API's default, `person`: whoever presses the button on the page is one. */
export const sendFeedback = (fields: {
  kind: FeedbackKind;
  text: string;
  page: string | null;
  contact_email?: string | null;
}): Promise<FeedbackSent> =>
  request<FeedbackSent>(FEEDBACK, {
    method: 'POST',
    credentials: 'omit',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(fields),
  });

export const getFeedback = (reference: string): Promise<FeedbackItem> =>
  request<FeedbackItem>(`${FEEDBACK}/${encodeURIComponent(reference)}`, {
    credentials: 'omit',
  });

export const withdrawFeedback = (reference: string): Promise<void> =>
  request<void>(`${FEEDBACK}/${encodeURIComponent(reference)}`, {
    method: 'DELETE',
    credentials: 'omit',
  });

export const attachFeedbackScreenshot = (
  reference: string,
  file: Blob,
  filename = 'skjermbilde.png',
): Promise<FeedbackItem> => {
  const form = new FormData();
  form.append('file', file, filename);
  return request<FeedbackItem>(`${FEEDBACK}/${encodeURIComponent(reference)}/skjermbilde`, {
    method: 'PUT',
    credentials: 'omit',
    body: form,
  });
};

const ALLOWED_SCREENSHOT_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp']);

async function requestSafeScreenshotBlob(path: string, init: RequestInit): Promise<Blob> {
  const blob = await requestBlob(path, init);
  const mime = blob.type.split(';')[0]?.trim().toLowerCase() ?? '';
  if (!ALLOWED_SCREENSHOT_TYPES.has(mime)) {
    throw new ApiError(
      415,
      t('Ugyldig bildeformat for skjermbilde.', 'Invalid screenshot image format.'),
      'invalid_image_type',
    );
  }
  return new Blob([blob], { type: mime });
}

export const fetchFeedbackScreenshot = (reference: string): Promise<Blob> =>
  requestSafeScreenshotBlob(`${FEEDBACK}/${encodeURIComponent(reference)}/skjermbilde`, {
    credentials: 'omit',
  });

// --- The operator's page (/drift/, docs/operator.md) ---------------------------------
//
// Opened by the deployment's operator key and by nothing else: not a session,
// not a company's key. The key goes as a bearer token and the session cookie
// stays home (`credentials: 'omit'`), because the request is not the person's
// and nothing about it should look like it was.

export type ServerErrorStatus = 'open' | 'resolved';

/** One feedback item as the operator reads it, with the sender's own words. */
export interface OperatorFeedback {
  number: number;
  kind: FeedbackKind;
  source: 'person' | 'agent';
  agent_name: string | null;
  /** Written by a stranger: shown with textContent, never as markup. */
  text: string;
  page: string | null;
  /** Optional e-mail the sender chose to leave for a direct reply, or null. */
  contact_email: string | null;
  status: FeedbackStatus;
  reply: string | null;
  created_at: string;
  changed_at: string | null;
  resolved_at: string | null;
  has_screenshot?: boolean;
}

/**
 * What became of a thank-you mailed from /drift/. A refusal by the mail
 * transport is an answer, not an error: `email_sent` is false, `error` says why
 * in Bokmål, and the item's status is left as it was.
 */
export interface FeedbackMailResult {
  feedback: OperatorFeedback;
  email_sent: boolean;
  /** The address the server sent from, or would have. */
  sender: string;
  error: string | null;
}

export interface ServerErrorFrame {
  file: string;
  line: number;
  function: string;
  code: string | null;
}

/** One kind of failure, kept without anybody's data. */
export type AgentWorkState = 'idle' | 'queued' | 'working' | 'blocked';

export interface AgentWorkStatus {
  state: AgentWorkState;
  updated_at: string | null;
  note: string | null;
}

export interface ServerErrorEntry {
  number: number;
  status: ServerErrorStatus;
  exception: string | null;
  causes: string[];
  logger: string;
  template: string;
  route: string | null;
  count: number;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  /** The latest traceback, innermost last. */
  frames: ServerErrorFrame[];
  agent_status?: AgentWorkStatus;
}

export interface OperatorCompanyStats {
  active: number;
  verified: number;
  with_books: number;
  closed: number;
  users: number;
}

export interface OperatorCompanyHistoryPoint {
  /** Calendar date in Europe/Oslo (`YYYY-MM-DD`). */
  date: string;
  active: number;
  verified: number;
  created: number;
  closed: number;
}

export interface OperatorTierStats {
  code: string;
  name: string;
  companies: number;
  canceling: number;
}

export interface OperatorLoginMethodCount {
  code: string;
  name: string;
  total: number;
  confirmed: number;
  unconfirmed: number;
}

export interface OperatorLoginMethodStats {
  total: number;
  confirmed: number;
  unconfirmed: number;
  multi_method: number;
  methods: OperatorLoginMethodCount[];
}

export interface OperatorInvoiceStats {
  issued: number;
  credit_notes: number;
  drafts: number;
  issued_last_30_days: number;
}

export interface OperatorEhfStats {
  sent: number;
  delivered: number;
  pending: number;
  failed: number;
  sent_last_30_days: number;
  received: number;
  companies_sending: number;
  companies_receiving: number;
}

export interface OperatorActivityStats {
  vouchers: number;
  bilag: number;
  mva_filings: number;
  skattemelding_filings: number;
  aksjonaer_filings: number;
  aarsregnskap_filings: number;
}

export interface OperatorKiAnalysisWindowStats {
  total: number;
  by_kind: Record<string, number>;
  by_status: Record<string, number>;
  tokens_total: number;
  tokens_charged: number;
}

export interface OperatorKiAnalysisStats {
  last_24h: OperatorKiAnalysisWindowStats;
  last_7d: OperatorKiAnalysisWindowStats;
  last_30d: OperatorKiAnalysisWindowStats;
  tokens_total: number;
  tokens_charged: number;
  failures_by_code: Record<string, number>;
  dropped_paragraphs: number;
  dyp_reports: number;
  revisor_reports: number;
}

export interface OperatorResolutionStats {
  bug_reports_resolved: number;
  bug_reports_avg_resolve_seconds: number | null;
  errors_resolved: number;
  errors_avg_resolve_seconds: number | null;
}

export interface OperatorOpenBankingStats {
  environment: 'sandbox' | 'production';
  configured: boolean;
  webhook_configured: boolean;
  onboarded_companies_accepted: number;
  onboardings_in_progress: number;
  active_consents: number;
  expiring_consents: number;
  connected_accounts: number;
  payments_last_30d_total: number;
  payments_last_30d_completed: number;
  payments_last_30d_failed: number;
  payments_pending_now: number;
  inbound_webhooks_last_24h: number;
}

/** Aggregate usage counts across the deployment. Names no company and no person. */
export interface OperatorStats {
  generated_at: string;
  companies: OperatorCompanyStats;
  companies_over_time: OperatorCompanyHistoryPoint[];
  tiers: OperatorTierStats[];
  login_methods: OperatorLoginMethodStats;
  invoices: OperatorInvoiceStats;
  ehf: OperatorEhfStats;
  activity: OperatorActivityStats;
  ki_analyse: OperatorKiAnalysisStats;
  resolution?: OperatorResolutionStats;
  open_banking?: OperatorOpenBankingStats;
}

const DRIFT = '/api/v1/drift';

function asOperator(key: string, init: RequestInit = {}): RequestInit {
  const headers = new Headers(init.headers);
  headers.set('Authorization', `Bearer ${key}`);
  return {
    ...init,
    credentials: 'omit',
    headers,
  };
}

function operatorJson<T>(key: string, path: string, method: string, payload: unknown): Promise<T> {
  return request<T>(
    path,
    asOperator(key, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  );
}

export const getOperatorStats = (key: string): Promise<OperatorStats> =>
  request<OperatorStats>(`${DRIFT}/statistikk`, asOperator(key));

export const listOperatorFeedback = (
  key: string,
  status: FeedbackStatus | 'all' = 'all',
): Promise<OperatorFeedback[]> =>
  request<OperatorFeedback[]>(
    `${DRIFT}/tilbakemeldinger?status=${encodeURIComponent(status)}`,
    asOperator(key),
  );

export const fetchOperatorFeedbackScreenshot = (key: string, number: number): Promise<Blob> =>
  requestSafeScreenshotBlob(`${DRIFT}/tilbakemeldinger/${number}/skjermbilde`, asOperator(key));

export const setOperatorFeedbackStatus = (
  key: string,
  number: number,
  status: FeedbackStatus,
): Promise<OperatorFeedback> =>
  operatorJson<OperatorFeedback>(key, `${DRIFT}/tilbakemeldinger/${number}/status`, 'PUT', { status });

/**
 * Mail the operator's text to the item's own contact address and nowhere else.
 * The text is sent, not stored; `markDone` closes the item only if it went.
 */
export const sendOperatorFeedbackEmail = (
  key: string,
  number: number,
  message: string,
  markDone: boolean,
): Promise<FeedbackMailResult> =>
  operatorJson<FeedbackMailResult>(key, `${DRIFT}/tilbakemeldinger/${number}/epost`, 'POST', {
    message,
    mark_done: markDone,
  });

export const listServerErrors = (
  key: string,
  status: ServerErrorStatus | 'all' = 'open',
): Promise<ServerErrorEntry[]> =>
  request<ServerErrorEntry[]>(`${DRIFT}/feil?status=${encodeURIComponent(status)}`, asOperator(key));

export type KiQuestionSurface =
  | 'frontpage'
  | 'chat'
  | 'help'
  | 'timelister'
  | 'ansatt'
  | 'faktura'
  | 'bilag'
  | 'analyse';

export type KiQuestionTriageStatus =
  | 0
  | 1
  | 2
  | 3
  | 4
  | 5
  | 6
  | 7
  | 8
  | 22
  | 23
  | 24
  | 26
  | 27
  | 28;

export interface OperatorKiQuestionTurn {
  role: 'user' | 'assistant';
  text: string;
}

export type KiQuestionClient = 'web' | 'app';

export interface OperatorKiQuestion {
  number: number;
  surface: KiQuestionSurface;
  client?: KiQuestionClient;
  question: string;
  answer: string | null;
  previous_messages: OperatorKiQuestionTurn[];
  skills_used: string[];
  outcome: string | null;
  route_href: string | null;
  ki_level: string | null;
  ki_used: boolean;
  language: string;
  redacted: boolean;
  triage_status: KiQuestionTriageStatus;
  triage_note: string | null;
  triage_updated_at: string | null;
  created_at: string;
}

export interface OperatorKiQuestionsView {
  total_7d: number;
  total_30d: number;
  total_matching: number;
  limit: number;
  offset: number;
  by_surface: Record<string, number>;
  by_client?: Record<string, number>;
  by_outcome: Record<string, number>;
  by_triage_status: Record<string, number>;
  items: OperatorKiQuestion[];
}

export const listOperatorKiQuestions = (
  key: string,
  options: {
    surface?: KiQuestionSurface | 'all';
    client?: KiQuestionClient | 'all';
    outcome?: string;
    triage_status?: KiQuestionTriageStatus | 'all';
    q?: string;
    limit?: number;
    offset?: number;
    include_items?: boolean;
  } = {},
): Promise<OperatorKiQuestionsView> => {
  const params = new URLSearchParams();
  if (options.surface && options.surface !== 'all') params.set('surface', options.surface);
  if (options.client && options.client !== 'all') params.set('client', options.client);
  if (options.outcome) params.set('outcome', options.outcome);
  if (options.triage_status !== undefined && options.triage_status !== 'all') {
    params.set('triage_status', String(options.triage_status));
  }
  if (options.q && options.q.trim() !== '') params.set('q', options.q.trim());
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  if (options.offset !== undefined && options.offset > 0) {
    params.set('offset', String(options.offset));
  }
  if (options.include_items === false) params.set('include_items', 'false');
  const query = params.toString();
  return request<OperatorKiQuestionsView>(
    `${DRIFT}/ki-sporsmal${query === '' ? '' : `?${query}`}`,
    asOperator(key),
  );
};

export const setOperatorKiQuestionStatus = (
  key: string,
  number: number,
  triageStatus: KiQuestionTriageStatus,
  triageNote?: string | null,
): Promise<OperatorKiQuestion> => {
  const payload: { triage_status: KiQuestionTriageStatus; triage_note?: string | null } = {
    triage_status: triageStatus,
  };
  if (triageNote !== undefined) payload.triage_note = triageNote;
  return operatorJson<OperatorKiQuestion>(
    key,
    `${DRIFT}/ki-sporsmal/${number}/status`,
    'PUT',
    payload,
  );
};

export interface OperatorKiClassifyResult {
  classified: number;
  failed: number;
  remaining_unprocessed: number;
  started: boolean;
  already_running: boolean;
  model: string;
  error: string | null;
}

export const classifyOperatorKiQuestions = (
  key: string,
  options: { limit?: number; background?: boolean } = {},
): Promise<OperatorKiClassifyResult> => {
  const params = new URLSearchParams();
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  if (options.background) params.set('background', 'true');
  const query = params.toString();
  return request<OperatorKiClassifyResult>(
    `${DRIFT}/ki-sporsmal/klassifiser${query === '' ? '' : `?${query}`}`,
    asOperator(key, { method: 'POST' }),
  );
};

/** One background KI run (Analyse, KI-revisor, document reading). Never whose it is. */
export interface OperatorKiRun {
  number: number;
  kind: string;
  status: string;
  error_code: string | null;
  step: string | null;
  done: number;
  total: number;
  level: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  last_sign_at: string;
  waited_seconds: number;
  worked_seconds: number;
  lines: number;
  problem_lines: number;
  /** Active, but nothing heard from for two hours. */
  stuck: boolean;
}

export interface OperatorKiRunLine {
  at: string;
  event: string;
  outcome: string;
  ref: number | null;
  waited_ms: number | null;
  took_ms: number | null;
  /** Numbers and codes, never text from the books. */
  facts: Record<string, unknown>;
}

export interface OperatorKiRunDocument {
  attachment_id: number;
  status: string;
  certainty: string;
  reasons: string[];
  source: string;
  pages: number | null;
  prompt_version: number;
  level: string;
  failures: number;
  read_at: string;
}

export interface OperatorKiRunDetail extends OperatorKiRun {
  period_from: string | null;
  period_to: string | null;
  language: string;
  tokens_total: number;
  trail: OperatorKiRunLine[];
  documents: OperatorKiRunDocument[];
}

export interface OperatorKiRunList {
  total: number;
  limit: number;
  offset: number;
  items: OperatorKiRun[];
}

export const listOperatorKiRunProblems = (
  key: string,
  options: { limit: number; offset: number },
): Promise<OperatorKiRunList> => {
  const { limit, offset } = options;
  return request<OperatorKiRunList>(
    `${DRIFT}/ki-kjoringer?problemer=true&dager=30&limit=${limit}&offset=${offset}`,
    asOperator(key),
  );
};

export const getOperatorKiRun = (key: string, number: number): Promise<OperatorKiRunDetail> =>
  request<OperatorKiRunDetail>(`${DRIFT}/ki-kjoringer/${number}`, asOperator(key));

export const setServerErrorStatus = (
  key: string,
  number: number,
  status: ServerErrorStatus,
): Promise<ServerErrorEntry> =>
  operatorJson<ServerErrorEntry>(key, `${DRIFT}/feil/${number}/status`, 'PUT', { status });

export interface OperatorStatusIncident extends PublicIncidentView {
  created_at: string;
}

export interface OperatorStatusIncidentCreate {
  title: string;
  body: string;
  status: StatusIncidentState;
  impact: StatusIncidentImpact;
  affected_components: string[];
}

export interface OperatorStatusIncidentUpdate {
  title?: string;
  body?: string;
  status?: StatusIncidentState;
  impact?: StatusIncidentImpact;
  affected_components?: string[];
}

export const listOperatorStatusIncidents = (key: string): Promise<OperatorStatusIncident[]> =>
  request<OperatorStatusIncident[]>(`${DRIFT}/status/hendelser`, asOperator(key));

export const createOperatorStatusIncident = (
  key: string,
  payload: OperatorStatusIncidentCreate,
): Promise<OperatorStatusIncident> =>
  operatorJson<OperatorStatusIncident>(key, `${DRIFT}/status/hendelser`, 'POST', payload);

export const updateOperatorStatusIncident = (
  key: string,
  incidentId: number,
  payload: OperatorStatusIncidentUpdate,
): Promise<OperatorStatusIncident> =>
  operatorJson<OperatorStatusIncident>(
    key,
    `${DRIFT}/status/hendelser/${incidentId}`,
    'PATCH',
    payload,
  );

export const deleteOperatorStatusIncident = (key: string, incidentId: number): Promise<void> =>
  request<void>(`${DRIFT}/status/hendelser/${incidentId}`, asOperator(key, { method: 'DELETE' }));

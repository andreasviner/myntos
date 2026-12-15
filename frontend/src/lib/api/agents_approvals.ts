import { activeCompanyId } from '../tenant';
import type { AccountType } from './cashflow';
import type { Company, DataSharingLevel, IdPortenPurpose } from './companies';
import { API_BASE_URL, json, request, VIEWABLE_FILE_TYPES, WrongCompanyError } from './core';

// --- Keys for agents and integrations ------------------------------------------------
//
// A person's end of docs/agents-and-api.md: switch keys on for a company, make
// one, see them, stop one. The agent's end (the token exchange) is never
// called from here; the page only hands the person something to paste.

/** What a key may attempt. `read` is always among them. */
export type AgentScope = 'read' | 'write' | 'post';

export interface AgentKey {
  id: number;
  company_id: number;
  name: string;
  /** What the key may do on its own. */
  scopes: AgentScope[];
  /**
   * What it may only ask to do: each such request waits on /godkjenning/ for
   * the key's person (docs/agents-and-api.md rule 13). Never overlaps `scopes`.
   */
  approval_scopes: AgentScope[];
  /** Whether this key may fetch PSD2 bank details without per-request approval. */
  psd2_read_allowed?: boolean;
  /**
   * `waiting`: made, not yet taken into use. `active`: in use. `stopped`: by a
   * person or by Myntos (`revoked_reason` says which). `expired`: past a
   * deadline nobody had to act on.
   */
  state: 'waiting' | 'active' | 'stopped' | 'expired';
  person_name: string;
  is_own: boolean;
  created_at: string;
  expires_at: string;
  connection_key_expires_at: string;
  exchanged_at: string | null;
  last_used_at: string | null;
  /** The agent's software, coarsely: "python-httpx", never a whole User-Agent. */
  last_used_client: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
}

export interface IssuedAgentKey {
  company_id: number;
  key: AgentKey;
  /** Shown once. Only its hash is stored, so it can never be shown again. */
  connection_key: string;
}

export const listAgentKeys = (companyId: number): Promise<AgentKey[]> =>
  request<AgentKey[]>(`/api/v1/companies/${companyId}/agent-keys`);

export const createAgentKey = (
  companyId: number,
  name: string,
  scopes: AgentScope[],
  approvalScopes: AgentScope[] = [],
): Promise<IssuedAgentKey> =>
  json<IssuedAgentKey>(`/api/v1/companies/${companyId}/agent-keys`, 'POST', {
    name,
    scopes,
    approval_scopes: approvalScopes,
  });

export const stopAgentKey = (companyId: number, keyId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/agent-keys/${keyId}`, { method: 'DELETE' });

/** Enable or disable ongoing direct PSD2 bank access on one agent key. */
export const setAgentKeyPsd2Access = (
  companyId: number,
  keyId: number,
  allowed: boolean,
): Promise<AgentKey> =>
  json<AgentKey>(`/api/v1/companies/${companyId}/agent-keys/${keyId}/psd2`, 'PUT', { allowed });

/** Switch keys on or off for these books. Off stops every key for good. */
export const setAgentAccess = (companyId: number, enabled: boolean): Promise<Company> =>
  json<Company>(`/api/v1/companies/${companyId}/agent-access`, 'PUT', { enabled });

/**
 * A server's own key, made by an owner (docs/agents-and-api.md rule 15): it
 * works only from `allowed_ips`, calls only the invoicing routes, and sends
 * invoices without asking anybody. Not an agent key, and not governed by the
 * Tilgang switch.
 */
export interface IntegrationKey {
  id: number;
  company_id: number;
  name: string;
  /** Make, issue and send invoices. The only purpose there is. */
  purpose: 'faktura';
  /** One address, or a range in CIDR form ("203.0.113.0/24"). */
  allowed_ips: string[];
  /** No expiry: active until somebody or something stops it. */
  state: 'active' | 'stopped';
  /** The owner who made it, whose role it works with. */
  person_name: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
}

export interface IssuedIntegrationKey {
  company_id: number;
  key: IntegrationKey;
  /** Shown once. Only its digest is stored, so it can never be shown again. */
  secret: string;
}

export const listIntegrationKeys = (companyId: number): Promise<IntegrationKey[]> =>
  request<IntegrationKey[]>(`/api/v1/companies/${companyId}/integrasjonsnokler`);

export const createIntegrationKey = (
  companyId: number,
  name: string,
  allowedIps: string[],
): Promise<IssuedIntegrationKey> =>
  json<IssuedIntegrationKey>(`/api/v1/companies/${companyId}/integrasjonsnokler`, 'POST', {
    name,
    allowed_ips: allowedIps,
    purpose: 'faktura',
  });

export const stopIntegrationKey = (companyId: number, keyId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/integrasjonsnokler/${keyId}`, {
    method: 'DELETE',
  });

/** Choose what these books let Myntos use. Owners and admins, never a key. */
export const setDataSharing = (companyId: number, level: DataSharingLevel): Promise<Company> =>
  json<Company>(`/api/v1/companies/${companyId}/datadeling`, 'PUT', { level });

// --- Requests that wait for approval -----------------------------------------------
//
// A key whose person chose «Spør meg først» does not write on its own: each
// such request is stored and waits here until its person approves or declines
// it (docs/agents-and-api.md rule 13). The same for an AI assistant and for a
// program somebody wrote: a key is a key.

/**
 * `pending` waits. `done` ran, `failed` ran and was refused. `declined`,
 * `withdrawn`, `expired` and `key_stopped` never ran. `running` is being run,
 * or stopped mid-run.
 */
export type ApprovalState =
  | 'pending'
  | 'running'
  | 'done'
  | 'failed'
  | 'declined'
  | 'withdrawn'
  | 'expired'
  | 'key_stopped';

export interface ApprovalFile {
  id: number;
  filename: string;
  content_type: string;
  size: number;
  /** A bilag added for the voucher the request makes, rather than part of the request. */
  attach: boolean;
  /** Emptied once the request no longer waits: run, it is in the bilag archive. */
  available: boolean;
}

export interface Approval {
  id: number;
  company_id: number;
  kind: 'request' | 'filing';
  status: ApprovalState;
  scope: string;
  /** The end of «<nøkkel> vil …», in bokmål: «føre en betaling». */
  label: string;
  /**
   * Running it sends something out of Myntos (to Skatteetaten, so far). Such a
   * request waits for its person even from a key that may post on its own.
   */
  sends_out: boolean;
  /**
   * It goes with the person's own ID-porten login, which they must hold when
   * they approve: 409 `id_porten_login_required` until they do.
   */
  needs_id_porten: boolean;
  /**
   * Which purpose-scoped ID-porten token is needed when `needs_id_porten` is true.
   */
  id_porten_purpose?: IdPortenPurpose | null;
  /** Whether this request accesses or syncs PSD2 / Open Banking bank details. */
  is_psd2?: boolean;
  /** Whether the key behind this approval currently has ongoing PSD2 access enabled. */
  key_psd2_read_allowed?: boolean;
  /** The agent's own words about it. The agent's claim, not Myntos's. */
  note: string | null;
  /**
   * What it acts on, one line per record its path names, written by Myntos
   * from the books («Bilag 2026-0014, 14.03.2026: …»). Filled while it waits.
   */
  target: string[];
  method: string;
  path: string;
  query: string;
  body: unknown;
  form: Record<string, string[]> | null;
  files: ApprovalFile[];
  /**
   * `type` is `mva_melding` or `skattemelding`. `termin` is the MVA termin and
   * null for the yearly skattemelding; `naering` names the second melding of a
   * company that files two, and null is the main one.
   */
  filing: { type: string; aar: number; termin: number | null; naering: string | null } | null;
  key_id: number;
  key_name: string;
  person_name: string;
  is_own: boolean;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  decision_note: string | null;
  result_status: number | null;
  result: unknown;
  attachments: { filename: string; status: number; body: unknown }[];
  url: string;
}

export const listApprovals = (
  companyId: number,
  status: 'pending' | 'all' = 'all',
  options?: { limit?: number; offset?: number },
): Promise<Approval[]> => {
  const params = new URLSearchParams({ status });
  if (options?.limit != null) params.set('limit', String(options.limit));
  if (options?.offset != null && options.offset > 0) params.set('offset', String(options.offset));
  return request<Approval[]>(`/api/v1/companies/${companyId}/godkjenninger?${params.toString()}`);
};

/**
 * Approve and run it now, as the key. Only the key's own person may.
 *
 * `files` is every file the card showed. A key can add one while the card is
 * open, and the yes covers what was on the screen: a request that has another
 * set by then is refused with 409 `approval_changed` and still waits.
 */
export const approveRequest = (
  companyId: number,
  approvalId: number,
  files: number[],
  options: { allowPsd2Future?: boolean } = {},
): Promise<Approval> =>
  json<Approval>(`/api/v1/companies/${companyId}/godkjenninger/${approvalId}/godkjenn`, 'POST', {
    files,
    ...(options.allowPsd2Future ? { allow_psd2_future: true } : {}),
  });

/** Decline it, with a reason the agent can read. */
export const declineRequest = (
  companyId: number,
  approvalId: number,
  note: string | null,
): Promise<Approval> =>
  json<Approval>(`/api/v1/companies/${companyId}/godkjenninger/${approvalId}/avvis`, 'POST', {
    note,
  });

/**
 * A file sent with a waiting request, as a blob, or null once it is gone.
 *
 * Fetched rather than linked, for the reason `fetchThumbnail` gives: a link is
 * a request the company wall never sees.
 */
export const fetchApprovalFile = async (
  companyId: number,
  approvalId: number,
  fileId: number,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/godkjenninger/${approvalId}/fil?id=${fileId}`;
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
    // The page opens this blob in a new tab, and a blob URL is our origin: an
    // HTML file opened there runs as myntos.no in the person's session. The
    // file came from a key, so only a type that cannot carry a script is kept;
    // anything else becomes bytes the browser downloads instead of showing.
    const type = (response.headers.get('Content-Type') ?? '').split(';')[0].trim().toLowerCase();
    const shown = VIEWABLE_FILE_TYPES.has(type) ? type : 'application/octet-stream';
    return new Blob([await response.blob()], { type: shown });
  } catch {
    return null;
  }
};

// --- Outbound webhooks -------------------------------------------------------------

export type WebhookEventType =
  | 'faktura.utstedt'
  | 'faktura.betalt'
  | 'faktura.kreditert'
  | 'faktura.sendt'
  | 'bilag.bokfort'
  | 'leverandorfaktura.bokfort'
  | 'leverandorfaktura.betalt'
  | 'innkommende.mottatt'
  | 'periodelas.endret'
  | 'bank.transaksjoner_synkronisert'
  | 'bank.betaling_oppdatert'
  | 'bank.samtykke_utloper';

export type WebhookDeliveryStatus = 'queued' | 'delivered' | 'failed';

export interface WebhookEndpoint {
  id: number;
  company_id: number;
  name: string;
  url: string;
  events: WebhookEventType[];
  secret_prefix: string;
  active: boolean;
  created_at: string;
  rotated_at: string | null;
  last_delivery_status: WebhookDeliveryStatus | null;
  last_delivery_at: string | null;
}

export interface WebhookEndpointWithSecret {
  company_id: number;
  endpoint: WebhookEndpoint;
  /** Shown once on create or secret rotation; never returned again. */
  signing_secret: string;
}

export interface CreateWebhookPayload {
  name: string;
  url: string;
  events: WebhookEventType[];
  active?: boolean;
}

export interface UpdateWebhookPayload {
  name?: string;
  url?: string;
  events?: WebhookEventType[];
  active?: boolean;
}

export interface WebhookDelivery {
  id: number;
  company_id: number;
  endpoint_id: number;
  event_type: string;
  event_id: string;
  payload_json: string;
  status: WebhookDeliveryStatus;
  http_status: number | null;
  attempts: number;
  error_code: string | null;
  created_at: string;
  delivered_at: string | null;
}

export const listWebhooks = (companyId: number): Promise<WebhookEndpoint[]> =>
  request<WebhookEndpoint[]>(`/api/v1/companies/${companyId}/webhooks`);

export const createWebhook = (
  companyId: number,
  payload: CreateWebhookPayload,
): Promise<WebhookEndpointWithSecret> =>
  json<WebhookEndpointWithSecret>(`/api/v1/companies/${companyId}/webhooks`, 'POST', payload);

export const updateWebhook = (
  companyId: number,
  webhookId: number,
  payload: UpdateWebhookPayload,
): Promise<WebhookEndpoint> =>
  json<WebhookEndpoint>(`/api/v1/companies/${companyId}/webhooks/${webhookId}`, 'PATCH', payload);

export const deleteWebhook = (companyId: number, webhookId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/webhooks/${webhookId}`, { method: 'DELETE' });

export const rotateWebhookSecret = (
  companyId: number,
  webhookId: number,
): Promise<WebhookEndpointWithSecret> =>
  request<WebhookEndpointWithSecret>(
    `/api/v1/companies/${companyId}/webhooks/${webhookId}/roter`,
    { method: 'POST' },
  );

export const sendWebhookTest = (
  companyId: number,
  webhookId: number,
): Promise<WebhookDelivery> =>
  request<WebhookDelivery>(`/api/v1/companies/${companyId}/webhooks/${webhookId}/test`, {
    method: 'POST',
  });

export const listWebhookDeliveries = (
  companyId: number,
  webhookId: number,
  limitOrOptions:
    | number
    | {
        limit?: number;
        offset?: number;
        status?: string | null;
        event_type?: string | null;
      } = 50,
): Promise<WebhookDelivery[]> => {
  const opts = typeof limitOrOptions === 'number' ? { limit: limitOrOptions } : limitOrOptions;
  const params = new URLSearchParams({ limit: String(opts.limit ?? 50) });
  if (opts.offset != null && opts.offset > 0) params.set('offset', String(opts.offset));
  if (opts.status) params.set('status', opts.status);
  if (opts.event_type) params.set('event_type', opts.event_type);
  return request<WebhookDelivery[]>(
    `/api/v1/companies/${companyId}/webhooks/${webhookId}/leveringer?${params.toString()}`,
  );
};

export const retryWebhookDelivery = (
  companyId: number,
  webhookId: number,
  deliveryId: number,
): Promise<WebhookDelivery> =>
  request<WebhookDelivery>(
    `/api/v1/companies/${companyId}/webhooks/${webhookId}/leveringer/${deliveryId}/send-pa-nytt`,
    { method: 'POST' },
  );

// --- Purchase and expense approval flow (attestering) ----------------------------

export type AttesteringRuleDocumentKind = 'alle' | 'leverandorfaktura' | 'reise';
export type AttesteringDocumentKind = 'leverandorfaktura' | 'reise';
export type AttesteringRequiredRole = 'owner' | 'admin' | 'accountant' | 'member';
export type AttesteringRequestStatus =
  | 'venter'
  | 'delvis_godkjent'
  | 'godkjent'
  | 'avvist'
  | 'trukket';
export type AttesteringStepAction = 'godkjent' | 'avvist';

export interface AttesteringRule {
  id: number;
  company_id: number;
  name: string;
  priority: number;
  active: boolean;
  document_kind: AttesteringRuleDocumentKind;
  min_amount: string | null;
  max_amount: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_id: number | null;
  dimension_label: string | null;
  required_role: AttesteringRequiredRole;
  approver_user_id: number | null;
  approver_name: string | null;
  require_two_approvers: boolean;
  block_payment_until_approved: boolean;
  created_by_user_id: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface CreateAttesteringRulePayload {
  name: string;
  priority?: number;
  active?: boolean;
  document_kind?: AttesteringRuleDocumentKind;
  min_amount?: string | null;
  max_amount?: string | null;
  party_id?: number | null;
  dimension_value_id?: number | null;
  required_role?: AttesteringRequiredRole;
  approver_user_id?: number | null;
  require_two_approvers?: boolean;
  block_payment_until_approved?: boolean;
}

export interface UpdateAttesteringRulePayload {
  name?: string;
  priority?: number;
  active?: boolean;
  document_kind?: AttesteringRuleDocumentKind;
  min_amount?: string | null;
  max_amount?: string | null;
  party_id?: number | null;
  dimension_value_id?: number | null;
  required_role?: AttesteringRequiredRole;
  approver_user_id?: number | null;
  require_two_approvers?: boolean;
  block_payment_until_approved?: boolean;
}

export interface AttesteringStep {
  id: number;
  step_no: number;
  action: AttesteringStepAction;
  actor_user_id: number | null;
  actor_name: string | null;
  comment: string | null;
  acted_at: string;
}

export interface AttesteringTarget {
  title: string;
  document_number: string | null;
  counterparty_name: string | null;
  due_date: string | null;
  document_date: string | null;
  document_status: string | null;
  claim_type: string | null;
  is_credit_note: boolean;
  exists: boolean;
}

export interface AttesteringRequest {
  id: number;
  company_id: number;
  document_kind: AttesteringDocumentKind;
  document_id: number;
  matched_rule_id: number | null;
  matched_rule_name: string | null;
  required_role: AttesteringRequiredRole;
  approver_user_id: number | null;
  approver_name: string | null;
  block_payment_until_approved: boolean;
  amount: string;
  status: AttesteringRequestStatus;
  required_approvals: number;
  approvals_count: number;
  requested_by_user_id: number | null;
  requested_by_name: string | null;
  requested_at: string;
  decided_at: string | null;
  note: string | null;
  target: AttesteringTarget;
  steps: AttesteringStep[];
  can_approve: boolean;
  can_reject: boolean;
  can_withdraw: boolean;
}

export interface SubmitAttesteringPayload {
  document_kind: AttesteringDocumentKind;
  document_id: number;
  note?: string | null;
}

export const listAttesteringRules = (companyId: number): Promise<AttesteringRule[]> =>
  request<AttesteringRule[]>(`/api/v1/companies/${companyId}/attestering/regler`);

export const createAttesteringRule = (
  companyId: number,
  payload: CreateAttesteringRulePayload,
): Promise<AttesteringRule> =>
  json<AttesteringRule>(`/api/v1/companies/${companyId}/attestering/regler`, 'POST', payload);

export const updateAttesteringRule = (
  companyId: number,
  ruleId: number,
  payload: UpdateAttesteringRulePayload,
): Promise<AttesteringRule> =>
  json<AttesteringRule>(
    `/api/v1/companies/${companyId}/attestering/regler/${ruleId}`,
    'PATCH',
    payload,
  );

export const deleteAttesteringRule = (companyId: number, ruleId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/attestering/regler/${ruleId}`, {
    method: 'DELETE',
  });

export const listAttesteringRequests = (
  companyId: number,
  filters?: {
    status?: AttesteringRequestStatus | null;
    document_kind?: AttesteringDocumentKind | null;
    mine_only?: boolean;
    limit?: number;
    offset?: number;
  },
): Promise<AttesteringRequest[]> => {
  const params = new URLSearchParams();
  if (filters?.status) params.set('status', filters.status);
  if (filters?.document_kind) params.set('document_kind', filters.document_kind);
  if (filters?.mine_only) params.set('mine_only', 'true');
  if (filters?.limit != null) params.set('limit', String(filters.limit));
  if (filters?.offset != null && filters.offset > 0) params.set('offset', String(filters.offset));
  const query = params.toString();
  return request<AttesteringRequest[]>(
    `/api/v1/companies/${companyId}/attestering/foresporsler${query ? `?${query}` : ''}`,
  );
};

export const getAttesteringRequest = (
  companyId: number,
  requestId: number,
): Promise<AttesteringRequest> =>
  request<AttesteringRequest>(
    `/api/v1/companies/${companyId}/attestering/foresporsler/${requestId}`,
  );

export const submitAttesteringRequest = (
  companyId: number,
  payload: SubmitAttesteringPayload,
): Promise<AttesteringRequest> =>
  json<AttesteringRequest>(
    `/api/v1/companies/${companyId}/attestering/foresporsler`,
    'POST',
    payload,
  );

export const approveAttesteringRequest = (
  companyId: number,
  requestId: number,
  comment?: string | null,
): Promise<AttesteringRequest> =>
  json<AttesteringRequest>(
    `/api/v1/companies/${companyId}/attestering/foresporsler/${requestId}/godkjenn`,
    'POST',
    comment ? { comment } : {},
  );

export const rejectAttesteringRequest = (
  companyId: number,
  requestId: number,
  comment: string,
): Promise<AttesteringRequest> =>
  json<AttesteringRequest>(
    `/api/v1/companies/${companyId}/attestering/foresporsler/${requestId}/avvis`,
    'POST',
    { comment },
  );

export const withdrawAttesteringRequest = (
  companyId: number,
  requestId: number,
): Promise<AttesteringRequest> =>
  request<AttesteringRequest>(
    `/api/v1/companies/${companyId}/attestering/foresporsler/${requestId}/trekk`,
    { method: 'POST' },
  );

/* --- Kontohjelp, Regnskapsordbok and route contextual help ----------------- */

export type KontohjelpCategory = 'alle' | 'scenario' | 'konto' | 'ordbok';
export type KontohjelpTaxDeductible = 'ja' | 'delvis' | 'nei';
export type KontohjelpAppliesTo = 'alle' | 'AS' | 'ENK';

export interface KontohjelpAccountOption {
  number: string;
  description: string;
  in_company_chart: boolean | null;
}

export interface KontohjelpScenario {
  id: string;
  title: string;
  keywords: string[];
  summary: string;
  recommended_account: string;
  recommended_account_name: string;
  alternative_accounts: KontohjelpAccountOption[];
  vat_rule: string;
  vat_note_for_company: string | null;
  tax_deductible: KontohjelpTaxDeductible;
  applies_to: KontohjelpAppliesTo;
  applies_to_company: boolean | null;
  in_company_chart: boolean | null;
  legal_ref: string;
  app_path: string;
}

export interface KontohjelpAccount {
  number: string;
  description: string;
  account_type: AccountType;
  account_class: string;
  is_active: boolean;
  is_custom: boolean;
  in_company_chart: boolean;
  is_standard_seed: boolean;
}

export interface KontohjelpGlossaryTerm {
  id: string;
  term: string;
  short_definition: string;
  example: string;
  related_path: string;
}

export interface KontohjelpHelpArticleRef {
  slug: string;
  title: string;
  path: string;
}

export interface KontohjelpRouteContext {
  route: string;
  matched_route: string;
  page_title: string;
  summary: string;
  scenarios: KontohjelpScenario[];
  glossary: KontohjelpGlossaryTerm[];
  help_articles: KontohjelpHelpArticleRef[];
}

export interface KontohjelpCompanyContext {
  company_id: number;
  organisation_form: string | null;
  vat_registered: boolean;
  landbruk: boolean;
  active_account_count: number;
}

export interface KontohjelpResponse {
  company_id: number | null;
  query: string;
  category: KontohjelpCategory;
  scenarios: KontohjelpScenario[];
  accounts: KontohjelpAccount[];
  glossary: KontohjelpGlossaryTerm[];
  route_context: KontohjelpRouteContext | null;
  company_context: KontohjelpCompanyContext | null;
}

export interface KontohjelpQueryParams {
  q?: string;
  kategori?: KontohjelpCategory;
  side?: string;
  selskapsform?: 'AS' | 'ENK';
}

export const MAX_KONTOHJELP_QUERY_LENGTH = 500;
export const MAX_KONTOHJELP_ROUTE_LENGTH = 120;

export function truncateKontohjelpQuery(
  raw: string,
  maxLength = MAX_KONTOHJELP_QUERY_LENGTH,
): string {
  const trimmed = raw.trim();
  if (trimmed.length <= maxLength) return trimmed;
  const sliced = trimmed.slice(0, maxLength);
  const lastSpace = sliced.lastIndexOf(' ');
  const bounded = lastSpace >= Math.floor(maxLength * 0.6) ? sliced.slice(0, lastSpace) : sliced;
  return bounded.trimEnd();
}

function buildKontohjelpQuery(params: KontohjelpQueryParams = {}): string {
  const query = new URLSearchParams();
  if (params.q !== undefined) {
    const q = truncateKontohjelpQuery(params.q);
    if (q !== '') query.set('q', q);
  }
  if (params.kategori !== undefined && params.kategori !== 'alle') {
    query.set('kategori', params.kategori);
  }
  if (params.side !== undefined && params.side.trim() !== '') {
    const side = params.side.trim();
    query.set('side', side.length <= MAX_KONTOHJELP_ROUTE_LENGTH ? side : '/');
  }
  if (params.selskapsform !== undefined) {
    query.set('selskapsform', params.selskapsform);
  }
  const encoded = query.toString();
  return encoded === '' ? '' : `?${encoded}`;
}

export const getPublicKontohjelp = (
  params: KontohjelpQueryParams = {},
): Promise<KontohjelpResponse> =>
  request<KontohjelpResponse>(`/api/v1/kontohjelp${buildKontohjelpQuery(params)}`);

export const getCompanyKontohjelp = (
  companyId: number,
  params: Omit<KontohjelpQueryParams, 'selskapsform'> = {},
): Promise<KontohjelpResponse> =>
  request<KontohjelpResponse>(
    `/api/v1/companies/${companyId}/kontohjelp${buildKontohjelpQuery(params)}`,
  );

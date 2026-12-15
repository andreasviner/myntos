/**
 * Typed API client for Accounting Bureau Workspace (byrå), WebAuthn Passkeys,
 * Mandatory 2FA Policy, OAuth 2.1 + PKCE, Remote MCP, and Developer Sandboxes.
 *
 * Uses `request`, `json`, and `requestBlob` from `./api` so every company-scoped
 * call stays protected by the frontend company-isolation wall without modifying
 * `api.ts`.
 */

import { json, request, requestBlob } from './api';

// --- Byrå: AML / KYC ----------------------------------------------------------

export type AmlRiskLevel = 'lav' | 'middels' | 'hoy';
export type AmlStatusCode = 'mangler' | 'ufullstendig' | 'utlopt' | 'forhoyet' | 'godkjent';

export interface AmlCheck {
  id: number;
  company_id: number;
  risk_level: AmlRiskLevel;
  identity_verified: boolean;
  beneficial_owners_verified: boolean;
  pep_screened: boolean;
  pep_flagged: boolean;
  sanctions_screened: boolean;
  purpose_of_relationship: string;
  beneficial_owners_summary: string;
  assessment_notes: string;
  reviewed_at: string;
  next_review_due: string;
  reviewed_by_user_id: number | null;
}

export interface AmlStatus {
  company_id: number;
  status: AmlStatusCode;
  is_complete: boolean;
  is_overdue: boolean;
  latest: AmlCheck | null;
  checks: AmlCheck[];
}

export interface CreateAmlCheckPayload {
  risk_level: AmlRiskLevel;
  identity_verified: boolean;
  beneficial_owners_verified: boolean;
  pep_screened: boolean;
  pep_flagged: boolean;
  sanctions_screened: boolean;
  purpose_of_relationship: string;
  beneficial_owners_summary: string;
  assessment_notes: string;
  next_review_due?: string | null;
}

export function getAmlStatus(companyId: number): Promise<AmlStatus> {
  return request<AmlStatus>(`/api/v1/companies/${companyId}/byraa/aml`);
}

export function createAmlCheck(
  companyId: number,
  payload: CreateAmlCheckPayload,
): Promise<AmlCheck> {
  return json<AmlCheck>(`/api/v1/companies/${companyId}/byraa/aml`, 'POST', payload);
}

export function updateAmlCheck(
  companyId: number,
  checkId: number,
  payload: Partial<CreateAmlCheckPayload>,
): Promise<AmlCheck> {
  return json<AmlCheck>(`/api/v1/companies/${companyId}/byraa/aml/${checkId}`, 'PATCH', payload);
}

export function deleteAmlCheck(companyId: number, checkId: number): Promise<void> {
  return request<void>(`/api/v1/companies/${companyId}/byraa/aml/${checkId}`, {
    method: 'DELETE',
  });
}

// --- Byrå: Oppdragsavtaler (GRFS) ---------------------------------------------

export type EngagementStatus = 'utkast' | 'sendt' | 'signert' | 'avsluttet';

export interface EngagementLetter {
  id: number;
  company_id: number;
  firm_name: string;
  firm_orgnr: string;
  accountant_name: string;
  client_signer_name: string;
  scope_bookkeeping: boolean;
  scope_vat: boolean;
  scope_payroll: boolean;
  scope_year_end: boolean;
  scope_advisory: boolean;
  monthly_fee_nok: string | null;
  hourly_rate_nok: string | null;
  effective_from: string;
  status: EngagementStatus;
  signed_at: string | null;
  notes: string;
  created_by_user_id: number | null;
  created_at: string;
}

export interface CreateEngagementLetterPayload {
  firm_name: string;
  firm_orgnr: string;
  accountant_name: string;
  client_signer_name: string;
  scope_bookkeeping: boolean;
  scope_vat: boolean;
  scope_payroll: boolean;
  scope_year_end: boolean;
  scope_advisory: boolean;
  monthly_fee_nok: string | null;
  hourly_rate_nok: string | null;
  effective_from: string;
  status: EngagementStatus;
  notes: string;
}

export function listEngagementLetters(companyId: number): Promise<EngagementLetter[]> {
  return request<EngagementLetter[]>(`/api/v1/companies/${companyId}/byraa/oppdragsavtaler`);
}

export function createEngagementLetter(
  companyId: number,
  payload: CreateEngagementLetterPayload,
): Promise<EngagementLetter> {
  return json<EngagementLetter>(
    `/api/v1/companies/${companyId}/byraa/oppdragsavtaler`,
    'POST',
    payload,
  );
}

export function updateEngagementLetter(
  companyId: number,
  letterId: number,
  payload: Partial<CreateEngagementLetterPayload>,
): Promise<EngagementLetter> {
  return json<EngagementLetter>(
    `/api/v1/companies/${companyId}/byraa/oppdragsavtaler/${letterId}`,
    'PATCH',
    payload,
  );
}

export function deleteEngagementLetter(companyId: number, letterId: number): Promise<void> {
  return request<void>(`/api/v1/companies/${companyId}/byraa/oppdragsavtaler/${letterId}`, {
    method: 'DELETE',
  });
}

export function downloadEngagementLetterPdf(companyId: number, letterId: number): Promise<Blob> {
  return requestBlob(`/api/v1/companies/${companyId}/byraa/oppdragsavtaler/${letterId}/pdf`);
}

// --- Byrå: Sjekklister --------------------------------------------------------

export type ChecklistKind = 'mva' | 'lonn' | 'maaned' | 'arsoppgjor' | 'egendefinert';
export type ChecklistStatus = 'apen' | 'ferdig';

export interface ChecklistItem {
  id: number;
  company_id: number;
  checklist_id: number;
  title: string;
  sort_order: number;
  completed: boolean;
  completed_at: string | null;
  completed_by_user_id: number | null;
  note: string;
}

export interface ClientChecklist {
  id: number;
  company_id: number;
  period_label: string;
  checklist_kind: ChecklistKind;
  title: string;
  due_date: string | null;
  status: ChecklistStatus;
  completed_count: number;
  total_count: number;
  created_by_user_id: number | null;
  created_at: string;
  items: ChecklistItem[];
}

export interface ChecklistTemplateInfo {
  kind: ChecklistKind;
  default_title: string;
  description: string;
  item_count: number;
}

export interface ChecklistListResponse {
  company_id: number;
  checklists: ClientChecklist[];
  templates: ChecklistTemplateInfo[];
}

export interface CreateChecklistPayload {
  period_label: string;
  checklist_kind: ChecklistKind;
  title?: string | null;
  due_date?: string | null;
  use_template?: boolean;
  items?: string[];
}

export function listChecklists(companyId: number): Promise<ChecklistListResponse> {
  return request<ChecklistListResponse>(`/api/v1/companies/${companyId}/byraa/sjekklister`);
}

export function createChecklist(
  companyId: number,
  payload: CreateChecklistPayload,
): Promise<ClientChecklist> {
  return json<ClientChecklist>(`/api/v1/companies/${companyId}/byraa/sjekklister`, 'POST', payload);
}

export function deleteChecklist(companyId: number, checklistId: number): Promise<void> {
  return request<void>(`/api/v1/companies/${companyId}/byraa/sjekklister/${checklistId}`, {
    method: 'DELETE',
  });
}

export function addChecklistItem(
  companyId: number,
  checklistId: number,
  payload: { title: string; note?: string },
): Promise<ClientChecklist> {
  return json<ClientChecklist>(
    `/api/v1/companies/${companyId}/byraa/sjekklister/${checklistId}/punkter`,
    'POST',
    payload,
  );
}

export function updateChecklistItem(
  companyId: number,
  checklistId: number,
  itemId: number,
  payload: { title?: string; completed?: boolean; note?: string },
): Promise<ClientChecklist> {
  return json<ClientChecklist>(
    `/api/v1/companies/${companyId}/byraa/sjekklister/${checklistId}/punkter/${itemId}`,
    'PATCH',
    payload,
  );
}

export function deleteChecklistItem(
  companyId: number,
  checklistId: number,
  itemId: number,
): Promise<ClientChecklist> {
  return request<ClientChecklist>(
    `/api/v1/companies/${companyId}/byraa/sjekklister/${checklistId}/punkter/${itemId}`,
    { method: 'DELETE' },
  );
}

// --- Byrå: Bilagskommentarer --------------------------------------------------

export interface VoucherComment {
  id: number;
  company_id: number;
  transaction_pk: number;
  voucher_no: string;
  voucher_date: string;
  voucher_description: string;
  author_user_id: number | null;
  author_name: string | null;
  body: string;
  resolved: boolean;
  resolved_by_user_id: number | null;
  resolved_by_name: string | null;
  resolved_at: string | null;
  created_at: string;
}

export function listVoucherComments(
  companyId: number,
  opts: { transaction_pk?: number; unresolved_only?: boolean } = {},
): Promise<VoucherComment[]> {
  const qs = new URLSearchParams();
  if (opts.transaction_pk !== undefined) qs.set('transaction_pk', String(opts.transaction_pk));
  if (opts.unresolved_only) qs.set('unresolved_only', 'true');
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<VoucherComment[]>(
    `/api/v1/companies/${companyId}/byraa/bilagskommentarer${suffix}`,
  );
}

export function createVoucherComment(
  companyId: number,
  payload: { transaction_pk: number; body: string },
): Promise<VoucherComment> {
  return json<VoucherComment>(
    `/api/v1/companies/${companyId}/byraa/bilagskommentarer`,
    'POST',
    payload,
  );
}

export function updateVoucherComment(
  companyId: number,
  commentId: number,
  payload: { body?: string; resolved?: boolean },
): Promise<VoucherComment> {
  return json<VoucherComment>(
    `/api/v1/companies/${companyId}/byraa/bilagskommentarer/${commentId}`,
    'PATCH',
    payload,
  );
}

export function deleteVoucherComment(companyId: number, commentId: number): Promise<void> {
  return request<void>(`/api/v1/companies/${companyId}/byraa/bilagskommentarer/${commentId}`, {
    method: 'DELETE',
  });
}

// --- Sikkerhet: 2FA-policy og passnøkler (WebAuthn) ---------------------------

export interface CompanyTwoFactorPolicy {
  company_id: number;
  require_2fa_all: boolean;
  require_2fa_accountants: boolean;
  updated_at: string | null;
  caller_compliance: {
    role: string | null;
    required: boolean;
    compliant: boolean;
    has_totp: boolean;
    has_passkey: boolean;
    is_bankid: boolean;
  };
  members_summary: {
    total_members: number;
    required_members: number;
    compliant_required_members: number;
    non_compliant_required_members: number;
  };
}

export function getCompany2faPolicy(companyId: number): Promise<CompanyTwoFactorPolicy> {
  return request<CompanyTwoFactorPolicy>(`/api/v1/companies/${companyId}/sikkerhet/2fa-policy`);
}

export function updateCompany2faPolicy(
  companyId: number,
  payload: { require_2fa_all: boolean; require_2fa_accountants: boolean },
): Promise<CompanyTwoFactorPolicy> {
  return json<CompanyTwoFactorPolicy>(
    `/api/v1/companies/${companyId}/sikkerhet/2fa-policy`,
    'PUT',
    payload,
  );
}

export interface PasskeyInfo {
  id: number;
  device_name: string;
  algorithm: number;
  transports: string[];
  sign_count: number;
  created_at: string;
  last_used_at: string | null;
}

export interface PasskeyRegisterBeginOptions {
  challenge: string;
  rp: { id: string; name: string };
  user: { id: string; name: string; displayName: string };
  pubKeyCredParams: Array<{ type: 'public-key'; alg: number }>;
  timeout: number;
  attestation: AttestationConveyancePreference;
  excludeCredentials: Array<{ type: 'public-key'; id: string }>;
  authenticatorSelection: AuthenticatorSelectionCriteria;
}

export function listPasskeys(): Promise<PasskeyInfo[]> {
  return request<PasskeyInfo[]>('/api/v1/account/passkeys');
}

export function beginPasskeyRegistration(payload?: {
  password?: string | null;
  totp_code?: string | null;
}): Promise<PasskeyRegisterBeginOptions> {
  return json<PasskeyRegisterBeginOptions>('/api/v1/account/passkeys/register/begin', 'POST', {
    password: payload?.password ?? null,
    totp_code: payload?.totp_code ?? null,
  });
}

export function finishPasskeyRegistration(payload: {
  credential_id: string;
  client_data_json: string;
  attestation_object: string;
  device_name: string;
  transports: string[];
}): Promise<PasskeyInfo> {
  return json<PasskeyInfo>('/api/v1/account/passkeys/register/finish', 'POST', payload);
}

export function revokePasskey(passkeyId: number): Promise<void> {
  return request<void>(`/api/v1/account/passkeys/${passkeyId}`, { method: 'DELETE' });
}

// --- OAuth 2.1 + PKCE, Ekstern MCP og Sandkasseselskaper ----------------------

export interface OAuthMetadata {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  registration_endpoint: string;
  revocation_endpoint: string;
  mcp_endpoint: string;
  response_types_supported: string[];
  response_modes_supported?: string[];
  grant_types_supported: string[];
  code_challenge_methods_supported: string[];
  token_endpoint_auth_methods_supported: string[];
  scopes_supported: string[];
}

export interface OAuthClient {
  client_id: string;
  name: string;
  redirect_uris: string[];
  created_at: string;
}

export interface OAuthAuthorizePayload {
  client_id: string;
  company_id: number;
  redirect_uri: string;
  scopes: string[];
  approval_scopes: string[];
  code_challenge: string;
  code_challenge_method: 'S256';
  state: string | null;
}

export interface OAuthAuthorizeClientInfo {
  client_id: string;
  client_name: string;
  redirect_uri: string;
}

export interface OAuthAuthorizeResponse {
  code: string;
  redirect_uri: string;
  state: string | null;
  company_id: number;
  scopes: string[];
  approval_scopes: string[];
  expires_at: string;
}

export interface SandboxCompany {
  company_id: number;
  name: string;
  orgnr: string | null;
  template: string;
  agent_access_enabled: boolean;
  created_at: string;
  last_reset_at: string | null;
}

export function getOAuthMetadata(): Promise<OAuthMetadata> {
  return request<OAuthMetadata>('/api/v1/oauth/metadata');
}

export function listOAuthClients(): Promise<OAuthClient[]> {
  return request<OAuthClient[]>('/api/v1/oauth/clients');
}

export function createOAuthClient(payload: {
  name: string;
  redirect_uris: string[];
}): Promise<OAuthClient> {
  return json<OAuthClient>('/api/v1/oauth/clients', 'POST', payload);
}

export function deleteOAuthClient(clientId: string): Promise<void> {
  return request<void>(`/api/v1/oauth/clients/${encodeURIComponent(clientId)}`, {
    method: 'DELETE',
  });
}

export function getOAuthAuthorizeInfo(
  clientId: string,
  redirectUri: string,
): Promise<OAuthAuthorizeClientInfo> {
  const qs = new URLSearchParams({ client_id: clientId, redirect_uri: redirectUri });
  return request<OAuthAuthorizeClientInfo>(`/api/v1/oauth/authorize/info?${qs.toString()}`);
}

export function authorizeOAuth(payload: OAuthAuthorizePayload): Promise<OAuthAuthorizeResponse> {
  return json<OAuthAuthorizeResponse>('/api/v1/oauth/authorize', 'POST', payload);
}

export function listSandboxes(): Promise<SandboxCompany[]> {
  return request<SandboxCompany[]>('/api/v1/sandbox');
}

export function createSandbox(payload: {
  name?: string | null;
  template?: 'as_demo';
}): Promise<SandboxCompany> {
  return json<SandboxCompany>('/api/v1/sandbox', 'POST', payload);
}

export function resetSandbox(companyId: number): Promise<SandboxCompany> {
  return request<SandboxCompany>(`/api/v1/sandbox/${companyId}/nullstill`, {
    method: 'POST',
  });
}

export function deleteSandbox(companyId: number): Promise<void> {
  return request<void>(`/api/v1/sandbox/${companyId}`, { method: 'DELETE' });
}

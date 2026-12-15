/**
 * Typed API client for ansatt.myntos.no.
 *
 * Calls strictly self-scoped `/min-lonn/*`, `/ansatt/*`, and `/ansatt/ki/*`
 * routes: zero accounting endpoints anywhere in this portal. Enforces the
 * outward and inward `WrongCompanyError` tenant wall on every request.
 */

import { reportClientError } from './clienterrors';
import {
  applyLanguageHeader,
  currentLanguage,
  isEnglish,
  registerAccountLanguageSync,
  t,
  type AppLanguage,
} from './i18n';
import { activeCompanyId } from './tenant';

export const API_BASE_URL = (
  import.meta.env.PUBLIC_API_BASE_URL ?? 'http://localhost:8000'
).replace(/\/+$/, '');

export const TIMELISTER_BASE_URL = (
  import.meta.env.PUBLIC_TIMELISTER_BASE_URL ?? 'https://timelister.myntos.no'
).replace(/\/+$/, '');

export const MYNTOS_BASE_URL = (
  import.meta.env.PUBLIC_MYNTOS_BASE_URL ?? 'https://myntos.no'
).replace(/\/+$/, '');

export class ApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, message: string, code: string | null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }

  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  /** True for network failures, 5xx errors, or proxy HTML pages (not 401). */
  get isTransient(): boolean {
    return (
      (this.status === 0 && this.code === 'network') ||
      this.status >= 500 ||
      this.code === 'invalid_json'
    );
  }
}

export class WrongCompanyError extends ApiError {
  readonly expected: number | null;
  readonly actual: number;

  constructor(message: string, expected: number | null, actual: number) {
    super(0, message, 'wrong-company');
    this.name = 'WrongCompanyError';
    this.expected = expected;
    this.actual = actual;
  }
}

interface ValidationIssue {
  msg?: string;
}

function messageFrom(status: number, body: unknown): string {
  if (typeof body === 'object' && body !== null && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      const msgs = (detail as ValidationIssue[])
        .map((item) => item.msg)
        .filter((msg): msg is string => typeof msg === 'string');
      if (msgs.length > 0) return msgs.join('. ');
    }
  }
  if (status >= 500) {
    return t(
      'Noe gikk galt hos oss. Prøv igjen om litt.',
      'Something went wrong on our end. Please try again shortly.',
    );
  }
  return t(`Forespørselen feilet (${status}).`, `Request failed (${status}).`);
}

const COMPANY_SCOPED = /^\/api\/v1\/companies\/(\d+)(?:[/?]|$)/;

function companyInPath(path: string): number | null {
  const match = COMPANY_SCOPED.exec(path);
  return match === null ? null : Number(match[1]);
}

function assertCompanyScope(companyId: number, body: unknown): void {
  const rows = Array.isArray(body) ? body : [body];
  for (const row of rows) {
    if (typeof row !== 'object' || row === null) continue;
    const owner = (row as { company_id?: unknown }).company_id;
    if (typeof owner !== 'number' || owner === companyId) continue;
    const err = new WrongCompanyError(
      t(
        'Vi stoppet visningen: svaret fra serveren gjaldt et annet selskap.',
        'We stopped displaying this data: the server response belonged to a different company.',
      ),
      companyId,
      owner,
    );
    reportClientError('wrong_company', err);
    throw err;
  }
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const scope = companyInPath(path);
  const active = activeCompanyId();
  if (scope !== null && active !== null && scope !== active) {
    const err = new WrongCompanyError(
      t(
        'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
        'We blocked a request for a different company than the one you are viewing. Please reload the page.',
      ),
      active,
      scope,
    );
    reportClientError('wrong_company', err);
    throw err;
  }
  const headers = applyLanguageHeader(init.headers);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...init,
      ...(headers !== undefined ? { headers } : {}),
    });
  } catch {
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  let body: unknown = null;
  let invalidJson = false;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
      invalidJson = true;
    }
  }
  if (!response.ok) {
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
  if (text && invalidJson) {
    const err = new ApiError(
      response.status,
      t('Uventet svar fra serveren. Prøv igjen om litt.', 'Unexpected server response. Please try again.'),
      'invalid_json',
    );
    reportClientError('api_invalid_json', err);
    throw err;
  }
  if (scope !== null) assertCompanyScope(scope, body);
  return body as T;
}

export function json<T>(path: string, method: string, payload: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function requestBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  const scope = companyInPath(path);
  const active = activeCompanyId();
  if (scope !== null && active !== null && scope !== active) {
    const err = new WrongCompanyError(
      t(
        'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
        'We blocked a request for a different company than the one you are viewing. Please reload the page.',
      ),
      active,
      scope,
    );
    reportClientError('wrong_company', err);
    throw err;
  }
  const headers = applyLanguageHeader(init.headers);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...init,
      ...(headers !== undefined ? { headers } : {}),
    });
  } catch {
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  if (!response.ok) {
    let body: unknown = null;
    try {
      body = await response.json();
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
  return response.blob();
}

// --- Shared types --------------------------------------------------------------------

export interface User {
  id: number;
  email: string;
  full_name: string;
  email_verified: boolean;
  preferred_language?: AppLanguage;
  hide_agent_invite_warning?: boolean;
}

export interface Session {
  user: User;
  memberships: { organization_id: number; organization_name: string; role: string }[];
  features?: Record<string, boolean>;
}

export interface LoginTotpChallenge {
  totp_required: true;
  challenge_token: string;
  expires_at: string;
}

export interface Company {
  id: number;
  organization_id: number;
  orgnr: string;
  name: string;
  verified: boolean;
  ki_enabled: boolean;
  agent_access_enabled: boolean;
  data_sharing?: string;
  has_logo?: boolean;
  logo_version?: string | null;
  role: string;
  permissions: string[];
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

export interface AuthProviderInfo {
  code: string;
  label: string;
}

export interface InvitationLookup {
  company_name: string;
  email: string;
  role: string;
  expires_at: string;
  inviter_name: string | null;
  full_name: string | null;
}

export type KiLevel = 'free' | 'medium' | 'thinking' | 'ultra';

export interface PortalPayslipSummary {
  run_id: number;
  line_id: number;
  year: number;
  month: number;
  period: string;
  payday: string;
  is_june_settlement: boolean;
  halv_skatt: boolean;
  gross_salary: string;
  taxable_benefits: string;
  holiday_pay_payout: string;
  forskuddstrekk: string;
  extra_forskuddstrekk?: string;
  garnishment_deduction: string;
  net_deduction: string;
  net_pay: string;
  feriepenger_basis: string;
  feriepenger_accrued: string;
  has_payslip_pdf: boolean;
}

export interface PortalProfile {
  company_id: number;
  company_name: string;
  employee_id: number;
  employee_number: string | null;
  full_name: string;
  email: string | null;
  fnr_masked: string;
  bank_account: string | null;
  skattekort_type: string;
  skattekort_year: number | null;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  skattekort_frikort_belop: string | null;
  skattekort_frikort_brukt: string;
  skattekort_source: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
  employments: {
    id: number;
    arbeidsforhold_id: string;
    employment_type: string;
    start_date: string;
    end_date: string | null;
    occupation_code: string;
    fte_percent: string;
    hours_per_week: string;
    salary_type: string;
    monthly_salary: string;
    is_primary: boolean;
  }[];
  benefits: {
    id: number;
    benefit_kind: string;
    description: string;
    monthly_taxable_value: string;
  }[];
  deductions: {
    id: number;
    deduction_kind: string;
    creditor_name: string;
    monthly_amount: string | null;
    remaining_debt: string | null;
  }[];
}

export interface PortalPayslipList {
  company_id: number;
  employee_id: number;
  employee_name: string;
  available_years: number[];
  payslips: PortalPayslipSummary[];
}

export interface PortalShift {
  id: number;
  company_id: number;
  shift_date: string;
  start_time: string;
  end_time: string;
  break_minutes: number;
  planned_hours: string;
  role_label: string;
  department_label: string | null;
  status: string;
  is_open: boolean;
  is_mine: boolean;
  notes: string | null;
}

export interface PortalShiftList {
  company_id: number;
  date_from: string;
  date_to: string;
  has_employee_profile: boolean;
  my_shifts: PortalShift[];
  open_shifts: PortalShift[];
}

export interface PortalShiftSwap {
  id: number;
  company_id: number;
  shift_id: number;
  shift_date: string;
  start_time: string;
  end_time: string;
  role_label: string;
  status: string;
  reason: string | null;
  created_at: string;
}

export interface PortalVacationBalance {
  year: number;
  statutory_days: number;
  extra_days: number;
  entitled_days: number;
  transferred_days: number;
  total_available_days: string;
  used_days: string;
  planned_days: string;
  remaining_days: string;
}

export interface PortalAbsence {
  id: number;
  company_id: number;
  kind: string;
  status: string;
  start_date: string;
  end_date: string;
  workdays: string;
  degree_percent: string;
  notes: string | null;
  rejection_reason: string | null;
  created_at: string;
}

export interface PortalFerieOverview {
  company_id: number;
  year: number;
  has_employee_profile: boolean;
  balance: PortalVacationBalance | null;
  absences: PortalAbsence[];
}

export interface PortalTravelRates {
  company_id: number;
  year: number;
  provisional: boolean;
  km_tax_free: string;
  km_statens: string;
  km_passenger_supplement: string;
  km_trailer_supplement: string;
  km_off_road_supplement: string;
  nattillegg_ulegitimert: string;
  diett: { code: string; label: string; tax_free: string; statens: string }[];
}

export interface PortalClaim {
  id: number;
  company_id: number;
  claim_number: number;
  claim_type: string;
  status: string;
  title: string;
  purpose: string | null;
  destination: string | null;
  total_amount: string;
  tax_free_amount: string;
  taxable_amount: string;
  can_delete: boolean;
  can_attach_receipt: boolean;
  created_at: string;
  items: {
    id: number;
    item_kind: string;
    occurred_on: string;
    description: string;
    gross_amount: string;
    tax_free_amount: string;
    taxable_amount: string;
  }[];
  attachments: { id: number; filename: string; content_type: string; byte_size: number }[];
}

export interface PortalDashboard {
  company_id: number;
  company_name: string;
  user_name: string;
  has_employee_profile: boolean;
  current_week_hours: string;
  flexitime_balance_hours: string;
  upcoming_shifts: PortalShift[];
  open_shifts_count: number;
  vacation_remaining_days: string | null;
  latest_payslip: PortalPayslipSummary | null;
  open_claims_count: number;
  ki_enabled: boolean;
}

export interface EmployeeKiStatus {
  ki_enabled: boolean;
  model_available: boolean;
  levels: { level: KiLevel; name: string; available: boolean }[];
  weekly: {
    week_start: string;
    resets_at: string;
    remaining_percent: number;
    used_percent: number;
  } | null;
}

export interface ProposedTimerAction {
  action_id: number | null;
  action_type: 'registrer_timer';
  title: string;
  summary: string;
  requires_confirmation: boolean;
  preview_total: string | null;
  warnings: string[];
  payload: Record<string, unknown>;
  executed: boolean;
  result_kind: string | null;
  result_id: number | null;
  result_label: string | null;
  result_url: string | null;
}

export interface EmployeeChatThreadSummary {
  id: number;
  title: string;
  message_count: number;
  preview: string | null;
  created_at: string;
  updated_at: string;
}

export interface EmployeeChatMessage {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  level: KiLevel | null;
  requested_level: KiLevel | null;
  notices: string[];
  proposed_actions: ProposedTimerAction[];
  created_at: string;
}

export interface EmployeeChatThreadDetail {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
  messages: EmployeeChatMessage[];
}

export interface EmployeeChatTurnResponse {
  thread: EmployeeChatThreadSummary;
  user_message: EmployeeChatMessage;
  assistant_message: EmployeeChatMessage;
  ki_level: KiLevel;
  notices: string[];
}

export interface AgentKeySummary {
  id: number;
  company_id: number;
  name: string;
  scopes: string[];
  state: 'waiting' | 'active' | 'stopped' | 'expired';
  person_name: string;
  is_own: boolean;
  created_at: string;
}

export interface IssuedAgentKey {
  key: AgentKeySummary;
  connection_key: string;
}

export const api = {
  // Auth
  me: () => request<Session>('/api/v1/auth/me'),
  providers: () => request<{ providers: AuthProviderInfo[] }>('/api/v1/auth/providers'),
  login: (email: string, password: string) =>
    json<Session | LoginTotpChallenge>('/api/v1/auth/login', 'POST', { email, password }),
  loginTotp: (challenge_token: string, code: string) =>
    json<Session>('/api/v1/auth/login/totp', 'POST', { challenge_token, code }),
  register: (payload: {
    email: string;
    full_name: string;
    password: string;
    organization_name: string;
    invitation_token?: string;
    preferred_language?: AppLanguage;
  }) =>
    json<Session>(
      '/api/v1/auth/register',
      'POST',
      payload.preferred_language === undefined && isEnglish()
        ? { ...payload, preferred_language: currentLanguage() }
        : payload,
    ),
  logout: () => request<void>('/api/v1/auth/logout', { method: 'POST' }),
  lookupInvitation: (token: string) =>
    json<InvitationLookup>('/api/v1/auth/invitations/lookup', 'POST', { token }),
  acceptInvitation: (token: string) =>
    json<Session>('/api/v1/auth/invitations/accept', 'POST', { token }),
  providerStartUrl: (provider: string, redirectTo: string, intent: 'login' | 'signup' = 'login') => {
    const qs = new URLSearchParams({ redirect_to: redirectTo });
    if (intent !== 'login') qs.set('intent', intent);
    qs.set('lang', currentLanguage());
    return `${API_BASE_URL}/api/v1/auth/${encodeURIComponent(provider)}/start?${qs.toString()}`;
  },
  updateAccountPreferences: (
    payload: AppLanguage | { preferred_language?: AppLanguage; hide_agent_invite_warning?: boolean },
  ) =>
    json<{ preferred_language: AppLanguage; hide_agent_invite_warning: boolean }>(
      '/api/v1/account/preferences',
      'PATCH',
      typeof payload === 'string' ? { preferred_language: payload } : payload,
    ),

  listCompanies: () => request<Company[]>('/api/v1/companies'),
  getCompanyLogos: (companyIds: readonly number[]) =>
    request<CompanyLogosResponse>(
      `/api/v1/companies/logos?company_ids=${encodeURIComponent(companyIds.join(','))}`,
    ),

  // Dashboard
  getOversikt: (companyId: number) =>
    request<PortalDashboard>(`/api/v1/companies/${companyId}/ansatt/oversikt`),

  // Min lønn
  getOwnProfile: (companyId: number) =>
    request<PortalProfile>(`/api/v1/companies/${companyId}/min-lonn/profil`),
  listOwnPayslips: (companyId: number) =>
    request<PortalPayslipList>(`/api/v1/companies/${companyId}/min-lonn/lonnsslipper`),
  downloadPayslipPdf: (companyId: number, runId: number) =>
    requestBlob(`/api/v1/companies/${companyId}/min-lonn/lonnsslipper/${runId}/pdf`),
  downloadSammenstillingPdf: (companyId: number, year: number) =>
    requestBlob(`/api/v1/companies/${companyId}/min-lonn/sammenstilling/${year}/pdf`),

  // Vaktplan
  listShifts: (companyId: number, fra?: string, til?: string) => {
    const qs = new URLSearchParams();
    if (fra) qs.set('fra', fra);
    if (til) qs.set('til', til);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request<PortalShiftList>(`/api/v1/companies/${companyId}/ansatt/vakter${suffix}`);
  },
  claimShift: (companyId: number, shiftId: number) =>
    request<PortalShift>(`/api/v1/companies/${companyId}/ansatt/vakter/${shiftId}/ta`, {
      method: 'POST',
    }),
  listShiftSwaps: (companyId: number) =>
    request<PortalShiftSwap[]>(`/api/v1/companies/${companyId}/ansatt/vakter/bytter`),
  requestShiftSwap: (companyId: number, shiftId: number, reason: string | null) =>
    json<PortalShiftSwap>(`/api/v1/companies/${companyId}/ansatt/vakter/${shiftId}/bytte`, 'POST', {
      reason,
    }),

  // Ferie & fravær
  getFerie: (companyId: number, aar?: number) =>
    request<PortalFerieOverview>(
      `/api/v1/companies/${companyId}/ansatt/ferie${aar ? `?aar=${aar}` : ''}`,
    ),
  createAbsence: (
    companyId: number,
    payload: {
      kind: 'ferie' | 'egenmelding' | 'avspasering' | 'omsorgsdager' | 'ulonnet_permisjon';
      start_date: string;
      end_date: string;
      degree_percent?: string;
      notes?: string | null;
    },
  ) => json<PortalAbsence>(`/api/v1/companies/${companyId}/ansatt/fravaer`, 'POST', payload),
  cancelAbsence: (companyId: number, absenceId: number) =>
    request<void>(`/api/v1/companies/${companyId}/ansatt/fravaer/${absenceId}`, {
      method: 'DELETE',
    }),

  // Utlegg & reise
  getTravelRates: (companyId: number, aar?: number) =>
    request<PortalTravelRates>(
      `/api/v1/companies/${companyId}/ansatt/utlegg/satser${aar ? `?aar=${aar}` : ''}`,
    ),
  listClaims: (companyId: number) =>
    request<PortalClaim[]>(`/api/v1/companies/${companyId}/ansatt/utlegg`),
  createClaim: (companyId: number, payload: Record<string, unknown>) =>
    json<PortalClaim>(`/api/v1/companies/${companyId}/ansatt/utlegg`, 'POST', payload),
  deleteClaim: (companyId: number, claimId: number) =>
    request<void>(`/api/v1/companies/${companyId}/ansatt/utlegg/${claimId}`, {
      method: 'DELETE',
    }),
  attachReceipt: (companyId: number, claimId: number, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return request<{ id: number; filename: string }>(
      `/api/v1/companies/${companyId}/ansatt/utlegg/${claimId}/vedlegg`,
      { method: 'POST', body: fd },
    );
  },
  readReceiptOcr: (companyId: number, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return request<{ text: string; empty: boolean }>(
      `/api/v1/companies/${companyId}/ansatt/utlegg/les-kvittering`,
      { method: 'POST', body: fd },
    );
  },

  // Employee KI
  getEmployeeKiStatus: (companyId: number) =>
    request<EmployeeKiStatus>(`/api/v1/companies/${companyId}/ansatt/ki/status`),
  listEmployeeThreads: (companyId: number) =>
    request<EmployeeChatThreadSummary[]>(`/api/v1/companies/${companyId}/ansatt/ki/samtaler`),
  createEmployeeThread: (companyId: number, title?: string) =>
    json<EmployeeChatThreadDetail>(
      `/api/v1/companies/${companyId}/ansatt/ki/samtaler`,
      'POST',
      title ? { title } : {},
    ),
  getEmployeeThread: (companyId: number, threadId: number) =>
    request<EmployeeChatThreadDetail>(
      `/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}`,
    ),
  deleteEmployeeThread: (companyId: number, threadId: number) =>
    request<void>(`/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}`, {
      method: 'DELETE',
    }),
  executeEmployeeProposal: (companyId: number, threadId: number, actionId: number) =>
    json<{ result_label: string; result_url: string }>(
      `/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}/utfor-forslag`,
      'POST',
      { action_id: actionId },
    ),

  // Own AI agent keys
  listAgentKeys: (companyId: number) =>
    request<AgentKeySummary[]>(`/api/v1/companies/${companyId}/agent-keys`),
  createAgentKey: (companyId: number, name: string, scopes: string[]) =>
    json<IssuedAgentKey>(`/api/v1/companies/${companyId}/agent-keys`, 'POST', {
      name,
      scopes,
      approval_scopes: [],
    }),
  revokeAgentKey: (companyId: number, keyId: number) =>
    request<void>(`/api/v1/companies/${companyId}/agent-keys/${keyId}`, { method: 'DELETE' }),
};

export interface EmployeeStreamCallbacks {
  onStart?: () => void;
  onDelta?: (text: string) => void;
  onAction?: (proposal: ProposedTimerAction) => void;
  onDone?: (turn: EmployeeChatTurnResponse) => void;
  onError?: (message: string) => void;
}

export async function streamEmployeeChat(
  companyId: number,
  threadId: number,
  payload: { content: string; level: KiLevel; surface: 'ansatt' | 'timelister' },
  callbacks: EmployeeStreamCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    const err = new WrongCompanyError(
      t(
        'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
        'We blocked a request for a different company than the one you are viewing. Please reload the page.',
      ),
      active,
      companyId,
    );
    reportClientError('wrong_company', err);
    throw err;
  }
  let res: Response;
  try {
    res = await fetch(
      `${API_BASE_URL}/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}/meldinger/strom`,
      {
        method: 'POST',
        credentials: 'include',
        headers: applyLanguageHeader({ 'Content-Type': 'application/json' }),
        body: JSON.stringify(payload),
        signal,
      },
    );
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      body = null;
    }
    const code =
      typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
        ? (body as { code: string }).code
        : null;
    const err = new ApiError(res.status, messageFrom(res.status, body), code);
    if (res.status >= 500 && body === null) {
      reportClientError('api_unexpected_5xx', err);
    }
    throw err;
  }
  if (!res.body) {
    throw new ApiError(
      502,
      t('KI svarte ikke akkurat nå.', 'AI did not respond right now.'),
      'ki_stream_incomplete',
    );
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let sawDone = false;
  let sawError = false;

  const dispatch = (rawEvent: string) => {
    const lines = rawEvent.split('\n');
    let eventName = 'message';
    const dataParts: string[] = [];
    for (const ln of lines) {
      if (ln.startsWith('event:')) eventName = ln.slice(6).trim();
      else if (ln.startsWith('data:')) dataParts.push(ln.slice(5).trim());
    }
    if (dataParts.length === 0) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(dataParts.join('\n'));
    } catch (error) {
      reportClientError('sse_corrupt_frame', error);
      return;
    }
    if (eventName === 'start') {
      callbacks.onStart?.();
    } else if (eventName === 'delta' && typeof (parsed as { tekst?: unknown }).tekst === 'string') {
      callbacks.onDelta?.((parsed as { tekst: string }).tekst);
    } else if (eventName === 'forslag') {
      callbacks.onAction?.(parsed as ProposedTimerAction);
    } else if (eventName === 'ferdig') {
      assertCompanyScope(companyId, parsed);
      if (typeof parsed === 'object' && parsed !== null && 'thread' in parsed) {
        assertCompanyScope(companyId, (parsed as { thread?: unknown }).thread);
      }
      sawDone = true;
      callbacks.onDone?.(parsed as EmployeeChatTurnResponse);
    } else if (eventName === 'feil') {
      sawError = true;
      callbacks.onError?.(
        String(
          (parsed as { melding?: unknown }).melding ??
            t('KI svarte ikke akkurat nå.', 'AI did not respond right now.'),
        ),
      );
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, '\n');
      let idx = buffer.indexOf('\n\n');
      while (idx !== -1) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        if (chunk.trim()) dispatch(chunk);
        idx = buffer.indexOf('\n\n');
      }
      if (done) break;
    }
    if (buffer.trim()) dispatch(buffer);
  } finally {
    reader.releaseLock();
  }

  if (!sawDone && !sawError) {
    throw new ApiError(
      502,
      t(
        'Svaret ble avbrutt før det ble ferdig. Prøv igjen.',
        'The reply was interrupted before it finished. Please try again.',
      ),
      'ki_stream_incomplete',
    );
  }
}

export type FeedbackKind = 'bug' | 'improvement' | 'request';

export interface FeedbackSent {
  reference: string;
  number: number;
  status: string;
  created_at: string;
  url: string;
}

/** Public anonymous feedback submission; optional contact_email only if the sender enters one. */
export const sendFeedback = (fields: {
  kind: FeedbackKind;
  text: string;
  page: string | null;
  contact_email?: string | null;
}): Promise<FeedbackSent> =>
  request<FeedbackSent>('/api/v1/tilbakemeldinger', {
    method: 'POST',
    credentials: 'omit',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(fields),
  });

registerAccountLanguageSync((lang) => api.updateAccountPreferences(lang));

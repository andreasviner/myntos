/**
 * Typed API client for timelister.myntos.no.
 *
 * Calls strictly self-scoped `/timelister/meg/*` and `/ansatt/ki/*` routes for
 * employees, plus manager approval/setup routes only when the signed-in user's
 * company permissions explicitly include them. Enforces the same outward and
 * inward `WrongCompanyError` tenant wall as myntos.no.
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

export const ANSATT_BASE_URL = (
  import.meta.env.PUBLIC_ANSATT_BASE_URL ?? 'https://ansatt.myntos.no'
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
      'Something went wrong on our end. Please try again in a moment.',
    );
  }
  return t(`Forespørselen feilet (${status}).`, `The request failed (${status}).`);
}

function withLanguageInit(init: RequestInit = {}): RequestInit {
  const headers = applyLanguageHeader(init.headers);
  return headers === init.headers ? init : { ...init, headers };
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
        'We stopped rendering: the server response belonged to a different company.',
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
        'We stopped a request for a different company than the one you are viewing. Reload the page.',
      ),
      active,
      scope,
    );
    reportClientError('wrong_company', err);
    throw err;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...withLanguageInit(init),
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
        'We stopped a request for a different company than the one you are viewing. Reload the page.',
      ),
      active,
      scope,
    );
    reportClientError('wrong_company', err);
    throw err;
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...withLanguageInit(init),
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

// --- Shared Types --------------------------------------------------------------------

export interface User {
  id: number;
  email: string;
  full_name: string;
  email_verified: boolean;
  preferred_language?: 'nb' | 'en';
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

export type EntryKind = 'normal' | 'overtid_50' | 'overtid_100' | 'kveld_helg' | 'avspasering';
export type KiLevel = 'free' | 'medium' | 'thinking' | 'ultra';

export interface SelfActivityPreset {
  id: number;
  project_id: number | null;
  name: string;
  default_billable: boolean;
  sort_order: number;
}

export interface SelfProject {
  id: number;
  company_id: number;
  code: string;
  name: string;
  active: boolean;
  activities: SelfActivityPreset[];
}

export interface SelfTimeEntry {
  id: number;
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  worked_on: string;
  started_at: string | null;
  ended_at: string | null;
  break_minutes: number;
  hours: string;
  billable: boolean;
  entry_kind: EntryKind;
  activity: string;
  description: string;
  locked: boolean;
  timesheet_period_id: number | null;
  created_at: string;
}

export interface SelfActiveClock {
  id: number;
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  activity: string;
  description: string;
  billable: boolean;
  entry_kind: EntryKind;
  started_at: string;
  paused_at: string | null;
  paused_seconds: number;
  elapsed_seconds: number;
  is_paused: boolean;
}

export interface SelfHoursBreakdown {
  total_worked_hours: string;
  normal_hours: string;
  overtime_50_hours: string;
  overtime_100_hours: string;
  evening_weekend_hours: string;
  avspasering_hours: string;
  entry_count: number;
}

export interface SelfTimesheetPeriod {
  id: number;
  company_id: number;
  period_start: string;
  period_end: string;
  status: string;
  submitted_at: string | null;
  approved_at: string | null;
  rejection_reason: string | null;
  created_at: string;
  hours: SelfHoursBreakdown;
}

export interface SelfWeeklyDay {
  worked_on: string;
  weekday_index: number;
  is_public_holiday: boolean;
  holiday_name: string | null;
  expected_hours: string;
  normal_hours: string;
  overtime_50_hours: string;
  overtime_100_hours: string;
  evening_weekend_hours: string;
  avspasering_hours: string;
  total_worked_hours: string;
  flex_delta_hours: string;
  entries: SelfTimeEntry[];
}

export interface SelfWeeklyTimesheet {
  company_id: number;
  display_name: string;
  has_employee_profile: boolean;
  iso_year: number;
  iso_week: number;
  week_start: string;
  week_end: string;
  normal_hours_per_week: string;
  total_worked_hours: string;
  normal_hours: string;
  overtime_50_hours: string;
  overtime_100_hours: string;
  evening_weekend_hours: string;
  avspasering_hours: string;
  delta_vs_normal_hours: string;
  week_flex_delta_hours: string;
  flexitime_opening_hours: string;
  flexitime_balance_hours: string;
  warnings: string[];
  period: SelfTimesheetPeriod | null;
  days: SelfWeeklyDay[];
}

export interface SelfSummary {
  company_id: number;
  date_from: string;
  date_to: string;
  total_worked_hours: string;
  normal_hours: string;
  overtime_50_hours: string;
  overtime_100_hours: string;
  evening_weekend_hours: string;
  avspasering_hours: string;
  billable_hours: string;
  entry_count: number;
  by_project: {
    project_id: number;
    project_code: string;
    project_name: string;
    total_hours: string;
    billable_hours: string;
    non_billable_hours: string;
    entry_count: number;
  }[];
}

// --- Employee KI Types ---------------------------------------------------------------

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

export interface ExecuteEmployeeActionResponse {
  company_id: number;
  thread_id: number;
  action_id: number;
  action_type: string;
  result_kind: string;
  result_id: number;
  result_label: string;
  result_url: string;
  summary: string;
}

// --- Manager Types -------------------------------------------------------------------

export interface TeamMemberWeek {
  user_id: number | null;
  employee_id: number | null;
  full_name: string;
  email: string | null;
  role: string | null;
  normal_hours_per_week: string;
  total_worked_hours: string;
  normal_hours: string;
  overtime_hours: string;
  avspasering_hours: string;
  period_id: number | null;
  period_status: string;
}

export interface TeamWeeklyOverview {
  company_id: number;
  iso_year: number;
  iso_week: number;
  week_start: string;
  week_end: string;
  submitted_count: number;
  approved_count: number;
  missing_count: number;
  total_hours: string;
  members: TeamMemberWeek[];
}

export interface ManagerTimesheetPeriod {
  id: number;
  company_id: number;
  employee_id: number | null;
  user_id: number | null;
  employee_name: string;
  period_start: string;
  period_end: string;
  status: string;
  submitted_at: string | null;
  approved_at: string | null;
  approved_by_name: string | null;
  rejection_reason: string | null;
  payroll_run_id: number | null;
  hours: SelfHoursBreakdown;
}

export interface CompanyMember {
  user_id: number;
  email: string;
  full_name: string;
  role: string;
  is_self: boolean;
}

export interface CompanyInvitation {
  id: number;
  email: string;
  role: string;
  expires_at: string;
  full_name: string | null;
  employee_id: number | null;
  portal: string | null;
  created_at: string | null;
  invited_by: string | null;
  invite_url: string | null;
  email_sent: boolean | null;
}

export interface ManagerProject {
  id: number;
  company_id: number;
  code: string;
  name: string;
  active: boolean;
  restrict_members: boolean;
}

export interface ProjectAccess {
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  restrict_members: boolean;
  members: { user_id: number; full_name: string; email: string; role: string }[];
}

export interface ActivityPreset {
  id: number;
  company_id: number;
  project_id: number | null;
  name: string;
  default_billable: boolean;
  sort_order: number;
  active: boolean;
}

export interface PayrollEmployeeSummary {
  id: number;
  full_name: string;
  email: string | null;
  user_id: number | null;
  is_active: boolean;
}

export interface AgentKeySummary {
  id: number;
  company_id: number;
  name: string;
  scopes: string[];
  approval_scopes: string[];
  state: 'waiting' | 'active' | 'stopped' | 'expired';
  person_name: string;
  is_own: boolean;
  last_used_at: string | null;
  created_at: string;
}

export interface IssuedAgentKey {
  key: AgentKeySummary;
  connection_key: string;
}

// --- API calls -----------------------------------------------------------------------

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
  updateAccountPreferences: (
    payload: AppLanguage | { preferred_language?: AppLanguage; hide_agent_invite_warning?: boolean },
  ) =>
    json<{ preferred_language: AppLanguage; hide_agent_invite_warning: boolean }>(
      '/api/v1/account/preferences',
      'PATCH',
      typeof payload === 'string' ? { preferred_language: payload } : payload,
    ),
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

  // Companies
  listCompanies: () => request<Company[]>('/api/v1/companies'),
  getCompanyLogos: (companyIds: readonly number[]) =>
    request<CompanyLogosResponse>(
      `/api/v1/companies/logos?company_ids=${encodeURIComponent(companyIds.join(','))}`,
    ),

  // Self Timelister (strictly non-financial)
  listMyProjects: (companyId: number) =>
    request<SelfProject[]>(`/api/v1/companies/${companyId}/timelister/meg/prosjekter`),
  getMyWeek: (companyId: number, dato?: string) =>
    request<SelfWeeklyTimesheet>(
      `/api/v1/companies/${companyId}/timelister/meg/uke${dato ? `?dato=${encodeURIComponent(dato)}` : ''}`,
    ),
  createMyEntry: (
    companyId: number,
    payload: {
      project_id: number;
      worked_on: string;
      hours?: string | null;
      started_at?: string | null;
      ended_at?: string | null;
      break_minutes?: number;
      activity: string;
      description?: string;
      billable?: boolean;
      entry_kind?: EntryKind;
    },
  ) => json<SelfTimeEntry>(`/api/v1/companies/${companyId}/timelister/meg/registreringer`, 'POST', payload),
  updateMyEntry: (
    companyId: number,
    entryId: number,
    payload: Partial<{
      worked_on: string;
      hours: string;
      activity: string;
      description: string;
      billable: boolean;
      break_minutes: number;
      entry_kind: EntryKind;
    }>,
  ) =>
    json<SelfTimeEntry>(
      `/api/v1/companies/${companyId}/timelister/meg/registreringer/${entryId}`,
      'PATCH',
      payload,
    ),
  deleteMyEntry: (companyId: number, entryId: number) =>
    request<void>(`/api/v1/companies/${companyId}/timelister/meg/registreringer/${entryId}`, {
      method: 'DELETE',
    }),
  copyPreviousWeek: (companyId: number, targetDate: string) =>
    json<{ company_id: number; copied_count: number; entries: SelfTimeEntry[] }>(
      `/api/v1/companies/${companyId}/timelister/meg/kopier-forrige-uke`,
      'POST',
      { target_date: targetDate },
    ),
  getMyClock: (companyId: number) =>
    request<{ company_id: number; clock: SelfActiveClock | null }>(
      `/api/v1/companies/${companyId}/timelister/meg/stempling`,
    ),
  startMyClock: (
    companyId: number,
    payload: {
      project_id: number;
      activity: string;
      description?: string;
      billable?: boolean;
      entry_kind?: EntryKind;
    },
  ) =>
    json<SelfActiveClock>(
      `/api/v1/companies/${companyId}/timelister/meg/stempling/start`,
      'POST',
      payload,
    ),
  pauseMyClock: (companyId: number) =>
    request<SelfActiveClock>(`/api/v1/companies/${companyId}/timelister/meg/stempling/pause`, {
      method: 'POST',
    }),
  resumeMyClock: (companyId: number) =>
    request<SelfActiveClock>(
      `/api/v1/companies/${companyId}/timelister/meg/stempling/gjenoppta`,
      { method: 'POST' },
    ),
  stopMyClock: (
    companyId: number,
    payload: { break_minutes?: number; activity?: string; description?: string },
  ) =>
    json<SelfTimeEntry>(
      `/api/v1/companies/${companyId}/timelister/meg/stempling/stopp`,
      'POST',
      payload,
    ),
  listMyPeriods: (companyId: number) =>
    request<SelfTimesheetPeriod[]>(`/api/v1/companies/${companyId}/timelister/meg/perioder`),
  submitMyPeriod: (companyId: number, period_start: string, period_end: string) =>
    json<SelfTimesheetPeriod>(`/api/v1/companies/${companyId}/timelister/meg/perioder`, 'POST', {
      period_start,
      period_end,
    }),
  getMySummary: (companyId: number, fra: string, til: string) =>
    request<SelfSummary>(
      `/api/v1/companies/${companyId}/timelister/meg/oppsummering?fra=${encodeURIComponent(fra)}&til=${encodeURIComponent(til)}`,
    ),
  downloadMySummaryCsv: (companyId: number, fra: string, til: string) =>
    requestBlob(
      `/api/v1/companies/${companyId}/timelister/meg/oppsummering.csv?fra=${encodeURIComponent(fra)}&til=${encodeURIComponent(til)}`,
    ),

  // Employee KI (isolated, shared company quota)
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
    json<ExecuteEmployeeActionResponse>(
      `/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}/utfor-forslag`,
      'POST',
      { action_id: actionId },
    ),

  // Manager routes (called only when user has ledger:close / member:manage)
  getTeamWeek: (companyId: number, dato?: string) =>
    request<TeamWeeklyOverview>(
      `/api/v1/companies/${companyId}/timer/timelister/team${dato ? `?dato=${encodeURIComponent(dato)}` : ''}`,
    ),
  listAllPeriods: (companyId: number, statusFilter?: string) =>
    request<ManagerTimesheetPeriod[]>(
      `/api/v1/companies/${companyId}/timer/timelister/perioder${statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : ''}`,
    ),
  approvePeriod: (companyId: number, periodId: number) =>
    request<ManagerTimesheetPeriod>(
      `/api/v1/companies/${companyId}/timer/timelister/perioder/${periodId}/godkjenn`,
      { method: 'POST' },
    ),
  rejectPeriod: (companyId: number, periodId: number, reason: string) =>
    json<ManagerTimesheetPeriod>(
      `/api/v1/companies/${companyId}/timer/timelister/perioder/${periodId}/avvis`,
      'POST',
      { reason },
    ),
  bulkApprovePeriods: (companyId: number, periodIds: number[]) =>
    json<ManagerTimesheetPeriod[]>(
      `/api/v1/companies/${companyId}/timer/timelister/perioder/godkjenn-flere`,
      'POST',
      { period_ids: periodIds },
    ),
  transferPeriodToPayroll: (companyId: number, periodId: number) =>
    json<{ payroll_period: string; total_transferred_amount: string }>(
      `/api/v1/companies/${companyId}/timer/timelister/perioder/${periodId}/overfor-lonn`,
      'POST',
      {},
    ),
  listManagerProjects: (companyId: number) =>
    request<ManagerProject[]>(`/api/v1/companies/${companyId}/timer/prosjekter`),
  getProjectAccess: (companyId: number, projectId: number) =>
    request<ProjectAccess>(
      `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/medlemmer`,
    ),
  setProjectAccess: (
    companyId: number,
    projectId: number,
    restrict_members: boolean,
    user_ids: number[],
  ) =>
    json<ProjectAccess>(
      `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/medlemmer`,
      'PUT',
      { restrict_members, user_ids },
    ),
  listActivityPresets: (companyId: number) =>
    request<ActivityPreset[]>(`/api/v1/companies/${companyId}/timer/aktiviteter`),
  createActivityPreset: (
    companyId: number,
    payload: { name: string; project_id?: number | null; default_billable?: boolean },
  ) => json<ActivityPreset>(`/api/v1/companies/${companyId}/timer/aktiviteter`, 'POST', payload),
  deleteActivityPreset: (companyId: number, presetId: number) =>
    request<void>(`/api/v1/companies/${companyId}/timer/aktiviteter/${presetId}`, {
      method: 'DELETE',
    }),
  listMembers: (companyId: number) =>
    request<CompanyMember[]>(`/api/v1/companies/${companyId}/members`),
  listInvitations: (companyId: number) =>
    request<CompanyInvitation[]>(`/api/v1/companies/${companyId}/invitations`),
  inviteMember: (
    companyId: number,
    payload: {
      email: string;
      role: string;
      full_name?: string | null;
      employee_id?: number | null;
      portal?: 'timelister' | 'ansatt' | 'regnskap';
    },
  ) => json<CompanyInvitation>(`/api/v1/companies/${companyId}/invitations`, 'POST', payload),
  resendInvitation: (companyId: number, invitationId: number) =>
    request<CompanyInvitation>(
      `/api/v1/companies/${companyId}/invitations/${invitationId}/send-again`,
      { method: 'POST' },
    ),
  revokeInvitation: (companyId: number, invitationId: number) =>
    request<void>(`/api/v1/companies/${companyId}/invitations/${invitationId}`, {
      method: 'DELETE',
    }),
  listPayrollEmployees: (companyId: number) =>
    request<PayrollEmployeeSummary[]>(`/api/v1/companies/${companyId}/lonn/ansatte`),

  // Own AI agent keys (strictly bounded by caller's role)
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
  payload: { content: string; level: KiLevel; surface: 'timelister' | 'ansatt' },
  callbacks: EmployeeStreamCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    const err = new WrongCompanyError(
      t(
        'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
        'We stopped a request for a different company than the one you are viewing. Reload the page.',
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
    const raw = dataParts.join('\n');
    let parsed: unknown;
    try {
      parsed = JSON.parse(raw);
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

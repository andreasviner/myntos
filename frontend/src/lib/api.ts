/**
 * Typed client for the Myntos API.
 *
 * The site is static and the API lives on its own origin, so every call is a
 * cross-origin fetch with `credentials: 'include'`, because the session cookie is
 * httpOnly and Secure, which means no script here can read it, only send it.
 * That is the whole point: an XSS bug on this page cannot steal a login.
 *
 * The API answers errors as `{detail, code}`. `detail` is Norwegian prose meant
 * for the user; `code` is the stable identifier to branch on. Never branch on
 * `detail`.
 *
 * Every call goes through `request`, which is also where the wall between two
 * companies is enforced on this side: see `assertCompanyScope` below and
 * `lib/tenant.ts` for what it is defending against.
 */

import { reportClientError } from './clienterrors';
import type { FeedbackKind, FeedbackStatus } from './feedback';
import {
  applyLanguageHeader,
  currentLanguage,
  isEnglish,
  registerAccountLanguageSync,
  t,
  type AppLanguage,
} from './i18n';
import { activeCompanyId } from './tenant';

const configured = import.meta.env.PUBLIC_API_BASE_URL;

/** Where the backend lives. Set PUBLIC_API_BASE_URL at build time. */
export const API_BASE_URL = (configured ?? 'http://localhost:8000').replace(/\/+$/, '');

export const TIMELISTER_BASE_URL = (
  import.meta.env.PUBLIC_TIMELISTER_BASE_URL ?? 'https://timelister.myntos.no'
).replace(/\/+$/, '');

export const ANSATT_BASE_URL = (
  import.meta.env.PUBLIC_ANSATT_BASE_URL ?? 'https://ansatt.myntos.no'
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

  /** True when the caller simply is not signed in, not an error worth showing. */
  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  /**
   * True when the request failed before the backend could give a real answer
   * (network outage, timeout, 5xx gateway/restart error, or non-JSON proxy page).
   *
   * Never true for `WrongCompanyError`, which uses status 0 with code
   * `wrong-company` to refuse a client-side tenant mismatch.
   */
  get isTransient(): boolean {
    return (
      (this.status === 0 && this.code === 'network') ||
      this.status >= 500 ||
      this.code === 'invalid_json'
    );
  }
}

interface ValidationIssue {
  loc?: unknown[];
  msg?: string;
}

function messageFrom(status: number, body: unknown): string {
  if (typeof body === 'object' && body !== null && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string') return detail;
    // FastAPI's own request validation answers with a list of issues.
    if (Array.isArray(detail)) {
      const messages = (detail as ValidationIssue[])
        .map((issue) => issue.msg)
        .filter((msg): msg is string => typeof msg === 'string');
      if (messages.length > 0) return messages.join('. ');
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

/**
 * Refused because the data would have belonged to another company.
 *
 * An `ApiError` so that every page's existing error handling shows the message
 * rather than falling back to "noe gikk galt"; its own class so a caller that
 * genuinely means to reach across companies can tell this apart from a server
 * that said no. `status` is 0 for the same reason a network failure is: no
 * server ever answered this.
 */
export class WrongCompanyError extends ApiError {
  /** The company the page is about, and the one that was asked for or answered. */
  readonly expected: number | null;
  readonly actual: number;

  constructor(message: string, expected: number | null, actual: number) {
    super(0, message, 'wrong-company');
    this.name = 'WrongCompanyError';
    this.expected = expected;
    this.actual = actual;
  }
}

/** `/api/v1/companies/12` and everything under it, which is most of the API. */
const COMPANY_SCOPED = /^\/api\/v1\/companies\/(\d+)(?:[/?]|$)/;

/**
 * The company a path is about, or null for the account-wide endpoints.
 *
 * Read off the URL rather than passed in, so it cannot be omitted: a new
 * endpoint under `/companies/{id}/` is walled the moment it is written, without
 * its author having to know this exists.
 */
function companyInPath(path: string): number | null {
  const match = COMPANY_SCOPED.exec(path);
  return match === null ? null : Number(match[1]);
}

/**
 * Refuse to ask for, or to hand back, another company's data.
 *
 * Two checks against the id in the URL. Outward: it must be the company the
 * page is about (`lib/tenant.ts`), so a stale `Company` object held across a
 * switch, or a list built from another account, fails here instead of quietly
 * replacing the figures under a name that did not change. Inward: every
 * company-scoped answer the API sends names its own company, so a mismatch is
 * refused rather than rendered.
 *
 * The inward half has never caught anything, and the backend has two test files
 * whose whole job is to keep it that way. The point is that it goes on looking
 * without anybody remembering to.
 */
function assertCompanyScope(companyId: number, body: unknown): void {
  const rows = Array.isArray(body) ? body : [body];
  for (const row of rows) {
    if (typeof row !== 'object' || row === null) continue;
    const owner = (row as { company_id?: unknown }).company_id;
    if (typeof owner !== 'number' || owner === companyId) continue;
    const err = new WrongCompanyError(
      t(
        'Vi stoppet visningen: svaret fra serveren gjaldt et annet selskap.',
        'Display stopped: the server response belonged to a different company.',
      ),
      companyId,
      owner,
    );
    reportClientError('wrong_company', err);
    throw err;
  }
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  // Before the fetch, not after: a request for the wrong company must not be
  // sent, let alone have its answer painted. Silent when no company has been
  // chosen yet: a fresh browser has nothing for the request to contradict, and
  // the first company-scoped call of a session is made on the way to settling
  // the choice.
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
    // A network failure and a CORS rejection are indistinguishable here, and
    // the second one is by far the likelier during setup.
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
  // Valid JSON `null` (for instance a nullable GET or a 202 Accepted without a
  // payload) parses to `null` without throwing; only genuine parse failures are
  // invalid JSON.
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

/** Fetch a binary file (PDF, XML, CSV, ZIP) through the same company-scope wall. */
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
    const text = await response.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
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

// --- Accounts and organizations -------------------------------------------------

/**
 * The caller's standing on one account, which is now a thin thing.
 *
 * An account owns the companies set up under it and nothing else anybody looks
 * at. What a person may do with a set of books, and what those books cost, come
 * back with the books (`Company.role`, `Company.permissions`, `Company.plan`).
 *
 * There is no name here on purpose, and no page may print one. An account is
 * routinely called after the first company set up under it, and a name like
 * that shown anywhere near a *different* company reads as that company's data
 * having crossed over. See docs/company-isolation.md.
 */
export interface Membership {
  organization_id: number;
  role: string;
  /** What this role may do on the account: only ever `organization:*` here. */
  permissions: string[];
}

export interface User {
  id: number;
  email: string;
  full_name: string;
  email_verified: boolean;
  has_password: boolean;
  providers: string[];
  totp_enabled?: boolean;
  preferred_language?: AppLanguage;
}

export interface HealthStatus {
  status: string;
  version: string;
  environment: string;
  features: Record<string, boolean>;
}

export interface Session {
  user: User;
  memberships: Membership[];
  /** Optional plugin capabilities reported by the backend (e.g. `{ ki: true }`). */
  features?: Record<string, boolean>;
}

/** Returned by POST /auth/login when the account requires a second factor. */
export interface TotpChallenge {
  totp_required: true;
  challenge_token: string;
  expires_at: string;
}

export type LoginResult = Session | TotpChallenge;

export function isTotpChallenge(result: LoginResult): result is TotpChallenge {
  return 'totp_required' in result && result.totp_required === true;
}

export interface ProviderSummary {
  /** Matches the path segment in /auth/{code}/start. */
  code: string;
  label: string;
}

export interface Providers {
  password: boolean;
  /** The enforced minimum. Never hardcode this number in a form hint. */
  password_min_length: number;
  /** Only the providers this deployment has actually configured. */
  providers: ProviderSummary[];
  /**
   * Whether this deployment sends mail. Address confirmation and "forgot
   * password" are offered only when it does: both are a link only an inbox
   * can carry, and a button that can only fail is worse than none.
   */
  email_delivery: boolean;
  /** Public Cloudflare Turnstile site key when bot protection is active, else null. */
  turnstile_site_key?: string | null;
}

export const getHealth = (): Promise<HealthStatus> =>
  request<HealthStatus>('/api/v1/health', { credentials: 'omit' });

export type ServiceHealth = 'operational' | 'degraded' | 'outage' | 'maintenance';
export type DailyHealth = ServiceHealth | 'no_data';
export type StatusIncidentState =
  | 'investigating'
  | 'identified'
  | 'monitoring'
  | 'resolved'
  | 'scheduled';
export type StatusIncidentImpact = 'none' | 'minor' | 'major' | 'maintenance';

export interface StatusComponentView {
  id: string;
  status: ServiceHealth;
  latency_ms: number | null;
}

export interface DailyUptimeView {
  date: string;
  status: DailyHealth;
  uptime_percent: number | null;
  checks_total: number;
  checks_ok: number;
  avg_latency_ms: number | null;
}

export interface PublicIncidentView {
  id: number;
  title: string;
  body: string;
  status: StatusIncidentState;
  impact: StatusIncidentImpact;
  affected_components: string[];
  started_at: string;
  resolved_at: string | null;
  updated_at: string;
}

export interface EncryptionPostureView {
  transport_tls: boolean;
  documents_at_rest: boolean;
  working_files_at_rest: boolean;
  sensitive_fields_at_rest: boolean;
  payroll_pii: boolean;
  government_tokens: boolean;
  totp_secrets: boolean;
  webhook_secrets: boolean;
}

export interface PublicStatusResponse {
  source?: 'origin' | 'edge_monitor';
  status: ServiceHealth;
  checked_at: string;
  uptime_90d_percent: number | null;
  checks_90d_total: number;
  components: StatusComponentView[];
  daily_history: DailyUptimeView[];
  active_incidents: PublicIncidentView[];
  recent_incidents: PublicIncidentView[];
  encryption: EncryptionPostureView | null;
}

export const getPublicStatus = (): Promise<PublicStatusResponse> =>
  request<PublicStatusResponse>('/api/v1/status', { credentials: 'omit' });

export const getSession = (): Promise<Session> => request<Session>('/api/v1/auth/me');

let providersPromise: Promise<Providers> | null = null;

/**
 * The sign-in methods and password policy this deployment offers.
 *
 * Cached for the life of the page: the answer is deployment configuration, and
 * both the provider buttons and the password hint need it. A rejection is not
 * cached, or one blocked request would leave the page permanently degraded.
 */
export const getProviders = (): Promise<Providers> => {
  providersPromise ??= request<Providers>('/api/v1/auth/providers').catch((error: unknown) => {
    providersPromise = null;
    throw error;
  });
  return providersPromise;
};

export const login = (email: string, password: string): Promise<LoginResult> =>
  json<LoginResult>('/api/v1/auth/login', 'POST', { email, password });

export const completeTotpLogin = (challengeToken: string, code: string): Promise<Session> =>
  json<Session>('/api/v1/auth/login/totp', 'POST', {
    challenge_token: challengeToken,
    code,
  });

export const registerAccount = (payload: {
  email: string;
  password: string;
  full_name: string;
  organization_name?: string | null;
  preferred_language?: AppLanguage;
  turnstile_token?: string;
}): Promise<Session> =>
  json<Session>(
    '/api/v1/auth/register',
    'POST',
    payload.preferred_language === undefined && isEnglish()
      ? { ...payload, preferred_language: currentLanguage() }
      : payload,
  );

export const logout = (): Promise<void> => request<void>('/api/v1/auth/logout', { method: 'POST' });

export const acceptInvitation = (token: string): Promise<Session> =>
  json<Session>('/api/v1/auth/invitations/accept', 'POST', { token });

/** What an invitation says about itself, before anyone has signed in. */
export interface InvitationLookup {
  /** The books being shared. Never the account: that is not what is granted. */
  company_name: string;
  /** The address it was sent to. Any other account is refused the acceptance. */
  email: string;
  role: string;
  expires_at: string;
  /** Null when the account that sent it is gone. The invitation still works. */
  inviter_name: string | null;
  /**
   * Who the inviter addressed it to, when they named somebody.
   *
   * Offered as the name on the account being created, so a person invited by
   * name does not retype what the invitation already says.
   */
  full_name: string | null;
}

/**
 * Read an invitation without accepting it, and without being signed in.
 *
 * This is what lets the page an invitation link opens say who is asking and
 * into what, before it asks anybody to make an account. A 400
 * `invalid_invitation` is the one answer for every unusable token: unknown,
 * already used, or expired.
 *
 * POST, with the token in the body, for the reason the acceptance is a POST: a
 * secret in a query string ends up in access logs and Referer headers.
 */
export const lookupInvitation = (token: string): Promise<InvitationLookup> =>
  json<InvitationLookup>('/api/v1/auth/invitations/lookup', 'POST', { token });

// --- Links mailed to a person's own address ---------------------------------------
//
// Every token goes in a POST body, never a query string, for the reason the
// invitation lookup gives. The pages read it from the fragment of the mailed
// link (see lib/links.ts), which never reaches any server at all.

/** Confirm an address with the link mailed to it. Signs nobody in. */
export const verifyEmail = (token: string): Promise<void> =>
  json<void>('/api/v1/auth/email/verify', 'POST', { token });

/**
 * Mail the signed-in account a fresh confirmation link; the previous one dies.
 * A 429 `account_mail_rate_limited` is the hourly cap, and its message says so.
 */
export const sendVerificationMail = (): Promise<{ sent: boolean }> =>
  request<{ sent: boolean }>('/api/v1/auth/email/verification', { method: 'POST' });

/**
 * Ask for a reset link. The answer is the same 202 whether or not the address
 * has an account, so the page must say the same thing either way.
 */
export const forgotPassword = (email: string, turnstileToken?: string): Promise<void> =>
  json<void>(
    '/api/v1/auth/password/forgot',
    'POST',
    turnstileToken ? { email, turnstile_token: turnstileToken } : { email },
  );

/**
 * Set a new password with a reset link. Ends every session of that account.
 *
 * A 409 `bankid_account` is a link for an account that signs in with BankID,
 * which a reset never gives a password: its way to one is the switch below.
 */
export const resetPassword = (token: string, newPassword: string): Promise<void> =>
  json<void>('/api/v1/auth/password/reset', 'POST', { token, new_password: newPassword });

// --- Switching between BankID and e-mail ------------------------------------------
//
// An account that signs in with BankID signs in with nothing else: BankID's
// terms forbid using a BankID login to set up or restore a sign-in of our own
// (docs/integrations/bankid.md). So both directions are a switch that takes the
// other way in away, and neither is an ordinary link.

/**
 * Start switching the signed-in account to BankID, and get the BankID page to
 * send the browser to.
 *
 * A POST, not a `providerStartUrl` link: when it completes, the password and
 * any Google or Microsoft sign-in are gone and every other session is ended,
 * so the backend wants the password first (`password` is ignored for an
 * account without one, which needs a login in the last ten minutes instead).
 * A 403 `reauthentication_required` or `reauthentication_failed` says which
 * proof was missing.
 */
export const startBankidLink = (
  password: string | null,
  redirectTo: string,
  totpCode?: string | null,
): Promise<{ authorization_url: string }> =>
  json<{ authorization_url: string }>('/api/v1/auth/bankid/link', 'POST', {
    password,
    ...(totpCode ? { totp_code: totpCode } : {}),
    redirect_to: redirectTo,
  });

/**
 * Begin linking a Google or Microsoft identity via POST after re-authentication (SEC-06).
 */
export const startProviderLink = (
  provider: string,
  password: string | null,
  redirectTo: string,
  totpCode?: string | null,
): Promise<{ authorization_url: string }> =>
  json<{ authorization_url: string }>(
    `/api/v1/auth/${encodeURIComponent(provider)}/link`,
    'POST',
    {
      password,
      totp_code: totpCode ?? null,
      redirect_to: redirectTo,
    },
  );

/**
 * Mail a BankID account the link that moves it to e-mail and password.
 *
 * Nothing changes until the link is used; `email` is the address it went to,
 * which is always the account's own. A 429 is the hourly cap.
 */
export const requestSwitchToEmail = (): Promise<{ sent: boolean; email: string }> =>
  request<{ sent: boolean; email: string }>('/api/v1/account/switch-to-email', { method: 'POST' });

/**
 * Finish the switch with the mailed link: the password is set, BankID removed,
 * and every session ended. A 400 `invalid_email_token` is every unusable link.
 */
export const confirmSwitchToEmail = (token: string, newPassword: string): Promise<void> =>
  json<void>('/api/v1/auth/switch-to-email/confirm', 'POST', {
    token,
    new_password: newPassword,
  });

/**
 * What a federated flow is started for, which the backend needs to know before
 * the provider answers.
 *
 * `login` signs in a linked account. `signup` does the same, except that a
 * BankID linked to nothing goes on to `/fullfor-registrering/` to ask for an
 * address instead of being refused. `link` attaches Google or Microsoft to the
 * account that is signed in, from `/konto/`. For Google and Microsoft, which
 * carry an address, `login` and `signup` behave the same.
 *
 * BankID is never linked with `link`: the backend refuses it, because linking
 * BankID is a switch that removes every other way in. `startBankidLink` is the
 * way, and it asks for the password first.
 */
export type ProviderIntent = 'login' | 'signup' | 'link';

/** Where to send the browser to start a federated flow. */
export const providerStartUrl = (
  code: string,
  redirectTo: string,
  intent: ProviderIntent = 'login',
): string =>
  `${API_BASE_URL}/api/v1/auth/${encodeURIComponent(code)}/start` +
  `?redirect_to=${encodeURIComponent(redirectTo)}` +
  (intent === 'login' ? '' : `&intent=${intent}`) +
  (isEnglish() ? '&lang=en' : '');

/** A BankID signup held by the backend while the person types an address. */
export interface HeldProviderSignup {
  provider: string;
  provider_label: string;
  /** From BankID. Shown, not editable: that BankID vouched for it is the point. */
  full_name: string;
  expires_at: string;
  /** Where the person was going when they started, such as an invitation. */
  redirect_to: string | null;
}

/** Read a held signup. A 400 `invalid_provider_signup` is every unusable token. */
export const lookupProviderSignup = (token: string): Promise<HeldProviderSignup> =>
  json<HeldProviderSignup>('/api/v1/auth/provider-signup/lookup', 'POST', { token });

/**
 * Create the account a held signup was waiting for, signed in.
 *
 * A 409 `email_already_registered` means the address has an account. The hold
 * survives it, and that account is reached by signing in to it and switching it
 * to BankID from `/konto/`, never from here.
 *
 * The account this makes signs in with BankID and nothing else.
 */
export const completeProviderSignup = (payload: {
  token: string;
  email: string;
  organization_name?: string | null;
  preferred_language?: AppLanguage;
}): Promise<Session> =>
  json<Session>(
    '/api/v1/auth/provider-signup',
    'POST',
    payload.preferred_language === undefined && isEnglish()
      ? { ...payload, preferred_language: currentLanguage() }
      : payload,
  );

export const updateAccountPreferences = (payload: {
  preferred_language: AppLanguage;
}): Promise<{ preferred_language: AppLanguage }> =>
  json<{ preferred_language: AppLanguage }>('/api/v1/account/preferences', 'PATCH', payload);

registerAccountLanguageSync((lang) => updateAccountPreferences({ preferred_language: lang }));

// --- The signed-in person's own account ---------------------------------------------

/**
 * One place the person is signed in.
 *
 * `device` is the backend's coarse "Firefox på Linux", or null when the browser
 * said nothing it recognised. The raw user agent and the IP address are never
 * sent: see backend/src/myntos/auth/devices.py for why.
 */
export interface AccountSession {
  id: number;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  device: string | null;
  current: boolean;
}

export const listAccountSessions = (): Promise<AccountSession[]> =>
  request<AccountSession[]>('/api/v1/account/sessions');

export const endAccountSession = (sessionId: number): Promise<void> =>
  request<void>(`/api/v1/account/sessions/${sessionId}`, { method: 'DELETE' });

export const endOtherAccountSessions = (): Promise<void> =>
  request<void>('/api/v1/account/sessions/revoke-others', { method: 'POST' });

/**
 * One mobile device enrolled for Face ID / Touch ID / Android Biometrics.
 * Shown under «Mobilenheter med biometri» on /konto/ so a lost phone can be
 * revoked immediately without touching anything else.
 */
export interface BiometricDevice {
  id: number;
  device_name: string;
  platform: 'ios' | 'android';
  created_at: string;
  last_used_at: string | null;
}

export const listBiometricDevices = (): Promise<BiometricDevice[]> =>
  request<BiometricDevice[]>('/api/v1/account/devices');

export const revokeBiometricDevice = (deviceId: number): Promise<void> =>
  request<void>(`/api/v1/account/devices/${deviceId}`, { method: 'DELETE' });

export const revokeAllBiometricDevices = (): Promise<void> =>
  request<void>('/api/v1/account/devices/revoke-all', { method: 'POST' });

/**
 * One provider the person can sign in with. `removable` is the backend's
 * answer to "would there still be a way in", so the page never offers a
 * button it would refuse. Never true for BankID, which is left only by
 * switching to e-mail.
 */
export interface AccountIdentity {
  provider: string;
  label: string;
  linked_at: string;
  last_login_at: string | null;
  removable: boolean;
}

export const listAccountIdentities = (): Promise<AccountIdentity[]> =>
  request<AccountIdentity[]>('/api/v1/account/identities');

/**
 * A 409 `last_sign_in_method` is the backend keeping a way into the account,
 * and a 409 `bankid_account` is BankID, which is never removed this way.
 */
export const unlinkAccountIdentity = (provider: string): Promise<void> =>
  request<void>(`/api/v1/account/identities/${encodeURIComponent(provider)}`, {
    method: 'DELETE',
  });

/**
 * What deleting the account would do to one set of books the person is on.
 *
 * `leaves`: their access goes and the books carry on. `deleted`: nothing was
 * entered and nobody else is on them, so they go too. `blocks_*`: they are the
 * last owner of books somebody still needs, and the deletion is refused until
 * they hand them on.
 */
export type CompanyFate = 'leaves' | 'deleted' | 'closed' | 'blocks_members' | 'blocks_books';

/**
 * Carries `company_id` per row but lives outside `/companies/{id}/`, so the
 * company wall in `request()` does not inspect it: it is a list of every set of
 * books the person is on, by design, and none of it is painted as "this company".
 */
export interface ErasurePlan {
  companies: { company_id: number; company_name: string; fate: CompanyFate }[];
  keeps_name: boolean;
  blocked: boolean;
  requires_password: boolean;
  recent_login_until: string | null;
}

export const getErasurePlan = (): Promise<ErasurePlan> =>
  request<ErasurePlan>('/api/v1/account/erasure');

/** Delete the account. `password` is required when the account has one. */
export const eraseAccount = (password: string | null): Promise<void> =>
  json<void>('/api/v1/account/erasure', 'POST', { password });

// --- Two-factor authentication (TOTP + recovery codes) --------------------------

export interface TotpStatus {
  available: boolean;
  enabled: boolean;
  pending: boolean;
  confirmed_at: string | null;
  recovery_codes_remaining: number;
  can_enable: boolean;
}

export interface TotpSetup {
  secret: string;
  otpauth_uri: string;
  issuer: string;
  account_name: string;
  digits: number;
  period: number;
}

export interface TotpRecoveryCodes {
  recovery_codes: string[];
}

export const getTotpStatus = (): Promise<TotpStatus> =>
  request<TotpStatus>('/api/v1/account/totp');

export const startTotpSetup = (password: string): Promise<TotpSetup> =>
  json<TotpSetup>('/api/v1/account/totp/setup', 'POST', { password });

export const confirmTotpSetup = (code: string): Promise<TotpRecoveryCodes> =>
  json<TotpRecoveryCodes>('/api/v1/account/totp/confirm', 'POST', { code });

export const regenerateTotpRecoveryCodes = (
  password: string,
  code?: string | null,
): Promise<TotpRecoveryCodes> =>
  json<TotpRecoveryCodes>('/api/v1/account/totp/recovery-codes', 'POST', {
    password,
    code: code ?? null,
  });

export const disableTotp = (password: string, code?: string | null): Promise<void> =>
  json<void>('/api/v1/account/totp/disable', 'POST', { password, code: code ?? null });

// --- Deleting a company ----------------------------------------------------------
//
// A company with anything entered is not deleted at once: bokføringsloven § 13
// keeps its books for five years after the last financial year, so they are
// locked away until `retain_until` and deleted for good the day after. One with
// nothing entered goes at once. See docs/gdpr.md, «Deleting a company».

export interface ClosurePlan {
  /** `kept`: locked away until `retain_until`. `deleted`: gone at once. */
  outcome: 'kept' | 'deleted';
  retain_until: string | null;
  /** Years with vouchers, oldest first: one SAF-T file each to download first. */
  years: number[];
  members_leaving: number;
  live_keys: number;
  requires_password: boolean;
  recent_login_until: string | null;
}

export const getClosurePlan = (companyId: number): Promise<ClosurePlan> =>
  request<ClosurePlan>(`/api/v1/companies/${companyId}/sletting`);

/**
 * Delete the company. `companyName` is what the person typed to say which books
 * they meant. `password` is sent only when the account has one
 * (`requires_password`); an account that signed up with BankID, Google or
 * Microsoft sends null and must have signed in within the last ten minutes.
 */
export const closeCompany = (
  companyId: number,
  companyName: string,
  password: string | null,
): Promise<{ outcome: ClosurePlan['outcome']; retain_until: string | null }> =>
  json(`/api/v1/companies/${companyId}/sletting`, 'POST', {
    company_name: companyName,
    password,
  });

/**
 * A company the person deleted and still owns, while its books are kept.
 *
 * Outside `/companies/{id}/` on purpose, like the erasure plan: these are books
 * nobody is working in, and none of them is ever the active company.
 */
export interface ClosedCompany {
  id: number;
  orgnr: string | null;
  name: string;
  closed_at: string;
  /** Deleted for good the day after. */
  retain_until: string;
}

export const listClosedCompanies = (): Promise<ClosedCompany[]> =>
  request<ClosedCompany[]>('/api/v1/companies/slettede');

/** Open deleted books again. Answers with the company, ready to be made active. */
export const reopenCompany = (companyId: number): Promise<Company> =>
  json<Company>(`/api/v1/companies/slettede/${companyId}/gjenapne`, 'POST', {});

// --- Companies ------------------------------------------------------------------

export interface BankAccount {
  id: number;
  /** Eleven digits, no separators. `kontonummer()` in `lib/format.ts` groups it. */
  account: string;
  /** What the owner calls it: «Drift», «Skattetrekk». Null when unnamed. */
  label: string | null;
  /** Optional ISO 13616 IBAN for international and foreign-currency invoices. */
  iban?: string | null;
  /** Optional ISO 9362 BIC/SWIFT code. */
  bic?: string | null;
  /**
   * The account an invoice is paid into when it names none itself.
   *
   * Exactly one carries it for as long as the company has any account at all,
   * which is why the list can be read as "the first one is where money goes".
   */
  is_primary: boolean;
}

/** The levels of sharing with Myntos, lowest first. See lib/datasharing.ts. */
export type DataSharingLevel = 'none' | 'usage' | 'anonymised' | 'everything';

export interface Company {
  id: number;
  organization_id: number;
  orgnr: string | null;
  is_private?: boolean;
  name: string;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  currency_code: string;
  /** Decides the "MVA" suffix after the orgnr, and whether VAT may be charged at all. */
  vat_registered: boolean;
  /**
   * The day the registration took effect, ISO date, when later than the start of
   * the books. Entries dated before it get no VAT split. Null means "registered
   * for as long as the books go back".
   */
  vat_registered_from: string | null;
  /**
   * The last day (inclusive) the company was registered in Merverdiavgiftsregisteret
   * when it has deregistered or is deregistering. Entries dated on or before this day
   * retain full VAT codes; entries after it get no VAT split.
   */
  vat_registered_until: string | null;
  /** Decides the "Foretaksregisteret" marking every AS and NUF must carry. */
  in_foretaksregisteret: boolean;
  organisation_form: string | null;
  /**
   * Every account the company is paid into, primary first.
   *
   * A list and not a field: a business with a driftskonto and a
   * skattetrekkskonto has two, and which one an invoice names is a per-invoice
   * choice with `is_primary` as its default. Empty until someone adds one, and
   * an invoice cannot be issued while it is, because there would be nowhere to
   * pay it (see the `seller_bank_account` violation).
   */
  bank_accounts: BankAccount[];
  /**
   * Whether this company's bilag may be shown to a model at all.
   *
   * Per company rather than per user: it is a statement about a set of books,
   * and it has to hold whoever happens to be logged in. Off means no upload to
   * Løynd anywhere in the app, not merely a hidden button.
   */
  ki_enabled: boolean;
  /**
   * Whether keys for agents and integrations may be made for these books.
   *
   * Off until an owner or admin turns it on under Tilgang, after reading what
   * it means. Turning it off stops every key, for good. Changed only through
   * `setAgentAccess`, never through `updateCompany`.
   */
  agent_access_enabled: boolean;
  /**
   * What these books let Myntos use to improve Myntos. `none` until an owner or
   * admin chooses otherwise under Innstillinger; what each level covers is in
   * lib/datasharing.ts. Changed only through `setDataSharing`.
   */
  data_sharing: DataSharingLevel;
  /**
   * Whether somebody has proved through Altinn that they may act for this orgnr.
   *
   * False is the ordinary state for books somebody just typed an orgnr into,
   * and the header says «ubekreftet» rather than hiding anything: bookkeeping
   * is not gated on it, ownership is. `verifyCompany` is what changes it.
   */
  verified: boolean;
  /** When ownership was confirmed. ISO 8601, or null while unconfirmed. */
  verified_at: string | null;
  /** Whether the company has an uploaded logo for PDFs and the company selector. */
  has_logo?: boolean;
  /** Opaque cache-busting tag for the company's logo, or null when unset. */
  logo_version?: string | null;
  /** Unhandled (`ny`) incoming EHF + e-mail invoices waiting in Mottatt. */
  unbooked_incoming_count?: number;

  /**
   * What these books cost, and therefore what they may use.
   *
   * On the company and not on the account: a set of books is the thing that has
   * a size, so a regnskapsfører with twenty clients is twenty subscriptions
   * rather than one, and a private person with one company is not priced as
   * though they might have twenty. Nothing enforces it yet.
   */
  plan: string;
  /**
   * The last day of the books when the company has been dissolved (oppløst),
   * as an ISO date; null while it is in business. Nothing may be posted after
   * it, and its year's skattemelding is a forhåndsfastsetting. Set on
   * /arsavslutning/ (`windUp`).
   */
  wound_up_on?: string | null;
  /**
   * Earliest open financial year in Myntos («Første regnskapsår i Myntos»),
   * or null for zero-books roles without `ledger:read`.
   */
  first_financial_year?: number | null;
  /**
   * What *this* caller may do with *these* books.
   *
   * Access is a row per person per company, so the role travels with the
   * company rather than with the session: the same person can own their own
   * books and merely read a client's. Decide what to offer from `permissions`
   * and never from `role`, for the reason in docs/frontend-conventions.md: the
   * role to permission table belongs to the backend.
   */
  role: string;
  permissions: string[];

  // --- Copied from Enhetsregisteret ---
  // Refreshed by `refreshCompany`, and automatically when a company is created
  // or confirmed. The register is the authority for all of them.
  industry_code: string | null;
  industry_description: string | null;
  website: string | null;
  phone: string | null;
  email: string | null;
  /** Set when this company is a subunit: the main unit it belongs to. */
  parent_orgnr: string | null;
  /** When the register was last read. Null until it has been read once. */
  register_synced_at: string | null;
}

export const listCompanies = (): Promise<Company[]> => request<Company[]>('/api/v1/companies');

export const createCompany = (payload: {
  organization_id: number;
  orgnr?: string | null;
  is_private?: boolean;
  name: string;
  first_financial_year?: number;
  address_line?: string | null;
  postal_code?: string | null;
  city?: string | null;
  vat_registered?: boolean;
  in_foretaksregisteret?: boolean;
  organisation_form?: string | null;
  bank_account?: string | null;
}): Promise<Company> => json<Company>('/api/v1/companies', 'POST', payload);

/**
 * Correct the company's own details. Every omitted field is left alone.
 *
 * `orgnr` is editable only while the company is unconfirmed, which is what
 * makes a typo in nine digits a correction rather than a rebuild. Once somebody
 * has confirmed ownership in Altinn the number is settled, and a changed one is
 * refused with 409 `company_orgnr_locked`; 409 `duplicate_company` is the other
 * refusal, for a number this organization already keeps books under.
 */
export const updateCompany = (
  companyId: number,
  payload: {
    orgnr?: string | null;
    name?: string;
    address_line?: string | null;
    postal_code?: string | null;
    city?: string | null;
    vat_registered?: boolean;
    /** Null clears it; leaving the key out leaves it alone. */
    vat_registered_from?: string | null;
    /** Null clears it; leaving the key out leaves it alone. */
    vat_registered_until?: string | null;
    in_foretaksregisteret?: boolean;
    organisation_form?: string | null;
    ki_enabled?: boolean;
    /** Earliest financial year in Myntos (2000–2100). */
    first_financial_year?: number;
  },
): Promise<Company> => json<Company>(`/api/v1/companies/${companyId}`, 'PATCH', payload);

/**
 * Add an account the company is paid into.
 *
 * `account` may carry the separators people type (`1506.20.33158`) or a
 * Norwegian IBAN; the backend normalises it and verifies the mod-11 check
 * digit. Two refusals worth telling apart: 422 `invalid_bank_account` for a
 * number that cannot be one, and 409 `duplicate_bank_account` for one this
 * company already holds.
 *
 * The first account added is the primary whatever `is_primary` says: a company
 * with accounts and no default has nowhere for its next invoice to be paid.
 *
 * Answers with the whole company, like the other two below, because promoting
 * an account changes another account's row as well; "the account that changed"
 * was never one row. Hand the answer to `setActiveCompany` the same way an
 * `updateCompany` answer is handled.
 */
export const addBankAccount = (
  companyId: number,
  payload: {
    account: string;
    label?: string | null;
    iban?: string | null;
    bic?: string | null;
    is_primary?: boolean;
  },
): Promise<Company> =>
  json<Company>(`/api/v1/companies/${companyId}/bankkontoer`, 'POST', payload);

/**
 * Correct a number, rename an account, update IBAN/BIC, or make it the one invoices default to.
 *
 * Every omitted field is left alone; an empty `label`, `iban`, or `bic` clears the field.
 * `is_primary: true` promotes this account and demotes whichever held it.
 * `is_primary: false` is refused on the account that currently is primary, with
 * 409 `primary_bank_account_required`: the way to move the marking is to
 * promote the account it should move to.
 */
export const updateBankAccount = (
  companyId: number,
  bankAccountId: number,
  payload: {
    account?: string;
    label?: string | null;
    iban?: string | null;
    bic?: string | null;
    is_primary?: boolean;
  },
): Promise<Company> =>
  json<Company>(`/api/v1/companies/${companyId}/bankkontoer/${bankAccountId}`, 'PATCH', payload);

/**
 * Close an account. Nothing that has already been issued changes.
 *
 * An issued salgsdokument carries its own copy of the number it named, and a
 * draft pointed here falls back to the primary the next time it is saved.
 * Deleting the primary promotes the oldest account that remains.
 */
export const deleteBankAccount = (companyId: number, bankAccountId: number): Promise<Company> =>
  request<Company>(`/api/v1/companies/${companyId}/bankkontoer/${bankAccountId}`, {
    method: 'DELETE',
  });

/**
 * Confirm through Altinn that these books belong to the caller.
 *
 * Requires the ID-porten login, and reads the same list `listAuthorizedParties`
 * does. Three rejections worth branching on, by `code` and status:
 *
 * - **409, no code**: no usable government login. Offer the ID-porten button.
 * - **403 `not_authorized_for_party`**: Altinn does not list this orgnr for
 *   this person. Rights are granted in Altinn, not here.
 * - **409 `company_already_claimed`**: another account confirmed this orgnr
 *   first. Ask the person whether to go on, and call again with `evenIfClaimed`
 *   if they say yes. `confirmOwnership` in `lib/ownership.ts` does both; go
 *   through it rather than calling this directly.
 *
 * `evenIfClaimed` is the person's yes to that question, and is only ever sent
 * after they have been asked.
 */
export const verifyCompany = (companyId: number, evenIfClaimed = false): Promise<Company> =>
  evenIfClaimed
    ? json<Company>(`/api/v1/companies/${companyId}/bekreft`, 'POST', { even_if_claimed: true })
    : request<Company>(`/api/v1/companies/${companyId}/bekreft`, { method: 'POST' });

/** The code a 409 from `verifyCompany` carries when somebody confirmed it first. */
export const ALREADY_CLAIMED = 'company_already_claimed';

/** The code a 409 from `updateCompany` carries when the orgnr is settled. */
export const ORGNR_LOCKED = 'company_orgnr_locked';

/** Codes a 409 from `updateCompany` carries when `first_financial_year` cannot move. */
export const FIRST_FINANCIAL_YEAR_CLOSED = 'first_financial_year_closed_year';
export const FIRST_FINANCIAL_YEAR_OPENING_EXISTS = 'first_financial_year_opening_exists';
export const FIRST_FINANCIAL_YEAR_ENTRIES_EXIST = 'first_financial_year_entries_exist';
export const FIRST_FINANCIAL_YEAR_CHANGE_BLOCKED = 'first_financial_year_change_blocked';

// --- Enhetsregisteret --------------------------------------------------------------

/** Registered share capital, for the organisation forms that have one. */
export interface Capital {
  /** A decimal string, never a number: kroner do not survive a float. */
  amount: string;
  currency: string;
  shares: number | null;
}

/**
 * What Brønnøysundregistrene has on file for an organisasjonsnummer.
 *
 * Everything the register holds, not the handful the signup form fills in: the
 * lookup is one request either way, and each field left out is a field somebody
 * types instead.
 */
export interface RegisteredUnit {
  orgnr: string;
  name: string;
  organisation_form: string | null;
  organisation_form_description: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  registered_in_vat_register: boolean;
  /** Decides the "Foretaksregisteret" marking § 5-1-2 requires on every invoice. */
  registered_in_foretaksregisteret: boolean;
  bankrupt: boolean;
  under_liquidation: boolean;
  under_forced_liquidation: boolean;
  municipality: string | null;
  municipality_number: string | null;
  country: string | null;
  /** Only set when it differs from the business address, usually a postboks. */
  postal_address_line: string | null;
  postal_address_postal_code: string | null;
  postal_address_city: string | null;
  /** SN2007. The næringsspesifikasjon asks for the first one. */
  industry_code: string | null;
  industry_description: string | null;
  /** Up to two more, as [code, description] pairs. */
  secondary_industries: [string, string][];
  website: string | null;
  phone: string | null;
  mobile: string | null;
  email: string | null;
  /** ISO dates, as the register gives them. */
  established_on: string | null;
  registered_on: string | null;
  registered_in_foretaksregisteret_on: string | null;
  registered_in_vat_register_on: string | null;
  /** The last annual accounts the register has received, as a year. */
  last_submitted_annual_accounts: string | null;
  /**
   * The day the register deleted the unit, as an ISO date; null for a live one.
   * A deleted unit carries little more than its name and form, and is shown as
   * deleted («slettet») wherever «konkurs» would be.
   */
  deleted_on?: string | null;
  /** Set on a subunit: the main unit it belongs to, and where its roles live. */
  parent_orgnr: string | null;
  in_group: boolean;
  /** Null when nobody has reported one, which is not the same as zero. */
  employees: number | null;
  language: string | null;
  sector_code: string | null;
  sector_description: string | null;
  capital: Capital | null;
  purpose: string[];
  activity: string[];
  /** Names this unit used to have. */
  former_names: string[];
  registered_in_frivillighetsregisteret: boolean;
  registered_in_stiftelsesregisteret: boolean;
  is_subunit: boolean;
}

/**
 * One registered role: a board member, a daglig leder, a revisor.
 *
 * Names only. The register pairs a person with a birth date; that is personal
 * data with no bookkeeping use and the backend drops it.
 */
export interface RegisteredRole {
  /** The rollegruppe: `STYR`, `DAGL`, `REVI`, `REGN`, `INNH`… */
  group: string;
  group_description: string;
  /** The role within it: `LEDE`, `MEDL`, `VARA`… */
  code: string;
  description: string;
  name: string;
  /** Set when the holder is a company, as revisor and regnskapsfører usually are. */
  orgnr: string | null;
  /** "Representant for de ansatte" and the like, when the register says. */
  elected_by: string | null;
}

/**
 * Whether a registered role holder can open the books.
 *
 * The register gives a name and nothing else, so this is a name match and the
 * value says how much that match is worth:
 *
 * - `bekreftet`: a member whose ID-porten login carries this name. Both names
 *   come from Folkeregisteret, so it is the same person twice.
 * - `trolig`: a member whose *account* name matches. Probably them; nobody
 *   has proved it.
 * - `invitert`: asked, not yet joined.
 * - `ingen`: nobody in the organization goes by this name.
 * - `selskap`: the holder is a revisor or regnskapsfører firm, so the
 *   question does not apply.
 *
 * It grants nothing and enforces nothing. Only `/companies/{id}/register` and
 * `/companies/{id}/hent` fill it in; the bare Enhetsregisteret lookup has no
 * organization to resolve it against and leaves it at `ingen`.
 */
export type RegisterAccess = 'bekreftet' | 'trolig' | 'invitert' | 'ingen' | 'selskap';

/** A registered role, plus what is known about that person's access. */
export interface RegisteredRoleWithAccess extends RegisteredRole {
  access: RegisterAccess;
  /** The organization role they hold, or would hold on accepting. */
  access_role: string | null;
  /** The Myntos-side name, when it is not the register's own spelling. */
  access_name: string | null;
  /** Where a pending invitation went. */
  access_email: string | null;
}

/**
 * Look up a company or party by organisasjonsnummer.
 *
 * Rejects with an `ApiError` whose `code` distinguishes the cases worth telling
 * apart: `invalid_orgnr` (the number cannot be right), `unit_not_found`,
 * `unit_deleted`, and `register_unavailable` (ask again later, or type it in).
 */
export const lookupUnit = (orgnr: string): Promise<RegisteredUnit> =>
  request<RegisteredUnit>(`/api/v1/enhetsregisteret/${encodeURIComponent(orgnr)}`);

/**
 * Everything Enhetsregisteret says about a company, and when it said it.
 *
 * The same shape whether it was just fetched or read back out of storage, so a
 * page renders one exactly as it renders the other.
 */
export interface RegisterAnswer {
  unit: RegisteredUnit;
  roles: RegisteredRoleWithAccess[];
  /** ISO 8601. Shown beside the data: a cached answer has to say how old it is. */
  fetched_at: string;
}

/** A company after a register refresh, and everything the register knows. */
export interface CompanyRefresh extends RegisterAnswer {
  company: Company;
  /** Which stored fields the register moved. Empty when it agreed with all. */
  changed: string[];
}

/**
 * What the register last said, without asking it again.
 *
 * `null` when nothing has been stored yet (a company set up while Brønnøysund
 * was down) or when everything stored describes an orgnr the company no longer
 * has. This is what a page load should use; `refreshCompany` is how you ask for
 * a fresh answer, and it needs the permission that editing the company needs.
 */
export const getCompanyRegister = (companyId: number): Promise<RegisterAnswer | null> =>
  request<RegisterAnswer | null>(`/api/v1/companies/${companyId}/register`);

/**
 * Re-read everything Enhetsregisteret says about this company.
 *
 * Businesses move, cross the VAT threshold and change their næring, and none of
 * those tells Myntos anything; this is how the stored copy catches up. The
 * name is deliberately never overwritten: a name somebody edited on purpose and
 * one that has gone stale are indistinguishable from the server.
 *
 * Also runs by itself when a company is created and when one is confirmed.
 */
export const refreshCompany = (companyId: number): Promise<CompanyRefresh> =>
  request<CompanyRefresh>(`/api/v1/companies/${companyId}/hent`, {
    method: 'POST',
  });

// --- Altinn: the companies the person may report for -------------------------------

/** Whether an ID-porten login exists, and who it belongs to. */
export interface GovernmentLoginStatus {
  /** False when the deployment has no ID-porten client. Offer nothing then. */
  available: boolean;
  logged_in: boolean;
  /** The person who logged in. A fødselsnummer, so it is shown, never stored. */
  pid: string | null;
  acr: string | null;
  expires_at: string | null;
  /**
   * Whether this account has ever proved who it belongs to.
   *
   * Outlives `logged_in`, which is about an authorization that expires within
   * the hour. "Have you shown us who you are" and "can you file right now" are
   * different questions and the interface asks both.
   */
  linked: boolean;
  /** The name ID-porten gave. Null when the deployment lacks the `profile` scope. */
  linked_name: string | null;
  linked_at: string | null;
}

export const getGovernmentLoginStatus = (): Promise<GovernmentLoginStatus> =>
  request<GovernmentLoginStatus>('/api/v1/skatt/status');

/**
 * Where to send the browser to log in with ID-porten.
 *
 * A full page navigation, like the federated sign-in above and for the same
 * reason: BankID will not run in a fetch. `redirectTo` is validated
 * server-side as site-relative, so it cannot become an open redirect.
 */
export const governmentLoginStartUrl = (redirectTo: string): string =>
  `${API_BASE_URL}/api/v1/skatt/idporten/start?redirect_to=${encodeURIComponent(redirectTo)}`;

/** One company Altinn says the logged-in person may report for. */
export interface AuthorizedParty {
  orgnr: string;
  name: string;
  /** Altinn's own key for the party, carried through to a later submission. */
  party_id: number;
  /** "AS", "ENK", "BEDR"… when Altinn knows it. */
  unit_type: string | null;
  /** The main unit, when this is a subunit of one. */
  parent_orgnr: string | null;
  /** Altinn's own role codes: DAGL, REGN, LEDE. Not translated. */
  roles: string[];
  /**
   * Altinn 3 access packages (tilgangspakker), e.g. merverdiavgift or
   * skatt-naering. Replaces Altinn roles in access checks from 2026-12-01, so
   * this may be populated even when `roles` is empty.
   */
  access_packages?: string[];
  /**
   * True when Altinn marks this company as deleted (`isDeleted`). Kept so
   * dissolved companies can still be picked and confirmed for their final tax
   * return (forhåndsfastsetting), while being clearly marked in the picker.
   */
  is_deleted?: boolean;
  /**
   * True when another organization has already confirmed ownership of this
   * orgnr, so confirming it here asks «Er du sikker?» first.
   *
   * Said next to the choice rather than after a failed save. Which organization
   * holds the claim is deliberately not disclosed: the caller is not a member
   * of it, and the way in is to ask them for access.
   */
  claimed: boolean;
}

/**
 * The companies the person may report for, from Altinn's access management.
 *
 * Requires the ID-porten login, and does not spend it. Rejects with 409 when
 * there is none. Check `getGovernmentLoginStatus()` first; the 409 is the
 * answer to a login that expired between the two calls, not the normal path.
 */
export const listAuthorizedParties = (): Promise<AuthorizedParty[]> =>
  request<AuthorizedParty[]>('/api/v1/skatt/altinn/authorized-parties');

// --- Members and invitations -----------------------------------------------------

export interface Member {
  user_id: number;
  email: string;
  full_name: string;
  role: string;
  is_self: boolean;
  /**
   * Whether this colleague has proved through ID-porten who they are.
   *
   * The fact travels; the fødselsnummer behind it never leaves the server.
   */
  government_linked: boolean;
  /** The name ID-porten gave, when there is one. */
  government_name: string | null;
  /** ISO 8601, when the link was last renewed by a login. */
  government_verified_at: string | null;
}

export interface Invitation {
  id: number;
  email: string;
  role: string;
  expires_at: string;
  /** Who it was addressed to, when the inviter named somebody. */
  full_name: string | null;
  /** ISO 8601. Null only on responses that predate the field. */
  created_at: string | null;
  /** The colleague who sent it. Null once that account is gone. */
  invited_by: string | null;
  /** Only ever populated on the response that created it, since the token is stored hashed. */
  invite_url: string | null;
  /**
   * Whether the mail service took the invitation.
   *
   * False covers both a deployment with no mail configured and a message the
   * relay refused; either way the invitation exists and the link is the way
   * round it. True is not "arrived": Cloudflare answers before its spam filter
   * runs, which is why the pages show the link whatever this says. Null on the
   * listing, which is not about a fresh invitation and where nobody is waiting
   * to hear.
   */
  email_sent: boolean | null;
}

// Members and invitations belong to one company, not to the account. Inviting
// somebody to help with one client used to hand them every client on the
// account, and the form that did it sat under the account, where nothing said
// so. See docs/company-isolation.md.

export const listMembers = (companyId: number): Promise<Member[]> =>
  request<Member[]>(`/api/v1/companies/${companyId}/members`);

export const listInvitations = (companyId: number): Promise<Invitation[]> =>
  request<Invitation[]>(`/api/v1/companies/${companyId}/invitations`);

/**
 * Invite an address to one company's books, optionally naming the person.
 *
 * The name is a label and never a check: acceptance still requires signing in
 * as the invited address. What it buys is an email that greets somebody and a
 * register role list that can show a board member has been asked.
 */
export const inviteMember = (
  companyId: number,
  email: string,
  role: string,
  fullName?: string | null,
  options?: { employeeId?: number | null; portal?: 'regnskap' | 'timelister' | 'ansatt' | null },
): Promise<Invitation> =>
  json<Invitation>(`/api/v1/companies/${companyId}/invitations`, 'POST', {
    email,
    role,
    full_name: fullName ?? null,
    ...(options?.employeeId !== undefined ? { employee_id: options.employeeId } : {}),
    ...(options?.portal !== undefined && options.portal !== null ? { portal: options.portal } : {}),
  });

/**
 * Send a pending invitation again, with a new link.
 *
 * The previous link stops working, because only the token's hash is stored and
 * there is no way to send the old one twice. The message says so. The row keeps
 * its id, its role and its name, which is the difference from revoking and
 * retyping the address.
 */
export const resendInvitation = (companyId: number, invitationId: number): Promise<Invitation> =>
  json<Invitation>(
    `/api/v1/companies/${companyId}/invitations/${invitationId}/send-again`,
    'POST',
    {},
  );

export const revokeInvitation = (companyId: number, invitationId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/invitations/${invitationId}`, {
    method: 'DELETE',
  });

export const changeMemberRole = (
  companyId: number,
  userId: number,
  role: string,
): Promise<Member> =>
  json<Member>(`/api/v1/companies/${companyId}/members/${userId}`, 'PATCH', { role });

/** Take away someone's access to these books, or give up your own. */
export const removeMember = (companyId: number, userId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/members/${userId}`, {
    method: 'DELETE',
  });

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
): Promise<Approval[]> =>
  request<Approval[]>(`/api/v1/companies/${companyId}/godkjenninger?status=${status}`);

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
): Promise<Approval> =>
  json<Approval>(`/api/v1/companies/${companyId}/godkjenninger/${approvalId}/godkjenn`, 'POST', {
    files,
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

const VIEWABLE_FILE_TYPES = new Set([
  'application/pdf',
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/heic',
]);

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
  invoice_language?: InvoiceLanguage | null;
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
    invoice_language?: InvoiceLanguage | null;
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
    invoice_language?: InvoiceLanguage | null;
  },
): Promise<Party> =>
  json<Party>(`/api/v1/companies/${companyId}/parties/${partyPk}`, 'PATCH', payload);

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
  lines: {
    type_code: string;
    gross_amount: string;
    tax_code?: string | null;
    account_number?: string | null;
    description?: string | null;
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

/** One account behind a line of the accounts. */
export interface ReportAccount {
  account_number: string;
  description: string;
  amount: string;
}

/** One line of a resultatregnskap or balanse; `key` is the same in every year. */
export interface ReportLine {
  key: string;
  label: string;
  /** `gruppe` sums accounts, listed in `accounts`; `sum` adds up lines above. */
  kind: 'gruppe' | 'sum';
  amount: string;
  accounts: ReportAccount[];
}

export interface ReportYear {
  year: number;
  start_date: string;
  end_date: string;
  closed: boolean;
  voucher_count: number;
  /** The date of the year's last voucher; null when nothing is posted in it. */
  last_entry: string | null;
  resultat: ReportLine[];
  balanse: ReportLine[];
}

export interface ReportPeriod {
  start_date: string;
  end_date: string;
  voucher_count: number;
  last_entry: string | null;
  resultat: ReportLine[];
  balanse: ReportLine[];
}

export interface Accounts {
  company_id: number;
  /** Newest first. */
  years: ReportYear[];
  /** Populated when a custom date range (`fra`, `til`) was requested. */
  period: ReportPeriod | null;
}

export interface TrialBalanceRow {
  account_number: string;
  description: string;
  account_type: 'eiendel' | 'gjeld' | 'egenkapital' | 'inntekt' | 'kostnad';
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  period_net: string;
  closing_balance: string;
  is_derived: boolean;
}

export interface TrialBalanceTotals {
  opening_debit: string;
  opening_credit: string;
  period_debit: string;
  period_credit: string;
  period_net: string;
  closing_debit: string;
  closing_credit: string;
  balanced: boolean;
}

export interface TrialBalance {
  company_id: number;
  start_date: string;
  end_date: string;
  rows: TrialBalanceRow[];
  totals: TrialBalanceTotals;
  undisposed_prior_result: string;
}

export interface GeneralLedgerLine {
  transaction_date: string;
  voucher_id: number;
  voucher_no: string;
  journal: string;
  description: string;
  party_name: string | null;
  tax_code: string | null;
  debit: string;
  credit: string;
  running_balance: string;
}

export interface GeneralLedgerAccount {
  account_number: string;
  description: string;
  account_type: 'eiendel' | 'gjeld' | 'egenkapital' | 'inntekt' | 'kostnad';
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  closing_balance: string;
  lines: GeneralLedgerLine[];
}

export interface GeneralLedger {
  company_id: number;
  start_date: string;
  end_date: string;
  account_filter: string | null;
  accounts: GeneralLedgerAccount[];
  total_debit: string;
  total_credit: string;
  line_count: number;
}

export interface AgingBreakdown {
  ikke_forfalt: string;
  dager_1_30: string;
  dager_31_60: string;
  dager_61_90: string;
  over_90: string;
}

export interface OpenItem {
  reference: string;
  document_date: string;
  due_date: string;
  days_overdue: number;
  amount: string;
  description: string;
}

export interface SubledgerParty {
  party_id: number;
  party_number: string;
  name: string;
  orgnr: string | null;
  balance_account: string;
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  closing_balance: string;
  aging: AgingBreakdown;
  open_items: OpenItem[];
}

export interface SubledgerTotals {
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  closing_balance: string;
  aging: AgingBreakdown;
}

export interface SubledgerReport {
  company_id: number;
  party_type: 'kunde' | 'leverandor';
  as_of: string;
  period_start: string;
  control_accounts: string[];
  parties: SubledgerParty[];
  totals: SubledgerTotals;
  control_account_balance: string;
  unallocated_balance: string;
  reconciles: boolean;
}

export interface VatSummaryRow {
  standard_tax_code: string;
  tax_code: string;
  description: string;
  side: 'utgaaende' | 'inngaaende' | 'ikke_rapporterbar';
  is_reportable: boolean;
  rate: string;
  vat_specification: string | null;
  basis: string | null;
  vat_amount: string;
  line_count: number;
}

export interface VatLineDetail {
  gl_posting_date: string;
  transaction_date: string;
  voucher_id: number;
  voucher_no: string;
  journal: string;
  account_number: string;
  account_description: string;
  description: string;
  party_name: string | null;
  tax_code: string;
  standard_tax_code: string;
  is_reportable: boolean;
  vat_specification: string | null;
  rate: string;
  basis: string;
  output_vat: string;
  input_vat: string;
  net_vat: string;
}

export interface VatReport {
  company_id: number;
  start_date: string;
  end_date: string;
  summary: VatSummaryRow[];
  lines: VatLineDetail[];
  total_output_vat: string;
  total_input_vat: string;
  net_vat: string;
}

/** Where a proposed category came from. See /ki. */
/** Where one proposed field came from: the text of the bilag, or Løynd. */
/**
 * Where a proposed value came from.
 *
 * `beregnet` is neither of the other two: it is arithmetic on something read,
 * and the only thing that produces it is a foreign total multiplied by a
 * published Norges Bank rate. Shown differently because the user can check it
 * against a rate table, which is true of no other proposal.
 */
export type FieldSource = 'dokument' | 'ki' | 'beregnet';

/**
 * What an uploaded document appears to say, as form values.
 *
 * Everything is nullable: the backend proposes only what it actually found, so
 * a null means "we could not tell", never "zero" or "none". `sources` names the
 * fields that were proposed and where each one came from, which is what lets the
 * form mark them as read rather than typed, and a reading apart from a guess.
 */
export interface InvoiceSuggestion {
  direction: Direction;
  type_code: string | null;
  type_label: string | null;
  type_source: FieldSource | null;
  tax_code: string | null;
  occurred_on: string | null;
  gross_amount: string | null;
  vat_amount: string | null;
  description: string | null;
  party_id: number | null;
  counterparty_name: string | null;
  counterparty_orgnr: string | null;
  invoice_number: string | null;
  currency_code: string | null;
  /**
   * The total as the bilag prints it, when that is not in kroner.
   *
   * `gross_amount` is null in that case on purpose: the ledger is in kroner, and
   * what the account was charged is on the bank statement rather than on the
   * document. This is the number to show the user while they look it up.
   */
  foreign_amount: string | null;
  /**
   * Norges Bank's rate, and the day it is quoted for, when `gross_amount` was
   * worked out from `foreign_amount` instead of read off the page. Both are
   * shown next to the amount so the multiplication can be repeated by hand.
   */
  exchange_rate: string | null;
  rate_quoted_on: string | null;
  filled: string[];
  sources: Record<string, FieldSource>;
  warnings: string[];
  /** Whether a model was actually consulted. False when KI is off, unconfigured, or down. */
  ki_used: boolean;
  /**
   * The KI level that answered: lower than the one asked for when the company
   * had no plan or no tokens left (a warning then says why), null when no
   * model was asked.
   */
  ki_level?: KiLevel | null;
  /**
   * What the register still needs to know. Answered with `answerSuggestion`,
   * which comes back with a better proposal.
   */
  questions: SuggestionQuestion[];
  /**
   * Where the answers go: `answerSuggestion` continues from this reading
   * instead of reading the files again. Null when no model was asked, and then
   * the bilag is simply read again.
   */
  reading_id: string | null;
  /** One row per uploaded file, in upload order. */
  documents_read: DocumentRead[];
  /**
   * Whether anything besides the documents was put in front of the model: the
   * company's registered formål and aktivitet, and the sentence the user typed.
   */
  context_used: boolean;
  /**
   * True when the request was text-only (no files attached) and the model or
   * bookkeeping rules say a receipt or invoice is required before posting.
   */
  bilag_required?: boolean;
  /** Actionable explanation shown when `bilag_required` is true. */
  bilag_warning?: string | null;
}

/** Something the documents did not settle. */
export interface SuggestionQuestion {
  text: string;
  /** The form field the answer would fill, when it maps to one. */
  field: string | null;
  /** True for the one question the model composed rather than the register. */
  asked_by_model: boolean;
  /**
   * Which question this is (`belop`, `innbetaling`, `kategori_tvil`,
   * `kategori`, `mva_satser`, `driftsmiddel`, or `ki` for the model's own).
   * Sent back with the answer; an answered key is not asked again.
   */
  key: string;
  /** The answers it can be given with one press. Empty for an open question. */
  options: SuggestionOption[];
}

/** One answer to a question, given with a press. */
export interface SuggestionOption {
  /** What the button says, and what is sent back as the answer. */
  label: string;
  /** The category this answer means, when it means one. */
  type_code: string | null;
  /** The VAT code this answer means, when it means one. */
  tax_code: string | null;
  /** The payment is several things: one line each, in a composite entry. */
  split: boolean;
}

/** What the person said to one question. */
export interface SuggestionAnswer {
  key: string | null;
  question: string;
  answer: string;
}

/** One uploaded file, and how much text came out of it. */
export interface DocumentRead {
  filename: string;
  content_type: string;
  /** Zero means nothing was read from this one: a blurred photo, a blank page. */
  chars: number;
}

export const getCompanyCatalogue = (
  companyId: number,
  dato?: string,
): Promise<CompanyCatalogue> => {
  const query = dato ? `?dato=${encodeURIComponent(dato)}` : '';
  return request<CompanyCatalogue>(`/api/v1/companies/${companyId}/cashflow/types${query}`);
};

/**
 * Read the uploaded bilag and get the entry form filled in. Stores nothing.
 *
 * Takes a list because a bilag is often not one file. A purchase from a private
 * seller on FINN is documented by the advert, the chat where the price was
 * agreed, the receipt and the line on the bank statement, and no one of the four
 * is the bilag; together they are. There is deliberately no limit on how many.
 *
 * `forklaring` is the sentence the user typed about the payment, for the bilag
 * the documents cannot settle on their own: three thousand kroner arriving from
 * a private account is a deposit from the owner, a repaid loan or a sale, and
 * the paperwork looks identical in all three cases. This request only shows it to
 * the model; it is the form's description field, so registering the payment is
 * what stores and posts it, as the bilagstekst.
 */
/**
 * Read a bilag and propose the entry, in one JSON answer.
 *
 * The register's own page uses `interpretDocumentStreaming` below, because the
 * wait is worth showing. This is the same proposal without the frames, kept
 * because the route is: a caller that only wants the answer should not have to
 * parse a stream to get it.
 */
export const interpretDocument = (
  companyId: number,
  files: File[],
  forklaring?: string,
  retning?: Direction,
  niva: KiLevel = 'free',
): Promise<InvoiceSuggestion> => {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (forklaring !== undefined && forklaring.trim() !== '') {
    form.append('forklaring', forklaring.trim());
  }
  if (retning !== undefined) form.append('retning', retning);
  form.append('niva', niva);
  return request<InvoiceSuggestion>(`/api/v1/companies/${companyId}/cashflow/forslag`, {
    method: 'POST',
    body: form,
  });
};

/**
 * Answer the questions on a proposal, and get the proposal again.
 *
 * Nothing is uploaded: the reading `reading_id` names is kept on the server for
 * ten minutes after its last use, and the model is asked a follow-up to the
 * conversation it already had about the bilag. `answers` is every answer given
 * on this bilag so far, not only the newest, so a reading that is gone can be
 * replaced by reading the files again and sending the same list. That is what
 * an `ApiError` with code `reading_not_found` asks for.
 *
 * `forklaring` is the description as it stands, sent only when it is the
 * person's own sentence, as for `interpretDocument`.
 */
export const answerSuggestion = (
  companyId: number,
  readingId: string,
  answers: SuggestionAnswer[],
  forklaring?: string,
  niva?: KiLevel,
): Promise<InvoiceSuggestion> =>
  json<InvoiceSuggestion>(
    `/api/v1/companies/${companyId}/cashflow/forslag/${encodeURIComponent(readingId)}/svar`,
    'POST',
    {
      answers,
      forklaring: forklaring !== undefined && forklaring.trim() !== '' ? forklaring.trim() : null,
      // Left out, the server answers at the level the bilag was first read at.
      niva: niva ?? null,
    },
  );

/** What the streaming reader reports on its way to a proposal. */
export interface InterpretHandlers {
  /** Which files were read, and how much text came out of each. Arrives first. */
  onDocuments?: (documents: DocumentRead[]) => void;
  /**
   * Something worth saying while the user waits: so far only that the bilag is
   * long and the model will take longer over it. At most once, before the
   * description starts.
   */
  onNotice?: (message: string) => void;
  /** The next piece of the description, as the model writes it. */
  onDescription?: (piece: string) => void;
  /**
   * Which way the money went, when the user has said so. It decides the
   * direction and narrows the categories, and the model is told it.
   */
  retning?: Direction;
  /** The KI level chosen beside the description. `free` when left out. */
  niva?: KiLevel;
}

/**
 * The same proposal as `interpretDocument`, reported as it is worked out.
 *
 * Reading a bilag is not a uniform wait: a PDF's text layer is milliseconds,
 * and a photographed receipt is a vision model looking at a page. Nine
 * screenshots take about a minute and a half. Spending that on a spinner and
 * then filling the whole form at once is the worst arrangement of the same
 * time. So the file list arrives as soon as the text does, and the description
 * is typed out as it is written.
 *
 * Resolves with the finished suggestion, which is exactly what the plain route
 * returns; a caller that passes no handlers has simply chosen not to watch.
 * Anything the server can refuse it refuses before the stream opens, so a bad
 * upload is still an `ApiError` with a status rather than a frame.
 */
export const interpretDocumentStreaming = async (
  companyId: number,
  files: File[],
  forklaring: string | undefined,
  handlers: InterpretHandlers = {},
): Promise<InvoiceSuggestion> => {
  const path = `/api/v1/companies/${companyId}/cashflow/forslag/strom`;
  // The same guard the plain path applies, and for the same reason: a request
  // for the wrong company must not be sent, let alone have its answer painted.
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

  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (forklaring !== undefined && forklaring.trim() !== '') {
    form.append('forklaring', forklaring.trim());
  }
  if (handlers.retning !== undefined) form.append('retning', handlers.retning);
  form.append('niva', handlers.niva ?? 'free');

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      ...withLanguageInit({ body: form }),
    });
  } catch {
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }

  if (!response.ok) {
    const text = await response.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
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
    throw new ApiError(0, 'Fikk ikke lest svaret fra serveren.', 'network');
  }

  let suggestion: InvoiceSuggestion | null = null;
  let failure: string | null = null;
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const handle = (frame: string): void => {
    let name = '';
    const data: string[] = [];
    for (const line of frame.split('\n')) {
      if (line.startsWith('event: ')) name = line.slice('event: '.length);
      // Only ever one data line per frame here, but the format allows several
      // and joining them with a newline is what the format says to do.
      else if (line.startsWith('data: ')) data.push(line.slice('data: '.length));
    }
    if (data.length === 0) return;
    let payload: unknown;
    try {
      payload = JSON.parse(data.join('\n'));
    } catch (error) {
      // A frame we cannot read costs nothing. The proposal arrives in the last
      // one, and that is the only frame anything depends on.
      reportClientError('sse_corrupt_frame', error);
      return;
    }
    if (name === 'dokumenter') handlers.onDocuments?.(payload as DocumentRead[]);
    else if (name === 'advarsel') handlers.onNotice?.((payload as { melding: string }).melding);
    else if (name === 'beskrivelse') handlers.onDescription?.((payload as { tekst: string }).tekst);
    else if (name === 'forslag') suggestion = payload as InvoiceSuggestion;
    else if (name === 'feil') failure = (payload as { melding: string }).melding;
  };

  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, '\n');
      // Frames are separated by a blank line; a partial one stays in the buffer.
      let split = buffer.indexOf('\n\n');
      while (split !== -1) {
        handle(buffer.slice(0, split));
        buffer = buffer.slice(split + 2);
        split = buffer.indexOf('\n\n');
      }
      if (done) break;
    }
    if (buffer.trim() !== '') handle(buffer);
  } finally {
    reader.releaseLock();
  }

  if (failure !== null) throw new ApiError(500, failure, 'stream');
  if (suggestion === null) {
    // The stream ended without a proposal: the connection dropped, or the
    // server died mid-answer. Either way there is nothing to fill the form in
    // with, and saying so is better than leaving a half-painted form.
    throw new ApiError(0, 'Lesingen ble avbrutt før forslaget var ferdig.', 'network');
  }
  if (scope !== null) assertCompanyScope(scope, suggestion);
  return suggestion;
};

export const listCashFlow = (companyId: number, limit = 100): Promise<CashFlowEntry[]> =>
  request<CashFlowEntry[]>(`/api/v1/companies/${companyId}/cashflow?limit=${limit}`);

export const getSummary = (companyId: number, financialYear?: number): Promise<Summary> =>
  request<Summary>(
    `/api/v1/companies/${companyId}/cashflow/summary` +
      (financialYear === undefined ? '' : `?financial_year=${financialYear}`),
  );

const queryString = (entries: Record<string, string | boolean | undefined>): string => {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(entries)) {
    if (value === undefined || value === '') continue;
    params.set(key, typeof value === 'boolean' ? String(value) : value);
  }
  const qs = params.toString();
  return qs === '' ? '' : `?${qs}`;
};

/** Resultat og balanse for every financial year, optionally plus a custom period. */
export const getAccounts = (
  companyId: number,
  range?: { fra?: string; til?: string },
): Promise<Accounts> =>
  request<Accounts>(
    `/api/v1/companies/${companyId}/regnskap${queryString({ fra: range?.fra, til: range?.til })}`,
  );

/** Download URL for Resultatregnskap og balanse (PDF or Excel CSV). */
export const accountsExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  range?: { fra?: string; til?: string },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/${format}${queryString({
    fra: range?.fra,
    til: range?.til,
  })}`;

/** Saldobalanse (trial balance) for a date range. */
export const getTrialBalance = (
  companyId: number,
  params?: { fra?: string; til?: string; inkluderNull?: boolean },
): Promise<TrialBalance> =>
  request<TrialBalance>(
    `/api/v1/companies/${companyId}/regnskap/saldobalanse${queryString({
      fra: params?.fra,
      til: params?.til,
      inkluder_null: params?.inkluderNull ? true : undefined,
    })}`,
  );

/** Download URL for Saldobalanse (PDF or Excel CSV). */
export const trialBalanceExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { fra?: string; til?: string; inkluderNull?: boolean },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/saldobalanse/${format}${queryString({
    fra: params?.fra,
    til: params?.til,
    inkluder_null: params?.inkluderNull ? true : undefined,
  })}`;

/** Hovedbok (general ledger specification) for a date range, optionally filtered to one account. */
export const getGeneralLedger = (
  companyId: number,
  params?: { fra?: string; til?: string; konto?: string },
): Promise<GeneralLedger> =>
  request<GeneralLedger>(
    `/api/v1/companies/${companyId}/regnskap/hovedbok${queryString({
      fra: params?.fra,
      til: params?.til,
      konto: params?.konto,
    })}`,
  );

/** Download URL for Hovedbok (PDF or Excel CSV). */
export const generalLedgerExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { fra?: string; til?: string; konto?: string },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/hovedbok/${format}${queryString({
    fra: params?.fra,
    til: params?.til,
    konto: params?.konto,
  })}`;

/** Kunde- eller leverandørspesifikasjon (open items & aging reconciled to 1500/2400). */
export const getSubledger = (
  companyId: number,
  params?: { type?: 'kunde' | 'leverandor'; per?: string; fra?: string; inkluderNull?: boolean },
): Promise<SubledgerReport> =>
  request<SubledgerReport>(
    `/api/v1/companies/${companyId}/regnskap/reskontro${queryString({
      type: params?.type,
      per: params?.per,
      fra: params?.fra,
      inkluder_null: params?.inkluderNull ? true : undefined,
    })}`,
  );

/** Download URL for Kunde- eller leverandørspesifikasjon (PDF or Excel CSV). */
export const subledgerExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { type?: 'kunde' | 'leverandor'; per?: string; fra?: string; inkluderNull?: boolean },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/reskontro/${format}${queryString({
    type: params?.type,
    per: params?.per,
    fra: params?.fra,
    inkluder_null: params?.inkluderNull ? true : undefined,
  })}`;

/** MVA-spesifikasjon (VAT report by SAF-T code with underlying voucher lines). */
export const getVatReport = (
  companyId: number,
  params?: { fra?: string; til?: string },
): Promise<VatReport> =>
  request<VatReport>(
    `/api/v1/companies/${companyId}/regnskap/mva-spesifikasjon${queryString({
      fra: params?.fra,
      til: params?.til,
    })}`,
  );

/** Download URL for MVA-spesifikasjon (PDF or Excel CSV). */
export const vatReportExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { fra?: string; til?: string },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/mva-spesifikasjon/${format}${queryString({
    fra: params?.fra,
    til: params?.til,
  })}`;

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
    party_id?: number | null;
    account_number?: string | null;
    dimension_value_ids?: number[];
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
    party_id?: number | null;
    account_number?: string | null;
    dimension_value_ids?: number[];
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
  missing_bilag_count: number;
  total_in: string;
  total_out: string;
  net: string;
  total_vat: string;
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

export const importCashFlowSpreadsheet = (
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
    `/api/v1/companies/${companyId}/cashflow/import?${qs.toString()}`,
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

export const documentUrl = (companyId: number, attachmentId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/dokument/${attachmentId}`;

const PREVIEWABLE_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/gif',
  'image/heic',
  'image/heif',
]);

/**
 * Fetch a voucher attachment (`application/pdf` or safe raster `image/*`) as a
 * Blob for inline preview inside a page (docs/frontend-conventions.md).
 *
 * Runs the company-wall check first and returns `null` unless the response
 * carries an expected non-scriptable media type (rejects HTML and SVG so an
 * object URL on the site's origin can never run scripts).
 */
export const fetchDocumentBlob = async (
  companyId: number,
  attachmentId: number,
  signal?: AbortSignal,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/dokument/${attachmentId}`;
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
      signal,
    });
    if (!response.ok) return null;
    const rawType = (response.headers.get('Content-Type') ?? '').split(';', 1)[0]?.trim().toLowerCase() ?? '';
    if (rawType !== 'application/pdf' && !PREVIEWABLE_IMAGE_TYPES.has(rawType)) {
      return null;
    }
    return await response.blob();
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    return null;
  }
};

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
export const fetchThumbnail = async (
  companyId: number,
  attachmentId: number,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/dokument/${attachmentId}/miniatyr`;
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
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, { credentials: 'include' });
    return response.ok ? await response.blob() : null;
  } catch {
    return null;
  }
};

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
  /** The longest text `draftFaktura` and `draftFakturaLines` accept. */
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
  order_reference: string | null;
  /** The KID. Null on a draft even when one is coming, since it carries the invoice number. */
  payment_reference: string | null;
  /** Whether issuing assigns that KID from the invoice number. */
  payment_reference_auto: boolean;
  note: string | null;
  reverse_charge: boolean;
  document_discount_percent?: string;
  document_discount_amount?: string;
  language?: InvoiceLanguage;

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
  reverse_charge?: boolean;
  document_discount_percent?: string;
  document_discount_amount?: string;
  language?: InvoiceLanguage;
  lines?: LinePayload[];
}

export interface CreditNotePayload {
  note?: string | null;
  lines?: LinePayload[] | null;
  document_discount_percent?: string | null;
  document_discount_amount?: string | null;
}

export interface LogoStatus {
  has_logo: boolean;
  logo_version?: string | null;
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

/** One line a model proposed, in the same shape `LinePayload` takes back. */
export interface DraftedLine {
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  tax_code: string;
}

export interface LineDraft {
  /**
   * Empty whenever nothing usable came back: no key, no answer, or an answer
   * we could not read. All three are ordinary outcomes, and `warnings` says
   * which one happened.
   */
  lines: DraftedLine[];
  warnings: string[];
  /** The KI level that answered, or null when no model was asked. */
  ki_level?: KiLevel | null;
}

/**
 * How a proposal found the registered customer it names: by organisasjonsnummer,
 * by the whole name, or by part of a name that fits that customer and no other.
 */
export type PartyMatch = 'orgnr' | 'navn' | 'delvis';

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
  lines: DraftedLine[];
  warnings: string[];
  /** The KI level that answered, or null when no model was asked. */
  ki_level?: KiLevel | null;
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
}

export type InvoiceNumberFormat = 'year_sequence' | 'sequential';
export type InvoiceYearSeparator = '-' | '';

/** Company invoice numbering configuration, preview, and § 5-1-3 bounds. */
export interface InvoiceNumberSeries {
  number_format: InvoiceNumberFormat;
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
export const getNextFakturaNumber = (companyId: number, on?: string): Promise<NextNumber> => {
  const query = on ? `?on=${encodeURIComponent(on)}` : '';
  return request<NextNumber>(`/api/v1/companies/${companyId}/faktura/neste-nummer${query}`);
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

/**
 * Turn a sentence about a sale into proposed invoice lines. Stores nothing.
 *
 * The proposal goes into the form, where the user edits it and saves it like
 * any line they typed. See /ki for what the model is and is not asked.
 */
export const draftFakturaLines = (
  companyId: number,
  text: string,
  level: KiLevel = 'free',
): Promise<LineDraft> =>
  json<LineDraft>(`/api/v1/companies/${companyId}/faktura/linjeforslag`, 'POST', { text, level });

/** A proposed buyer, terms and lines for a pasted text. Stores nothing. */
export const draftFaktura = (
  companyId: number,
  text: string,
  level: KiLevel = 'free',
): Promise<FakturaDraft> =>
  json<FakturaDraft>(`/api/v1/companies/${companyId}/faktura/forslag`, 'POST', { text, level });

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
    const contentType = response.headers.get('content-type') ?? '';
    if (!contentType.toLowerCase().startsWith('image/')) return null;
    return await response.blob();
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

export const deleteFakturaLogo = (companyId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/faktura/logo`, {
    method: 'DELETE',
  });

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
 * reversing the payment's voucher (`reverseCashFlow`). Amounts are decimal
 * strings, never JS floats.
 */
export const registerInvoicePayment = (
  companyId: number,
  documentId: number,
  payload: RegisterPaymentPayload,
): Promise<Faktura> =>
  json<Faktura>(`/api/v1/companies/${companyId}/faktura/${documentId}/innbetalinger`, 'POST', payload);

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
    const response = await fetch(`${API_BASE_URL}${path}`, { credentials: 'include' });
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

// --- E-faktura over Peppol -----------------------------------------------------------

/** Monthly Peppol EHF fair-use usage and cap for the current calendar month. */
export interface EhfMonthlyUsage {
  used: number;
  sent: number;
  received: number;
  limit: number | null;
  remaining: number | null;
  resets_at: string;
}

/** Each step on the way to sending and receiving EHF over Peppol. */
export interface PeppolStanding {
  /** This Myntos has an access point at all. */
  available: boolean;
  /** Confirmed through Altinn, which registering needs. */
  company_confirmed: boolean;
  registered: boolean;
  /** Ready to send (true as soon as registered under Ademico). */
  verified: boolean;
  can_send: boolean;
  /** Published in Peppol/ELMA to receive incoming supplier EHFs in Myntos. */
  can_receive: boolean;
  /** Current calendar month's sent + received EHF usage and fair-use limit. */
  monthly_usage?: EhfMonthlyUsage | null;
}

export interface PeppolRegistration extends PeppolStanding {
  /** Kept for API compatibility; null with Ademico. */
  verification_url: string | null;
}

export interface PeppolAvailability {
  available: boolean;
  orgnr: string | null;
  /** Whether `0192:<orgnr>` is already published on Peppol/ELMA to receive EHF, or null if unknown. */
  already_receiving_on_peppol: boolean | null;
}

/** Whether this Myntos has a Peppol access point, and optionally whether `orgnr` already receives EHF. */
export const getPeppolAvailability = (orgnr?: string): Promise<PeppolAvailability> => {
  const query = orgnr ? `?${new URLSearchParams({ orgnr })}` : '';
  return request<PeppolAvailability>(`/api/v1/peppol/status${query}`);
};

export const getPeppol = (companyId: number): Promise<PeppolStanding> =>
  request<PeppolStanding>(`/api/v1/companies/${companyId}/peppol`);

export const registerPeppol = (companyId: number): Promise<PeppolRegistration> =>
  request<PeppolRegistration>(`/api/v1/companies/${companyId}/peppol`, { method: 'POST' });

/** Publish or unpublish the company in Peppol/ELMA to receive incoming EHF invoices. */
export const setPeppolReceiving = (
  companyId: number,
  enabled: boolean,
): Promise<PeppolStanding> =>
  json<PeppolStanding>(`/api/v1/companies/${companyId}/peppol/mottak`, 'PUT', { enabled });

export interface PeppolRecipient {
  orgnr: string;
  /** Registered on Peppol to receive this kind of document. */
  can_receive: boolean;
}

/** Whether a customer can receive an invoice (or credit note) as EHF. Sends nothing. */
export const getPeppolRecipient = (
  companyId: number,
  orgnr: string,
  creditNote = false,
): Promise<PeppolRecipient> =>
  request<PeppolRecipient>(
    `/api/v1/companies/${companyId}/peppol/mottaker?${new URLSearchParams({
      orgnr,
      kreditnota: String(creditNote),
    })}`,
  );

export type IncomingEhfStatus = 'ny' | 'bokfort' | 'avvist';

export interface IncomingEhfLine {
  line_id: string;
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string | null;
  net_amount: string;
  vat_category: string | null;
  vat_percent: string | null;
}

export interface IncomingEhfTaxSubtotal {
  taxable_amount: string;
  tax_amount: string;
  category: string | null;
  percent: string | null;
}

export interface IncomingEhfAttachment {
  index: number;
  doc_id: string | null;
  filename: string;
  content_type: string;
  size_bytes: number;
  description: string | null;
  is_invoice_pdf: boolean;
}

export interface IncomingEhfAllowanceCharge {
  is_charge: boolean;
  amount: string;
  reason: string | null;
  vat_category: string | null;
  vat_percent: string | null;
}

export interface IncomingEhfSummary {
  id: number;
  document_type: 'faktura' | 'kreditnota';
  invoice_number: string;
  issue_date: string | null;
  due_date: string | null;
  currency: string;
  net_amount: string;
  vat_amount: string;
  gross_amount: string;
  seller_name: string;
  seller_orgnr: string | null;
  seller_peppol_id: string;
  payment_reference: string | null;
  seller_bank_account: string | null;
  status: IncomingEhfStatus;
  voucher_id: number | null;
  supplier_invoice_id: number | null;
  has_embedded_pdf: boolean;
  attachment_count: number;
  received_at: string;
  booked_at: string | null;
  dismissed_at: string | null;
  suggested_tax_code: string;
  suggested_party_id: number | null;
}

export interface IncomingEhfDetail extends IncomingEhfSummary {
  buyer_reference: string | null;
  order_reference: string | null;
  note: string | null;
  ehf_sha256: string;
  credited_invoice_number: string | null;
  delivery_date: string | null;
  allowances_charges: IncomingEhfAllowanceCharge[];
  attachments: IncomingEhfAttachment[];
  lines: IncomingEhfLine[];
  tax_subtotals: IncomingEhfTaxSubtotal[];
}

export interface BookIncomingEhfPayload {
  type_code: string;
  occurred_on?: string | null;
  gross_amount?: string | null;
  description?: string | null;
  tax_code?: string | null;
  payment_method?: 'bank' | 'kontant';
  party_id?: number | null;
  create_supplier?: boolean;
  account_number?: string | null;
  dimension_value_ids?: number[];
  as_supplier_invoice?: boolean;
  due_date?: string | null;
  payment_reference?: string | null;
  supplier_bank_account?: string | null;
  exchange_rate?: string | null;
  exchange_rate_date?: string | null;
}

export const listIncomingEhf = (
  companyId: number,
  status?: IncomingEhfStatus,
): Promise<IncomingEhfSummary[]> => {
  const query = status ? `?${new URLSearchParams({ status })}` : '';
  return request<IncomingEhfSummary[]>(`/api/v1/companies/${companyId}/peppol/innkommende${query}`);
};

export const getIncomingEhf = (
  companyId: number,
  incomingId: number,
): Promise<IncomingEhfDetail> =>
  request<IncomingEhfDetail>(`/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}`);

export const incomingEhfXmlUrl = (companyId: number, incomingId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/ehf`;

export const incomingEhfPdfUrl = (companyId: number, incomingId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/pdf`;

export const incomingEhfAttachmentUrl = (
  companyId: number,
  incomingId: number,
  index: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/vedlegg/${index}`;

export const bookIncomingEhf = (
  companyId: number,
  incomingId: number,
  payload: BookIncomingEhfPayload,
): Promise<IncomingEhfDetail> =>
  json<IncomingEhfDetail>(
    `/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/bokfor`,
    'POST',
    payload,
  );

export const dismissIncomingEhf = (
  companyId: number,
  incomingId: number,
): Promise<IncomingEhfDetail> =>
  request<IncomingEhfDetail>(
    `/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/avvis`,
    { method: 'POST' },
  );

export const reopenIncomingEhf = (
  companyId: number,
  incomingId: number,
): Promise<IncomingEhfDetail> =>
  request<IncomingEhfDetail>(
    `/api/v1/companies/${companyId}/peppol/innkommende/${incomingId}/gjenapne`,
    { method: 'POST' },
  );

// --- Mottatt: incoming email invoices (@myntos.no) ---------------------------------

export type SenderPolicy = 'alle_med_varsel' | 'kun_godkjente';
export type MailDocumentStatus = 'ny' | 'bokfort' | 'avvist';
export type SenderTrust = 'egen_bruker' | 'godkjent' | 'ukjent' | 'advarsel';

export interface InboundEmailSettings {
  available: boolean;
  address: string;
  local_part: string;
  domain: string;
  enabled: boolean;
  sender_policy: SenderPolicy;
  allowed_senders: string[];
  member_emails: string[];
}

export interface IncomingMailSummary {
  id: number;
  sender_email: string;
  sender_name: string | null;
  envelope_from: string;
  reply_to: string | null;
  recipient_address: string;
  subject: string;
  spf_result: string | null;
  dkim_result: string | null;
  dmarc_result: string | null;
  sender_trust: SenderTrust;
  security_warnings: string[];
  filename: string;
  content_type: string;
  byte_size: number;
  status: MailDocumentStatus;
  voucher_id: number | null;
  supplier_invoice_id: number | null;
  received_at: string;
  booked_at: string | null;
  dismissed_at: string | null;
}

export interface IncomingMailDetail extends IncomingMailSummary {
  message_id: string;
  attachment_index: number;
  body_excerpt: string | null;
  sha256: string;
}

export interface BookIncomingMailPayload {
  type_code: string;
  occurred_on: string;
  gross_amount: string;
  description?: string | null;
  tax_code?: string | null;
  payment_method?: 'bank' | 'kontant';
  party_id?: number | null;
  account_number?: string | null;
  dimension_value_ids?: number[];
  as_supplier_invoice?: boolean;
  invoice_number?: string | null;
  due_date?: string | null;
  payment_reference?: string | null;
  supplier_bank_account?: string | null;
  is_credit_note?: boolean;
}

export interface IncomingCounts {
  total: number;
  ehf: number;
  epost: number;
}

export const getIncomingCounts = (companyId: number): Promise<IncomingCounts> =>
  request<IncomingCounts>(`/api/v1/companies/${companyId}/mottak/antall`);

export const getInboundEmailSettings = (companyId: number): Promise<InboundEmailSettings> =>
  request<InboundEmailSettings>(`/api/v1/companies/${companyId}/mottak/epost-innstillinger`);

export const updateInboundEmailSettings = (
  companyId: number,
  payload: {
    enabled?: boolean;
    sender_policy?: SenderPolicy;
    allowed_senders?: string[];
  },
): Promise<InboundEmailSettings> =>
  json<InboundEmailSettings>(
    `/api/v1/companies/${companyId}/mottak/epost-innstillinger`,
    'PUT',
    payload,
  );

export const listIncomingMail = (
  companyId: number,
  status?: MailDocumentStatus,
): Promise<IncomingMailSummary[]> => {
  const query = status ? `?${new URLSearchParams({ status })}` : '';
  return request<IncomingMailSummary[]>(`/api/v1/companies/${companyId}/mottak/epost${query}`);
};

export const getIncomingMail = (
  companyId: number,
  mailId: number,
): Promise<IncomingMailDetail> =>
  request<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}`);

export const incomingMailFileUrl = (companyId: number, mailId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/mottak/epost/${mailId}/fil`;

export const fetchIncomingMailBlob = async (
  companyId: number,
  mailId: number,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/mottak/epost/${mailId}/fil`;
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
    const type = (response.headers.get('Content-Type') ?? '').split(';')[0].trim().toLowerCase();
    const shown = VIEWABLE_FILE_TYPES.has(type) ? type : 'application/octet-stream';
    return new Blob([await response.blob()], { type: shown });
  } catch {
    return null;
  }
};

export const bookIncomingMail = (
  companyId: number,
  mailId: number,
  payload: BookIncomingMailPayload,
): Promise<IncomingMailDetail> =>
  json<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}/bokfor`, 'POST', payload);

export const dismissIncomingMail = (
  companyId: number,
  mailId: number,
): Promise<IncomingMailDetail> =>
  request<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}/avvis`, {
    method: 'POST',
  });

export const reopenIncomingMail = (
  companyId: number,
  mailId: number,
): Promise<IncomingMailDetail> =>
  request<IncomingMailDetail>(`/api/v1/companies/${companyId}/mottak/epost/${mailId}/gjenapne`, {
    method: 'POST',
  });

// --- MVA-melding -------------------------------------------------------------------

/** One line of the melding: a code, its side, and what it comes to. */
export interface MvaLine {
  mva_kode: string;
  description: string;
  /** A reverse-charge code appears twice, once on each side. */
  side: 'utgaaende' | 'inngaaende';
  /** Absent on a deduction: Skatteetaten wants only the amount there. */
  grunnlag: string | null;
  sats_percent: string | null;
  merverdiavgift: string;
  spesifikasjon: string | null;
}

export interface MvaBlocker {
  code: string;
  message: string;
}

/** One finding from Skatteetaten's validation, in their words. */
export interface MvaFinding {
  sti: string;
  melding: string;
  alvorlighet: string | null;
  kode: string | null;
  mva_kode: string | null;
  detaljer: string | null;
}

/**
 * `annet_program` is not a filing: the person recorded that another program
 * filed the termin. `opphevet` is such a statement taken back.
 */
export type MvaFilingStatus =
  | 'validert'
  | 'avvist'
  | 'sendt'
  | 'mottatt'
  | 'feilet'
  | 'annet_program'
  | 'opphevet';

export interface MvaDocument {
  data_type: string;
  filename: string;
  content_type: string;
  byte_size: number;
}

/** A melding as it was checked, and what happened to it after. */
export interface MvaFiling {
  id: number;
  company_id: number;
  year: number;
  termin: number;
  period_label: string;
  status: MvaFilingStatus;
  fastsatt_merverdiavgift: string;
  lines: MvaLine[];
  merknad: string | null;
  validation_status: string;
  /** Skatteetaten would refuse it, or the answer could not be read. */
  validation_blocks: boolean;
  findings: MvaFinding[];
  validated_at: string;
  submitted_at: string | null;
  submitted_by_name: string | null;
  altinn_instance_id: string | null;
  feedback_received_at: string | null;
  error: string | null;
  payment_kid: string | null;
  payment_amount: string | null;
  payment_due: string | null;
  payment_account: string | null;
  settlement_voucher_id: number | null;
  /**
   * What the books have not yet paid of this melding (negative: a refund still
   * to come in; `0.00` once settled), and the voucher that settled it, both
   * recognised by amounts on 2740. After a correction `unpaid` is the
   * difference. Both null on a melding not filed, or replaced by a correction.
   */
  unpaid: string | null;
  paid_by: MvaPayment | null;
  documents: MvaDocument[];
  /** On the period page: whether the ledger still says what this filing says. */
  matches_ledger: boolean | null;
  /** Which melding: `alminnelig` or `primaernaering`. */
  category: string;
  /** Set on a termin recorded as filed from another program. */
  elsewhere: MvaElsewhere | null;
}

/** The voucher in the books that paid a filed melding. */
export interface MvaPayment {
  voucher_id: number;
  voucher_no: string;
  date: string;
}

/** «Sendt fra et annet program»: the person's statement, not a filing. */
export interface MvaElsewhere {
  filed_on: string;
  /** What the other program filed, when the person said. */
  amount: string | null;
  voucher_id: number | null;
  withdrawn_at: string | null;
  /** Myntos's figure minus `amount`. */
  difference: string | null;
  /** Within a krone: some programs round the settlement to whole kroner. */
  agrees: boolean | null;
}

/** An imported settlement voucher that looks like the old program filed the termin. */
export interface MvaElsewhereProposal {
  voucher_id: number;
  voucher_no: string;
  date: string;
  description: string;
  output_vat: string;
  input_vat: string;
  amount: string;
  /** Output and input exactly Myntos's. */
  matches: boolean;
}

export interface MvaPeriodRow {
  year: number;
  termin: number;
  label: string;
  name: string;
  start: string;
  end: string;
  deadline: string;
  is_over: boolean;
  fastsatt_merverdiavgift: string;
  line_count: number;
  status: MvaFilingStatus | null;
  filed_fastsatt: string | null;
  /** Filed, and the ledger for the period has moved since. */
  changed_since_filed: boolean;
  /** The melding last filed from Myntos, and the voucher that paid it. */
  filed_id: number | null;
  unpaid: string | null;
  paid_by: MvaPayment | null;
  /** Past the deadline with nothing filed or recorded as filed elsewhere. */
  is_overdue: boolean;
  filed_elsewhere: boolean;
  filed_elsewhere_amount: string | null;
  elsewhere_difference: string | null;
  elsewhere_proposal: MvaElsewhereProposal | null;
}

export interface MvaChoice {
  value: string;
  label: string;
}

/** The second melding of a company that files two (a farm with other business). */
export interface MvaSecondMelding {
  category: string;
  label: string;
  period_type: string;
  valid_from: string;
  accounts: { account_number: string; name: string }[];
}

export interface MvaSettings {
  period_type: string;
  category: string;
  period_types: MvaChoice[];
  categories: MvaChoice[];
  second: MvaSecondMelding | null;
}

/** One of the company's meldinger. Almost every company has one. */
export interface MvaNaering {
  category: string;
  label: string;
  period_type: string;
  is_main: boolean;
  valid_from: string | null;
}

export interface MvaOverview {
  company_id: number;
  year: number;
  vat_registered: boolean;
  settings: MvaSettings;
  /** Which melding `periods` are for. */
  naering: string;
  naeringer: MvaNaering[];
  periods: MvaPeriodRow[];
  register_lookup_available?: boolean;
  status_lookup_available?: boolean;
}

export interface MvaPeriod {
  company_id: number;
  year: number;
  termin: number;
  label: string;
  name: string;
  start: string;
  end: string;
  deadline: string;
  category: string;
  orgnr: string | null;
  lines: MvaLine[];
  output_vat: string;
  input_vat: string;
  fastsatt_merverdiavgift: string;
  reconciliation: { output_account: string; input_account: string; difference: string };
  /** What the backend says stands in the way. The page shows these, not its own. */
  blockers: MvaBlocker[];
  /** False when this installation cannot check or file; offer the XML instead. */
  submission_available: boolean;
  changed_since_filed: boolean;
  is_overdue: boolean;
  /** The standing «Sendt fra et annet program» statement, if any. */
  filed_elsewhere: MvaFiling | null;
  elsewhere_proposal: MvaElsewhereProposal | null;
  filings: MvaFiling[];
}

export type MvaReconciliationSeverity = 'advarsel' | 'info';

export interface MvaReconciliationFinding {
  kode: string;
  alvor: MvaReconciliationSeverity;
  tittel: string;
  forklaring: string;
  belop: string | null;
  referanse: string | null;
}

export interface MvaReconciliationCheck {
  company_id: number;
  year: number;
  termin: number;
  label: string;
  naering: string;
  utgaaende_konto: string;
  utgaaende_melding: string;
  inngaaende_konto: string;
  inngaaende_melding: string;
  differanse: string;
  oppgjorskonto_saldo: string;
  sammenlignet_med_terminer: number;
  funn: MvaReconciliationFinding[];
}

/** `&naering=…` for the second melding; nothing for the main one. */
const naeringQuery = (naering?: string | null): string =>
  naering ? `&naering=${encodeURIComponent(naering)}` : '';

export const getMvaOverview = (
  companyId: number,
  year: number,
  naering?: string | null,
): Promise<MvaOverview> =>
  request<MvaOverview>(`/api/v1/companies/${companyId}/mva?aar=${year}${naeringQuery(naering)}`);

export const getMvaReconciliation = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): Promise<MvaReconciliationCheck> =>
  request<MvaReconciliationCheck>(
    `/api/v1/companies/${companyId}/mva/avstemming?aar=${year}&termin=${termin}${naeringQuery(naering)}`,
  );

/** What a row of `/frister/` is about. */
export type FristKind =
  | 'mva_melding'
  | 'a_melding'
  | 'sammenstillingsoppgave'
  | 'skattemelding'
  | 'arsregnskap'
  | 'aksjonaerregisteroppgave'
  | 'forskuddsskatt'
  | 'annen_skattefrist';

/** One deadline with Skatteetaten, Brønnøysund, or employees. */
export interface Frist {
  kind: FristKind;
  label: string;
  deadline: string;
  /** The year the duty is about (income year or VAT term's year), not the deadline's year. */
  year: number;
  recipient: 'skatteetaten' | 'bronnoysund' | 'ansatte';
  files_from_myntos: boolean;
  /** True met, false known not met, null not known to Myntos. Null is never «missed». */
  done: boolean | null;
  done_by: 'myntos' | 'annet_program' | 'regnskapsregisteret' | 'skatteetaten' | null;
  is_overdue: boolean;
  note: string | null;
  termin: number | null;
  naering: string | null;
  /** Where the date came from: statutory calculation or Skatteetaten's Frister API. */
  kilde: 'beregnet' | 'skatteetaten';
  /** Original statutory date when moved off a weekend/holiday or extended by Skatteetaten. */
  opprinnelig_frist: string | null;
  /** Norwegian name of the weekend day or public holiday that shifted `opprinnelig_frist`. */
  flyttet_grunn: string | null;
}

export interface Frister {
  company_id: number;
  /** Today in Norway, by the backend's clock: what `is_overdue` was decided against. */
  today: string;
  until: string;
  organisation_form: string | null;
  /** False: only the VAT terms are listed, because the form's yearly deadlines are not known. */
  covers_yearly: boolean;
  vat_registered: boolean;
  register_checked_at: string | null;
  wound_up_on: string | null;
  skatteetaten_status:
    | 'ikke_hentet'
    | 'hentet'
    | 'ikke_konfigurert'
    | 'mangler_systembruker'
    | 'utilgjengelig';
  skatteetaten_melding: string | null;
  skatteetaten_systembruker_klar: boolean;
  frister: Frist[];
}

export const getFrister = (
  companyId: number,
  options?: { fraSkatteetaten?: boolean },
): Promise<Frister> =>
  request<Frister>(
    `/api/v1/companies/${companyId}/frister${options?.fraSkatteetaten ? '?fra_skatteetaten=true' : ''}`,
  );

export const getMvaPeriod = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): Promise<MvaPeriod> =>
  request<MvaPeriod>(
    `/api/v1/companies/${companyId}/mva/termin?aar=${year}&termin=${termin}${naeringQuery(naering)}`,
  );

/** Set up or change the second melding. `accounts` replaces the list. */
export const setSecondMvaMelding = (
  companyId: number,
  payload: { period_type: string; valid_from: string; accounts: string[] },
): Promise<MvaSettings> =>
  json<MvaSettings>(`/api/v1/companies/${companyId}/mva/andre-melding`, 'PUT', payload);

/** Back to one melding; refused once the second has anything filed. */
export const removeSecondMvaMelding = (companyId: number): Promise<MvaSettings> =>
  request<MvaSettings>(`/api/v1/companies/${companyId}/mva/andre-melding`, { method: 'DELETE' });

/** Record that another program filed the termin. Sends nothing to Skatteetaten. */
export const markMvaFiledElsewhere = (
  companyId: number,
  payload: {
    aar: number;
    termin: number;
    naering?: string | null;
    filed_on: string;
    amount?: string | null;
    voucher_id?: number | null;
  },
): Promise<MvaFiling> =>
  json<MvaFiling>(`/api/v1/companies/${companyId}/mva/termin/annet-program`, 'POST', payload);

/** Take a «Sendt fra et annet program» statement back. */
export const withdrawMvaFiledElsewhere = (companyId: number, filingId: number): Promise<MvaFiling> =>
  request<MvaFiling>(`/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/angre`, {
    method: 'POST',
  });

export const updateMvaSettings = (
  companyId: number,
  payload: { period_type?: string; category?: string },
): Promise<MvaSettings> =>
  json<MvaSettings>(`/api/v1/companies/${companyId}/mva/innstillinger`, 'PATCH', payload);

/**
 * Send the melding to Skatteetaten's validation. Files nothing.
 *
 * Needs the ID-porten login; rejects with 409 when there is none.
 */
export const checkMvaPeriod = (
  companyId: number,
  year: number,
  termin: number,
  merknad: string | null,
  naering?: string | null,
): Promise<MvaFiling> =>
  json<MvaFiling>(`/api/v1/companies/${companyId}/mva/termin/kontroll`, 'POST', {
    aar: year,
    termin,
    merknad,
    naering: naering || null,
  });

/**
 * Irreversible: files the checked melding with Skatteetaten through Altinn.
 *
 * `fastsatt` is the figure the person confirmed. The backend refuses unless it
 * is exactly the checked one, and refuses (`melding_changed`) if the ledger has
 * moved since the check.
 */
export const submitMvaFiling = (
  companyId: number,
  filingId: number,
  fastsatt: string,
): Promise<MvaFiling> =>
  json<MvaFiling>(`/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/send`, 'POST', {
    fastsatt_merverdiavgift: fastsatt,
    bekreftet: true,
  });

/** Fetch the receipt and payment information that arrived after filing. */
export const fetchMvaFeedback = (companyId: number, filingId: number): Promise<MvaFiling> =>
  request<MvaFiling>(`/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/tilbakemelding`, {
    method: 'POST',
  });

export const mvaPeriodXmlUrl = (
  companyId: number,
  year: number,
  termin: number,
  naering?: string | null,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/mva/termin/xml?aar=${year}&termin=${termin}${naeringQuery(naering)}`;

export const mvaFiledXmlUrl = (companyId: number, filingId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/melding.xml`;

/** One filing, with `unpaid` and `paid_by` answered. 404 `filing_not_found` for another company's. */
export const getMvaFiling = (companyId: number, filingId: number): Promise<MvaFiling> =>
  request<MvaFiling>(`/api/v1/companies/${companyId}/mva/innsendinger/${filingId}`);

export const mvaDocumentUrl = (companyId: number, filingId: number, dataType: string): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/dokument?type=${encodeURIComponent(dataType)}`;

export const downloadMvaDocument = (
  companyId: number,
  filingId: number,
  dataType: string,
): Promise<Blob> =>
  requestBlob(
    `/api/v1/companies/${companyId}/mva/innsendinger/${filingId}/dokument?type=${encodeURIComponent(dataType)}`,
  );

export interface MvaRegisterStatus {
  company_id: number;
  orgnr: string | null;
  kilde: 'skatteetaten' | 'lokal';
  oppslag_status: 'hentet' | 'ikke_konfigurert' | 'utilgjengelig';
  melding: string | null;
  registered: boolean;
  register_status: string;
  registration_date: string | null;
  deregistration_date: string | null;
  category: string | null;
  categories: string[];
  period_type: string | null;
  fetched_at: string | null;
}

export interface MvaTermSubmissionStatus {
  year: number;
  termin: number | null;
  period_name: string | null;
  category: string | null;
  status: string;
  submitted_at: string | null;
  deadline: string | null;
  reference: string | null;
}

export interface MvaSubmissionStatus {
  company_id: number;
  orgnr: string | null;
  year: number;
  kilde: 'skatteetaten' | 'lokal';
  oppslag_status: 'hentet' | 'ikke_konfigurert' | 'utilgjengelig';
  melding: string | null;
  terms: MvaTermSubmissionStatus[];
  fetched_at: string | null;
}

/** Query Skatteetaten's mvaregisteravgiftssubjekt API (or local fallback when unconfigured). */
export const getMvaRegisterStatus = (companyId: number): Promise<MvaRegisterStatus> =>
  request<MvaRegisterStatus>(`/api/v1/companies/${companyId}/mva/registerstatus`);

/** Query Skatteetaten's mvameldinginnsendingstatus API for a year (or local fallback). */
export const getMvaSubmissionStatus = (
  companyId: number,
  year?: number,
): Promise<MvaSubmissionStatus> =>
  request<MvaSubmissionStatus>(
    `/api/v1/companies/${companyId}/mva/innsendingsstatus${year === undefined ? '' : `?year=${year}`}`,
  );

// --- Skattemelding ---------------------------------------------------------------
//
// An aksjeselskap's or enkeltpersonforetak's skattemelding and næringsspesifikasjon
// for one income year, built from a closed year's books. Checked with Skatteetaten
// on the person's ID-porten login, then sent, as the MVA-melding is. See
// backend/src/myntos/api/v1/skattemelding.py.

/** `feil` stops the check; `merknad` is for reading. */
export interface SkattemeldingFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

export interface SkattemeldingCodeOption {
  code: string;
  name: string;
}

export interface SkattemeldingSkjermingsgrunnlag {
  type: string;
  name: string;
  opening: string;
  closing: string;
  average: string;
  is_debt: boolean;
}

export interface SkattemeldingPersoninntekt {
  skjermingsgrunnlag: SkattemeldingSkjermingsgrunnlag[];
  sum_foer_gjeld: string;
  sum_etter_gjeld: string;
  skjermingsrente: string;
  skjermingsfradrag: string;
  kapitalinntekt: string;
  kapitalkostnad: string;
  rentekostnad_foretaksgjeld: string;
  antall_maaneder: number;
  andel_innehaver: string;
  beregnet_personinntekt: string;
  tilordnet_innehaver: string;
}

export type SkattemeldingInnsendingstype = 'ikkeKomplett' | 'komplett';

export interface SkattemeldingPost {
  category: string;
  code: string;
  name: string;
  /** As sent: the books' own side, turned round where Skatteetaten subtracts. */
  amount: string;
  subtracted: boolean;
  accounts: string[];
}

export interface SkattemeldingSaldo {
  key: string;
  saldogruppe: string;
  label: string;
  opening: string;
  additions: string;
  grants: string;
  disposals: string;
  basis: string;
  depreciation: string;
  income: string;
  closing: string;
  /** What is sent: the depreciation as a percentage of the basis. */
  rate_percent: string;
}

export interface SkattemeldingDifference {
  type: string;
  name: string;
  amount: string;
  /** Added to the result (tillegg), or taken from it. */
  adds: boolean;
}

export type SkattemeldingStatus =
  | 'validert'
  | 'avvist'
  | 'sendt'
  | 'hos_revisor'
  | 'mottatt'
  | 'feilet';

export interface SkattemeldingAvvik {
  stage: string;
  type: string;
  path: string | null;
  received: string | null;
  computed: string | null;
}

export interface SkattemeldingVeiledning {
  type: string;
  text: string | null;
  strategy: string | null;
  path: string | null;
  /** `faktiskFeil`: what stops it. The rest is advice. */
  is_error: boolean;
}

export interface SkattemeldingFiling {
  id: number;
  company_id: number;
  year: number;
  status: SkattemeldingStatus;
  validation_status: string;
  validated_at: string;
  aarsresultat: string;
  skattemessig_resultat: string;
  /** What Skatteetaten computed, in whole kroner. */
  beregnet_skatt: string | null;
  has_auditor: boolean;
  ytelser_til_aksjonaerer: boolean;
  /** Filed early, because the company was wound up in the year. */
  forhaandsfastsetting?: boolean;
  /** What the person stated the shareholders were paid, in whole kroner. */
  likvidasjonsvederlag?: number | null;
  /** `komplett` or (ENK hand-off default) `ikkeKomplett`. */
  innsendingstype?: SkattemeldingInnsendingstype;
  /** Link to skatteetaten.no where an ENK owner finishes personal items. */
  skatteetaten_portal_url?: string | null;
  naeringstype?: string | null;
  kommunenummer?: string | null;
  naeringsbeskrivelse?: string | null;
  antall_maaneder?: number | null;
  andel_innehaver?: string | null;
  findings: SkattemeldingFinding[];
  avvik: SkattemeldingAvvik[];
  veiledninger: SkattemeldingVeiledning[];
  reasons: string[];
  /** On the year: whether the books still build what was checked. */
  matches_books: boolean | null;
  altinn_instance_id: string | null;
  /** Skatteetaten's own view of the instance, where a revisor confirms. */
  viewer_url: string | null;
  submitted_at: string | null;
  submitted_by_name: string | null;
  outcome: string | null;
  outcome_text: string | null;
  feedback_received_at: string | null;
  error: string | null;
  documents: { data_type: string; filename: string; content_type: string; byte_size: number }[];
}

export interface LandbrukSkattekortSummary {
  saved: boolean;
  driftsenhet: string;
  kommunenummer: string | null;
  jordbrukskonto_aktiv: boolean;
  jordbruk_utgaaende_saldo: string;
  jordbruk_skattemessig_effekt: string;
  toemmerkonto_aktiv: boolean;
  toemmer_utgaaende_saldo: string;
  toemmer_skattemessig_effekt: string;
  jordbruksfradrag_vilkaar_oppfylt: boolean;
  jordbruksfradrag_totalt: string;
  jordbruksfradrag_innehaver: string;
  jordbruksfradrag_ektefelle: string;
  ektefelle_andel_prosent: string;
}

export interface SkattemeldingLinearAsset {
  key: string;
  label: string;
  acquired_on: string | null;
  disposed_on: string | null;
  opening: string;
  additions: string;
  cost: string;
  useful_life_years: number | null;
  grants: string;
  disposals: string;
  basis: string;
  depreciation: string;
  closing: string;
}

export interface SkattemeldingNonDepreciableAsset {
  key: string;
  label: string;
  acquired_on: string | null;
  disposed_on: string | null;
  opening: string;
  additions: string;
  grants: string;
  disposals: string;
  basis: string;
  closing: string;
}

export interface SkattemeldingAttachment {
  id: number;
  company_id: number;
  year: number;
  bilag_attachment_id: number | null;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
  created_at: string;
}

export interface SkattemeldingAttachmentList {
  company_id: number;
  year: number;
  attachments: SkattemeldingAttachment[];
}

export interface SkattemeldingFormueValuationSummary {
  id: number;
  tax_year: number;
  asset_kind: string;
  label: string;
  kommune_nr: string | null;
  gnr_bnr: string | null;
  book_value: string;
  formue_value: string;
}

export interface SkattemeldingFritaksmetodenSummary {
  exempt_dividends: string;
  taxable_three_percent: string;
  exempt_realized_gain: string;
  non_deductible_realized_loss: string;
  security_count: number;
}

export interface SkattemeldingValidationJob {
  company_id: number;
  year: number;
  job_id: string;
  status: 'pending' | 'running' | 'completed' | 'failed';
  payload_bytes: number;
  poll_url: string;
  filing: SkattemeldingFiling | null;
  error: string | null;
}

export type SkattemeldingCheckResult = SkattemeldingFiling | SkattemeldingValidationJob;

export function isSkattemeldingValidationJob(
  result: SkattemeldingCheckResult,
): result is SkattemeldingValidationJob {
  return 'job_id' in result && typeof result.job_id === 'string';
}

export interface SkattemeldingTempDiffOption {
  code: string;
  name: string;
  tilleggskategori: string | null;
  adds: boolean;
}

export interface SkattemeldingTemporaryDifference {
  type: string;
  name: string;
  tilleggskategori: string | null;
  adds: boolean;
  regnskapsmessig: string | null;
  skattemessig: string | null;
  regnskapsmessig_forrige: string | null;
  skattemessig_forrige: string | null;
  beskrivelse: string | null;
  forskjell: string;
  forskjell_forrige: string;
  endring: string;
}

export interface SaveSkattemeldingPriorPayload {
  aar: number;
  fremfoert_underskudd?: string | null;
  inngaaende_egenkapital_overstyring?: string | null;
  midlertidige_forskjeller?: {
    type: string;
    regnskapsmessig?: string | null;
    skattemessig?: string | null;
    regnskapsmessig_forrige?: string | null;
    skattemessig_forrige?: string | null;
    beskrivelse?: string | null;
  }[];
}

export interface SkattemeldingPriorImportResult {
  source: string;
  source_year: number | null;
  saldi_imported: number;
  temp_diffs_imported: number;
  fremfoert_underskudd: string | null;
  inngaaende_egenkapital: string | null;
  notes: string[];
  overview: SkattemeldingYear;
}

export interface SkattemeldingYear {
  company_id: number;
  year: number;
  supported_years: number[];
  organisation_form: string | null;
  year_closed: boolean;
  /** The year's last day: 31 December, or a wound-up company's last day. */
  last_day: string;
  is_over: boolean;
  /**
   * The wound-up company's last year, filed early as a forhåndsfastsetting,
   * with the payout to the shareholders the books suggest.
   */
  forhaandsfastsetting: boolean;
  likvidasjonsvederlag_forslag: string | null;
  /** The register has deleted the company and no longer lists its roles. */
  revisor_unknown: boolean;
  submission_available: boolean;
  regnskapsplikt: string;
  rules: string | null;
  /** null: Myntos has no answer from Enhetsregisteret for the company. */
  has_auditor: boolean | null;
  auditor_name: string | null;
  posts: SkattemeldingPost[];
  saldi: SkattemeldingSaldo[];
  permanent_differences: SkattemeldingDifference[];
  equity_opening: string;
  equity_changes: SkattemeldingDifference[];
  equity_closing: string;
  aarsresultat: string;
  tillegg: string;
  fradrag: string;
  skattemessig_resultat: string;
  /** Whole kroner. */
  formue: { with_discount: number; without_discount: number; debt: number };
  findings: SkattemeldingFinding[];
  blocked: boolean;
  /** Newest first. */
  filings: SkattemeldingFiling[];
  /** True for an enkeltpersonforetak (ENK). */
  er_enk?: boolean;
  naeringstype_forslag?: string | null;
  naeringstyper?: SkattemeldingCodeOption[];
  kommunenummer_forslag?: string | null;
  naeringsbeskrivelse_forslag?: string | null;
  antall_maaneder_forslag?: number | null;
  andel_innehaver_forslag?: string | null;
  personinntekt?: SkattemeldingPersoninntekt | null;
  landbruk_skattekort?: LandbrukSkattekortSummary | null;
  linear_assets?: SkattemeldingLinearAsset[];
  non_depreciable_assets?: SkattemeldingNonDepreciableAsset[];
  attachments?: SkattemeldingAttachment[];
  formue_valuations?: SkattemeldingFormueValuationSummary[];
  fritaksmetoden?: SkattemeldingFritaksmetodenSummary | null;
  async_threshold_bytes?: number;
  fremfoert_underskudd?: string | null;
  midlertidige_forskjeller?: SkattemeldingTemporaryDifference[];
  midlertidig_forskjell_endring?: string;
  inngaaende_egenkapital_overstyring?: string | null;
  midlertidig_forskjellstyper?: SkattemeldingTempDiffOption[];
  prior_import_source?: Record<string, unknown>;
}

/** The year as the books have it now, or last year when `year` is left out. */
export const getSkattemeldingYear = (companyId: number, year?: number): Promise<SkattemeldingYear> =>
  request<SkattemeldingYear>(
    `/api/v1/companies/${companyId}/skattemelding${year === undefined ? '' : `?aar=${year}`}`,
  );

/** Save prior-year carry-forward values (fremførbart underskudd, midlertidige forskjeller, IB EK). */
export const saveSkattemeldingPriorValues = (
  companyId: number,
  payload: SaveSkattemeldingPriorPayload,
): Promise<SkattemeldingYear> =>
  json<SkattemeldingYear>(`/api/v1/companies/${companyId}/skattemelding/fjoraret`, 'PUT', payload);

/** Import prior-year skattemelding / næringsspesifikasjon XML or ZIP files. */
export const importSkattemeldingPriorFiles = (
  companyId: number,
  year: number,
  files: readonly File[],
): Promise<SkattemeldingPriorImportResult> => {
  const form = new FormData();
  form.append('aar', String(year));
  for (const file of files) form.append('files', file);
  return request<SkattemeldingPriorImportResult>(
    `/api/v1/companies/${companyId}/skattemelding/importer-fjoraret`,
    { method: 'POST', body: form },
  );
};

/** Fetch last year's assessed skattemelding from Skatteetaten (requires ID-porten login). */
export const fetchSkattemeldingPriorFromSkatteetaten = (
  companyId: number,
  year: number,
): Promise<SkattemeldingPriorImportResult> =>
  json<SkattemeldingPriorImportResult>(
    `/api/v1/companies/${companyId}/skattemelding/hent-fjoraret`,
    'POST',
    { aar: year },
  );

/** What only the person can say about a wound-up or deleted company. */
export interface FinalYearAnswers {
  /** The last year only (`forhaandsfastsetting`): paid to the shareholders in all, whole kroner. */
  likvidasjonsvederlag?: number;
  /** Only for a company the register has deleted (`revisor_unknown`). */
  revisor?: boolean;
}

/** What the ENK owner confirms before checking with Skatteetaten. */
export interface EnkCheckAnswers {
  naeringstype: string;
  kommunenummer?: string;
  naeringsbeskrivelse?: string;
  innsendingstype: SkattemeldingInnsendingstype;
  antall_maaneder: number;
  andel_innehaver: string;
  revisor?: boolean;
}

/**
 * Have Skatteetaten check the year for an aksjeselskap. Files nothing.
 *
 * Needs the ID-porten login; rejects with 409 when there is none, and with
 * `skattemelding_not_ready` while the year's review has a feil. For a
 * wound-up company's last year it also needs `finalYear`, and may reject
 * with `skattemelding_not_available` while Skatteetaten prepares the melding.
 */
export const checkSkattemelding = (
  companyId: number,
  year: number,
  ytelserTilAksjonaerer: boolean,
  finalYear?: FinalYearAnswers,
): Promise<SkattemeldingCheckResult> =>
  json<SkattemeldingCheckResult>(`/api/v1/companies/${companyId}/skattemelding/kontroll`, 'POST', {
    aar: year,
    ytelser_til_aksjonaerer: ytelserTilAksjonaerer,
    ...(finalYear ?? {}),
  });

/**
 * Have Skatteetaten check the year for an enkeltpersonforetak (ENK). Files nothing.
 *
 * Uses the logged-in owner's fødselsnummer from ID-porten and preserves all
 * personal items in their fetched skattemelding.
 */
export const checkEnkSkattemelding = (
  companyId: number,
  year: number,
  answers: EnkCheckAnswers,
): Promise<SkattemeldingCheckResult> =>
  json<SkattemeldingCheckResult>(`/api/v1/companies/${companyId}/skattemelding/kontroll`, 'POST', {
    aar: year,
    ...answers,
  });

/** Poll an asynchronous (>10 MB) Skatteetaten validation job until completion. */
export const pollSkattemeldingValidationJob = (
  companyId: number,
  year: number,
  jobId: string,
): Promise<SkattemeldingValidationJob> =>
  request<SkattemeldingValidationJob>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/validering-jobb/${encodeURIComponent(jobId)}`,
  );

/** List queued PDF attachments (skattemelding-vedlegg) for a tax year. */
export const listSkattemeldingAttachments = (
  companyId: number,
  year: number,
): Promise<SkattemeldingAttachmentList> =>
  request<SkattemeldingAttachmentList>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/vedlegg`,
  );

/** Upload a PDF attachment to be included with the year's skattemelding submission. */
export const uploadSkattemeldingAttachment = (
  companyId: number,
  year: number,
  file: File,
): Promise<SkattemeldingAttachment> => {
  const form = new FormData();
  form.append('file', file);
  return request<SkattemeldingAttachment>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/vedlegg`,
    { method: 'POST', body: form },
  );
};

/** Remove a queued PDF attachment from a tax year. */
export const deleteSkattemeldingAttachment = (
  companyId: number,
  year: number,
  attachmentId: number,
): Promise<void> =>
  request<void>(
    `/api/v1/companies/${companyId}/skattemelding/${year}/vedlegg/${attachmentId}`,
    { method: 'DELETE' },
  );

/**
 * Irreversible: files the checked skattemelding through Altinn.
 *
 * `skattemessigResultat` is the figure the person confirmed. The backend
 * refuses unless it is exactly the checked one, and refuses
 * (`skattemelding_changed`) if the books have moved since the check.
 */
export const submitSkattemelding = (
  companyId: number,
  filingId: number,
  skattemessigResultat: string,
): Promise<SkattemeldingFiling> =>
  json<SkattemeldingFiling>(
    `/api/v1/companies/${companyId}/skattemelding/innsendinger/${filingId}/send`,
    'POST',
    { skattemessig_resultat: skattemessigResultat, bekreftet: true },
  );

/** Fetch Skatteetaten's answer once it has processed the melding. */
export const fetchSkattemeldingAnswer = (
  companyId: number,
  filingId: number,
): Promise<SkattemeldingFiling> =>
  request<SkattemeldingFiling>(
    `/api/v1/companies/${companyId}/skattemelding/innsendinger/${filingId}/tilbakemelding`,
    { method: 'POST' },
  );

/** `naeringsspesifikasjon`, `skattemelding`, `forespoersel`, `validering`, or a stored document's type. */
export const skattemeldingDocumentUrl = (companyId: number, filingId: number, type: string): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/skattemelding/innsendinger/${filingId}/dokument?type=${encodeURIComponent(type)}`;

// --- SAF-T ----------------------------------------------------------------------

export type SaftVersion = '1.30' | '1.40';

/**
 * One thing the cross-reference check found. `feil` stops the download: the file
 * would pass Altinn's schema check and fail at the auditor. `merknad` is worth
 * reading and may well be right.
 */
export interface SaftFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

/** What the backend's check says about one financial year, before any file exists. */
export interface SaftCheck {
  company_id: number;
  year: number;
  /** The version the file will be written in. */
  version: SaftVersion;
  /** Every version the year may be written in; one from 2027. */
  versions: SaftVersion[];
  exportable: boolean;
  number_of_entries: number;
  total_debit: string;
  total_credit: string;
  findings: SaftFinding[];
}

const saftQuery = (year: number, version: SaftVersion | null): string =>
  `aar=${year}` + (version === null ? '' : `&versjon=${encodeURIComponent(version)}`);

export const checkSaft = (
  companyId: number,
  year: number,
  version: SaftVersion | null = null,
): Promise<SaftCheck> =>
  request<SaftCheck>(`/api/v1/companies/${companyId}/saft/kontroll?${saftQuery(year, version)}`);

/**
 * The file itself, as a link: the browser downloads it with the session cookie.
 * The backend refuses (422, `saft_not_exportable`) whenever the check above has a
 * `feil`, so offer the link only when `exportable` is true.
 */
export const saftFileUrl = (companyId: number, year: number, version: SaftVersion | null = null): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/saft/fil?${saftQuery(year, version)}`;

/**
 * Complete repatriation ZIP (SAF-T and Excel workbook per year, bilag, issued
 * invoices, bank statements, statutory filings, imported documents, and a
 * SHA-256 README).
 */
export const fullExportUrl = (companyId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/eksport/komplett`;

/**
 * Portable non-SAF-T Regnskapsdump ZIP (all vouchers, bilag PDFs/images,
 * invoice PDFs/EHF, CSV reports, and machine-readable JSON) readable directly
 * by Kronel («Flytt fra Myntos») and Myntos («Importer Myntos-dump»).
 */
export const dumpExportUrl = (companyId: number, year?: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/eksport/dump${year === undefined ? '' : `?aar=${year}`}`;

/**
 * Single-workbook Excel (.xlsx) export of one financial year (Oversikt,
 * Saldobalanse, Resultatregnskap, Balanse, Hovedbok, Kunder, Leverandoerer).
 */
export const excelExportUrl = (companyId: number, year?: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/eksport/excel${year === undefined ? '' : `?year=${year}`}`;

/**
 * Ready-to-send bokføringsforskriften § 7-5 EEA storage notification letter
 * addressed to Skatteetaten, as printable PDF or plain text.
 */
export const section75Url = (companyId: number, format: 'pdf' | 'txt' = 'pdf'): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/eksport/paragraf-7-5?format=${format}`;

// --- Bank -----------------------------------------------------------------------
//
// camt.053 import and reconciliation. Matching only ever links a bank line to a
// voucher; posting from a line goes through the register's own path. Nothing
// here can change a posted voucher.

export interface BankStatement {
  id: number;
  company_id: number;
  bank_account_id: number;
  account: string;
  account_label: string | null;
  statement_ref: string;
  from_date: string;
  to_date: string;
  /** Signed: a balance is a position, and an overdrawn account is negative. */
  opening_balance: string;
  closing_balance: string;
  lines_new: number;
  lines_known: number;
  filename: string;
  camt_version: string;
  sha256: string;
  imported_at: string;
}

export interface BankImport {
  statements: BankStatement[];
  /** The same file had been imported before; nothing new was stored. */
  already_imported: boolean;
  /** Entries the bank had not booked yet, left out. */
  skipped_unbooked: number;
}

export interface BankSuggestion {
  voucher_id: number;
  voucher_no: string;
  occurred_on: string;
  description: string;
  party_name: string | null;
  type_label: string | null;
  score: number;
  confidence: 'sterk' | 'mulig';
  reasons: string[];
}

export interface MatchedBankVoucher {
  voucher_id: number;
  voucher_no: string;
  occurred_on: string;
  description: string;
  amount: string;
  direction: Direction;
  reversed: boolean;
}

export interface UnmatchedBankVoucher {
  voucher_id: number;
  voucher_no: string;
  occurred_on: string;
  description: string;
  amount: string;
  direction: Direction;
  bank_account: string;
  party_name: string | null;
}

export interface BankLine {
  id: number;
  company_id: number;
  statement_id: number;
  bank_account_id: number;
  booking_date: string;
  value_date: string | null;
  amount: string;
  direction: Direction;
  counterparty_name: string | null;
  remittance: string | null;
  kid: string | null;
  bank_reference: string | null;
  additional_info: string | null;
  voucher_id: number | null;
  voucher_no: string | null;
  match_kind: 'bekreftet' | 'opprettet' | 'flere_bilag' | null;
  matched_at: string | null;
  /** Any matched voucher has been reversed since; the line is no longer explained. */
  voucher_reversed: boolean;
  /** All vouchers linked to this bank line (1 for single match, 2+ for multi-voucher match). */
  matched_vouchers: MatchedBankVoucher[];
  suggestions: BankSuggestion[];
  /** The line's KID belongs to an issued invoice: a customer paying it, as the invoice stands now. */
  invoice: {
    document_id: number;
    document_number: string | null;
    buyer_name: string;
    outstanding: string;
    payment_state: PaymentState;
  } | null;
  /** Ranked open supplier invoices matching an outgoing bank line (KID, amount, name). */
  supplier_invoice_suggestions: BankSupplierInvoiceSuggestion[];
  /** First matching active bank rule when no voucher or invoice match already won. */
  rule_suggestion: BankRuleSuggestion | null;
}

export type BankRuleDirection = 'inn' | 'ut' | 'begge';

export interface BankRuleSuggestion {
  rule_id: number;
  rule_name: string;
  type_code: string;
  type_label: string;
  tax_code: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  description: string;
}

export interface BankRule {
  id: number;
  company_id: number;
  name: string;
  priority: number;
  direction: BankRuleDirection;
  match_text: string | null;
  match_counterparty: string | null;
  min_amount: string | null;
  max_amount: string | null;
  type_code: string;
  type_label: string | null;
  tax_code: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  description_template: string | null;
  active: boolean;
  created_at: string;
}

export interface StarterBankRulesResult {
  company_id: number;
  created: BankRule[];
  skipped: number;
  rules: BankRule[];
}

export interface BankRuleLineProposal {
  line_id: number;
  company_id: number;
  booking_date: string;
  amount: string;
  direction: Direction;
  counterparty_name: string | null;
  remittance: string | null;
  additional_info: string | null;
  rule_suggestion: BankRuleSuggestion;
}

export interface CreateBankRulePayload {
  name: string;
  priority?: number;
  direction: BankRuleDirection;
  match_text?: string | null;
  match_counterparty?: string | null;
  min_amount?: string | null;
  max_amount?: string | null;
  type_code: string;
  tax_code?: string | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  description_template?: string | null;
  active?: boolean;
}

export interface UpdateBankRulePayload {
  name?: string;
  priority?: number;
  direction?: BankRuleDirection;
  match_text?: string | null;
  match_counterparty?: string | null;
  min_amount?: string | null;
  max_amount?: string | null;
  type_code?: string;
  tax_code?: string | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  description_template?: string | null;
  active?: boolean;
}

export interface MultiMatchInvoicesPayload {
  allocations?: { document_id: number; amount: string }[];
  supplier_allocations?: { supplier_invoice_id: number; amount: string }[];
  description?: string | null;
}

export interface CompositeFromBankLineItemPayload {
  type_code: string;
  direction?: Direction | null;
  gross_amount: string;
  tax_code?: string | null;
  account_number?: string | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  description?: string | null;
}

export interface CompositeFromBankLinePayload {
  description: string;
  lines: CompositeFromBankLineItemPayload[];
  party_id?: number | null;
}

export interface BankSupplierInvoiceSuggestion {
  supplier_invoice_id: number;
  invoice_number: string;
  supplier_name: string;
  due_date: string;
  gross_amount: string;
  outstanding: string;
  payment_reference: string | null;
  payment_state: SupplierPaymentState;
  score: number;
  confidence: 'sterk' | 'mulig';
  reasons: string[];
}

export type BankLineFilter = 'alle' | 'uavstemt' | 'avstemt';

/** The account in the file is not one of the company's; the page links to where accounts are added. */
export const UNKNOWN_STATEMENT_ACCOUNT = 'unknown_statement_account';

export const importBankStatement = (companyId: number, file: File): Promise<BankImport> => {
  const form = new FormData();
  form.append('file', file);
  // No Content-Type header: the browser must set the multipart boundary itself.
  return request<BankImport>(`/api/v1/companies/${companyId}/bank/kontoutskrifter`, {
    method: 'POST',
    body: form,
  });
};

export const listBankStatements = (companyId: number): Promise<BankStatement[]> =>
  request<BankStatement[]>(`/api/v1/companies/${companyId}/bank/kontoutskrifter`);

export const bankStatementFileUrl = (companyId: number, statementId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/bank/kontoutskrifter/${statementId}/fil`;

export const listBankLines = (companyId: number, filter: BankLineFilter = 'alle'): Promise<BankLine[]> =>
  request<BankLine[]>(`/api/v1/companies/${companyId}/bank/linjer?status=${filter}`);

export const confirmBankMatch = (companyId: number, lineId: number, voucherId: number): Promise<BankLine> =>
  json<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/avstemming`, 'POST', {
    voucher_id: voucherId,
  });

export const removeBankMatch = (companyId: number, lineId: number): Promise<BankLine> =>
  request<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/avstemming`, {
    method: 'DELETE',
  });

/** Post a voucher for the line. Amount, date and direction are the bank's and are not sent. */
export const createFromBankLine = (
  companyId: number,
  lineId: number,
  payload: {
    type_code: string;
    description: string;
    tax_code?: string | null;
    party_id?: number | null;
    dimension_value_ids?: number[];
  },
): Promise<BankLine> =>
  json<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/bilag`, 'POST', payload);

/**
 * Register an incoming line as the customer's payment of an invoice, and
 * reconcile it. The line's date and amount are the payment's; nothing else is sent.
 */
export const settleInvoiceFromBankLine = (
  companyId: number,
  lineId: number,
  documentId: number,
): Promise<BankLine> =>
  request<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/faktura/${documentId}`, {
    method: 'POST',
  });

/**
 * Register an outgoing bank line as payment of an open supplier invoice (or an
 * incoming bank line as refund of a supplier credit note), and reconcile it.
 */
export const settleSupplierInvoiceFromBankLine = (
  companyId: number,
  lineId: number,
  supplierInvoiceId: number,
): Promise<BankLine> =>
  request<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/leverandorfaktura/${supplierInvoiceId}`,
    { method: 'POST' },
  );

/** List per-company bank rules ordered by priority (lowest runs first). */
export const listBankRules = (companyId: number): Promise<BankRule[]> =>
  request<BankRule[]>(`/api/v1/companies/${companyId}/bank/regler`);

/** Create a per-company bank rule. Rules only suggest postings until confirmed. */
export const createBankRule = (
  companyId: number,
  payload: CreateBankRulePayload,
): Promise<BankRule> =>
  json<BankRule>(`/api/v1/companies/${companyId}/bank/regler`, 'POST', payload);

/** Install starter bank rules (Bankgebyr, Kontohold, Renteinntekt, Rentekostnad) idempotently. */
export const installStarterBankRules = (companyId: number): Promise<StarterBankRulesResult> =>
  request<StarterBankRulesResult>(`/api/v1/companies/${companyId}/bank/regler/standard`, {
    method: 'POST',
  });

/** Update a bank rule. Only supplied fields change. */
export const updateBankRule = (
  companyId: number,
  ruleId: number,
  payload: UpdateBankRulePayload,
): Promise<BankRule> =>
  json<BankRule>(`/api/v1/companies/${companyId}/bank/regler/${ruleId}`, 'PATCH', payload);

/** Delete a bank rule. Never affects vouchers already posted from it. */
export const deleteBankRule = (companyId: number, ruleId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/bank/regler/${ruleId}`, {
    method: 'DELETE',
  });

/** List unmatched bank lines with an active bank rule proposal. */
export const listBankRuleProposals = (companyId: number): Promise<BankRuleLineProposal[]> =>
  request<BankRuleLineProposal[]>(`/api/v1/companies/${companyId}/bank/regler/forslag`);

/** Post one bank line using its matching (or explicitly chosen) bank rule. */
export const applyBankRuleToLine = (
  companyId: number,
  lineId: number,
  payload: { rule_id?: number | null; description?: string | null; tax_code?: string | null } = {},
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/bokfor-regel`,
    'POST',
    payload,
  );

/** Post multiple explicitly confirmed bank-rule proposals atomically. */
export const applyBankRulesBatch = (
  companyId: number,
  items: { line_id: number; rule_id: number; description?: string | null }[],
): Promise<BankLine[]> =>
  json<BankLine[]>(`/api/v1/companies/${companyId}/bank/regler/bokfor-forslag`, 'POST', {
    items,
  });

/** List standing posted bank vouchers not yet matched to any bank statement line. */
export const listUnmatchedBankVouchers = (
  companyId: number,
  options?: { retning?: Direction; fra_dato?: string; til_dato?: string; limit?: number },
): Promise<UnmatchedBankVoucher[]> => {
  const params = new URLSearchParams();
  if (options?.retning) params.set('retning', options.retning);
  if (options?.fra_dato) params.set('fra_dato', options.fra_dato);
  if (options?.til_dato) params.set('til_dato', options.til_dato);
  if (options?.limit !== undefined) params.set('limit', String(options.limit));
  const query = params.toString();
  return request<UnmatchedBankVoucher[]>(
    `/api/v1/companies/${companyId}/bank/uavstemte-bilag${query ? `?${query}` : ''}`,
  );
};

/** Reconcile one bank statement line against two or more pre-existing bank vouchers. */
export const matchMultipleVouchersToBankLine = (
  companyId: number,
  lineId: number,
  voucherIds: number[],
): Promise<BankLine> =>
  json<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/flere-bilag`, 'POST', {
    voucher_ids: voucherIds,
  });

/** Settle multiple open customer or supplier invoices with one bank line in a single voucher. */
export const settleMultipleInvoicesFromBankLine = (
  companyId: number,
  lineId: number,
  payload: MultiMatchInvoicesPayload,
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/flere-fakturaer`,
    'POST',
    payload,
  );

/** Split one bank line directly into a composite multi-line voucher and reconcile it atomically. */
export const createCompositeFromBankLine = (
  companyId: number,
  lineId: number,
  payload: CompositeFromBankLinePayload,
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/sammensatt`,
    'POST',
    payload,
  );

// --- Supplier invoices and accounts payable (leverandørreskontro) -------------------

export type SupplierPaymentState = 'ubetalt' | 'delvis_betalt' | 'betalt' | 'forfalt' | 'reversert';
export type SupplierInvoiceFilter = SupplierPaymentState | 'alle';

export interface SupplierInvoiceLine {
  type_code: string | null;
  type_label: string | null;
  gross_amount: string;
  net_amount: string;
  vat_amount: string;
  account_number: string;
  account_description: string;
  tax_code: string | null;
  description: string;
  dimension_value_ids: number[];
}

export interface SupplierPayment {
  voucher_id: number;
  voucher_no: string;
  paid_on: string;
  amount: string;
  payment_account: string;
}

export interface SupplierAttachment {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
}

export interface SupplierInvoice {
  id: number;
  company_id: number;
  party_id: number;
  supplier_name: string;
  supplier_orgnr: string | null;
  supplier_country?: string;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  payment_reference: string | null;
  supplier_bank_account: string | null;
  currency: string;
  gross_amount: string;
  is_credit_note: boolean;
  description: string;
  voucher_id: number;
  voucher_no: string;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  updated_at: string;
  paid_amount: string;
  outstanding: string;
  payment_state: SupplierPaymentState;
  overdue: boolean;
  reversed_by_voucher_id: number | null;
  payments: SupplierPayment[];
  lines: SupplierInvoiceLine[];
  attachments: SupplierAttachment[];
}

export interface SupplierInvoiceList {
  company_id: number;
  unpaid_total: string;
  unpaid_count: number;
  overdue_total: string;
  overdue_count: number;
  items: SupplierInvoice[];
}

export interface SupplierInvoiceLinePayload {
  type_code: string;
  gross_amount: string;
  tax_code?: string | null;
  account_number?: string | null;
  description?: string | null;
  dimension_value_ids?: number[];
}

export interface CreateSupplierInvoicePayload {
  party_id: number;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  payment_reference?: string | null;
  supplier_bank_account?: string | null;
  currency?: string;
  is_credit_note?: boolean;
  description?: string | null;
  lines: SupplierInvoiceLinePayload[];
}

export const listSupplierInvoices = (
  companyId: number,
  filter: SupplierInvoiceFilter = 'alle',
  partyId?: number | null,
): Promise<SupplierInvoiceList> => {
  const params = new URLSearchParams({ status: filter });
  if (partyId != null) params.set('party_id', String(partyId));
  return request<SupplierInvoiceList>(
    `/api/v1/companies/${companyId}/leverandorfakturaer?${params.toString()}`,
  );
};

export const getSupplierInvoice = (
  companyId: number,
  supplierInvoiceId: number,
): Promise<SupplierInvoice> =>
  request<SupplierInvoice>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}`,
  );

export const createSupplierInvoice = (
  companyId: number,
  payload: CreateSupplierInvoicePayload,
): Promise<SupplierInvoice> =>
  json<SupplierInvoice>(`/api/v1/companies/${companyId}/leverandorfakturaer`, 'POST', payload);

export const attachSupplierInvoiceDocument = (
  companyId: number,
  supplierInvoiceId: number,
  file: File,
): Promise<SupplierAttachment> => {
  const form = new FormData();
  form.append('file', file);
  return request<SupplierAttachment>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/dokument`,
    { method: 'POST', body: form },
  );
};

export const registerSupplierPayment = (
  companyId: number,
  supplierInvoiceId: number,
  payload: { paid_on: string; amount: string; payment_method: 'bank' | 'kontant' },
): Promise<SupplierInvoice> =>
  json<SupplierInvoice>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/betalinger`,
    'POST',
    payload,
  );

export const reverseSupplierInvoice = (
  companyId: number,
  supplierInvoiceId: number,
): Promise<SupplierInvoice> =>
  request<SupplierInvoice>(
    `/api/v1/companies/${companyId}/leverandorfakturaer/${supplierInvoiceId}/reversering`,
    { method: 'POST' },
  );

export type SupplierPrepaymentStatus = 'apen' | 'delvis_avregnet' | 'avregnet' | 'reversert';

export interface SupplierPrepaymentApplication {
  id: number;
  prepayment_id: number;
  supplier_invoice_id: number;
  supplier_invoice_number: string;
  applied_amount: string;
  applied_date: string;
  voucher_id: number;
  voucher_no: string;
  reversed_by_voucher_id: number | null;
  reversed_by_voucher_no: string | null;
  created_at: string;
}

export interface SupplierPrepayment {
  id: number;
  company_id: number;
  party_id: number;
  supplier_name: string;
  supplier_orgnr: string | null;
  prepayment_account_code: string;
  payment_account_code: string;
  payment_date: string;
  amount: string;
  applied_amount: string;
  remaining_amount: string;
  status: SupplierPrepaymentStatus;
  description: string;
  reference: string | null;
  voucher_id: number;
  voucher_no: string;
  reversed_by_voucher_id: number | null;
  reversed_by_voucher_no: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  applications: SupplierPrepaymentApplication[];
}

export interface SupplierPrepaymentList {
  open_total: string;
  open_count: number;
  items: SupplierPrepayment[];
}

export interface CreateSupplierPrepaymentPayload {
  party_id: number;
  payment_date: string;
  amount: string;
  prepayment_account_code?: '1480' | '1570';
  payment_account_code?: string;
  description?: string | null;
  reference?: string | null;
}

export const listSupplierPrepayments = (
  companyId: number,
  partyId?: number | null,
): Promise<SupplierPrepaymentList> => {
  const params = new URLSearchParams();
  if (partyId != null) params.set('party_id', String(partyId));
  const query = params.toString();
  return request<SupplierPrepaymentList>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd${query ? `?${query}` : ''}`,
  );
};

export const createSupplierPrepayment = (
  companyId: number,
  payload: CreateSupplierPrepaymentPayload,
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd`,
    'POST',
    payload,
  );

export const applySupplierPrepayment = (
  companyId: number,
  prepaymentId: number,
  payload: { supplier_invoice_id: number; amount: string; applied_date: string },
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd/${prepaymentId}/avregn`,
    'POST',
    payload,
  );

export const reverseSupplierPrepaymentApplication = (
  companyId: number,
  prepaymentId: number,
  applicationId: number,
  reason: string,
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd/${prepaymentId}/avregninger/${applicationId}/reverser`,
    'POST',
    { reason },
  );

export const reverseSupplierPrepayment = (
  companyId: number,
  prepaymentId: number,
  reason: string,
): Promise<SupplierPrepayment> =>
  json<SupplierPrepayment>(
    `/api/v1/companies/${companyId}/leverandorfaktura/forskudd/${prepaymentId}/reverser`,
    'POST',
    { reason },
  );

// --- Inngående balanse og årsavslutning --------------------------------------------
//
// Both are review-then-post. The review comes from the backend (`.../kontroll`,
// the closing plan) and the page shows it as it is: the sums and the findings
// are the server's, never recomputed here, for the reason lib/format.ts gives.

export interface YearFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

/** One opening line as typed or as read from a saldobalanse. Amounts are strings. */
export interface OpeningLineInput {
  account_number: string;
  debit: string;
  credit: string;
  party_id: number | null;
  description: string | null;
}

export interface OpeningLine extends OpeningLineInput {
  account_description: string | null;
  party_name: string | null;
}

export interface OpeningReview {
  company_id: number;
  year: number | null;
  lines: OpeningLine[];
  total_debit: string;
  total_credit: string;
  difference: string;
  postable: boolean;
  findings: YearFinding[];
  source_filename?: string | null;
  source_sha256?: string | null;
}

export interface OpeningVoucher {
  id: number;
  voucher_no: string;
  transaction_date: string;
  posted_at: string | null;
  is_reversal: boolean;
  reversed: boolean;
  corrects_id: number | null;
  total: string;
  lines: OpeningLine[];
}

export interface OpeningState {
  company_id: number;
  year: number | null;
  allowed: boolean;
  refusal: string | null;
  standing: OpeningVoucher | null;
  history: OpeningVoucher[];
}

export interface PostedYearVoucher {
  company_id: number;
  id: number;
  voucher_no: string;
  transaction_date: string;
  description: string;
  total: string;
  attachment_id?: number | null;
  attachment_filename?: string | null;
  attachment_sha256?: string | null;
}

export interface OpeningArchiveSource {
  source_kind?: 'saldobalanse' | 'saft' | 'manuell';
  source_filename?: string | null;
  source_sha256?: string | null;
  archive_saldobalanse?: boolean;
}

const openingPath = (companyId: number): string => `/api/v1/companies/${companyId}/inngaende-balanse`;

export const getOpeningState = (companyId: number): Promise<OpeningState> =>
  request<OpeningState>(openingPath(companyId));

export const reviewOpening = (companyId: number, lines: OpeningLineInput[]): Promise<OpeningReview> =>
  json<OpeningReview>(`${openingPath(companyId)}/kontroll`, 'POST', { lines });

/** Reads a saldobalanse CSV into lines and reviews them. Nothing is posted or kept. */
export const readSaldobalanse = (companyId: number, file: File): Promise<OpeningReview> => {
  const form = new FormData();
  form.append('file', file);
  return request<OpeningReview>(`${openingPath(companyId)}/saldobalanse`, { method: 'POST', body: form });
};

/** An account a SAF-T file has a balance on that the kontoplan does not have yet. */
export interface SaftAccountToAdd {
  number: string;
  description: string;
  account_type: AccountType;
  grouping_category: string;
  grouping_code: string;
  /** The file's own account ids that land on this number. */
  source_accounts: string[];
}

/** A customer or supplier with open items in a SAF-T file that Myntos does not have. */
export interface SaftPartyToAdd {
  party_type: PartyType;
  name: string;
  orgnr: string | null;
  party_id: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  source_id: string;
}

export interface SaftOpening extends OpeningReview {
  source: {
    software: string | null;
    audit_file_version: string;
    orgnr: string;
    company_name: string;
    start_date: string;
    end_date: string;
    /** Which of the file's balances were read: its opening ones, or the year before's closing. */
    balances: 'inngaende' | 'utgaende';
  };
  accounts_to_add: SaftAccountToAdd[];
  parties_to_add: SaftPartyToAdd[];
}

/** Reads the previous program's SAF-T file (XML or ZIP) into lines. Nothing is posted or kept. */
export const readSaft = (companyId: number, file: File): Promise<SaftOpening> => {
  const form = new FormData();
  form.append('file', file);
  return request<SaftOpening>(`${openingPath(companyId)}/saft`, { method: 'POST', body: form });
};

// --- The old program's vouchers, and the two programs compared ------------------------
//
// The same SAF-T file again, read for its vouchers. It is uploaded with every
// call and kept by nobody, so the page holds on to the File between them.

export interface SaftFileSource {
  software: string | null;
  audit_file_version: string;
  orgnr: string;
  company_name: string;
  start_date: string;
  end_date: string;
}

export interface SaftVoucherImport {
  company_id: number;
  source: SaftFileSource;
  year: number;
  /** The last day brought over: `til`, or the file's last voucher. */
  through: string;
  vouchers: number;
  lines: number;
  first_date: string | null;
  last_date: string | null;
  already_imported: number;
  /** Vouchers dated after `through`, left for later. */
  later: number;
  months: { month: number; vouchers: number; total: string }[];
  accounts_to_add: SaftAccountToAdd[];
  parties_to_add: SaftPartyToAdd[];
  findings: YearFinding[];
  postable: boolean;
}

export interface ImportedVouchers {
  company_id: number;
  posted: number;
  journal: string;
  first_voucher_no: string;
  last_voucher_no: string;
  first_date: string;
  last_date: string;
}

export interface SaftComparison {
  company_id: number;
  source: SaftFileSource;
  start_date: string;
  through: string;
  matches: boolean;
  accounts_compared: number;
  parties_compared: number;
  terms_compared: number;
  accounts: {
    account_number: string;
    description: string;
    in_file: string;
    in_myntos: string;
    difference: string;
    months: number[];
  }[];
  parties: {
    party_type: PartyType;
    name: string;
    source_id: string | null;
    party_id: number | null;
    in_file: string;
    in_myntos: string;
    difference: string;
  }[];
  vat: {
    termin: string;
    code: string;
    spesifikasjon: string | null;
    base_in_file: string;
    base_in_myntos: string;
    vat_in_file: string;
    vat_in_myntos: string;
  }[];
  findings: YearFinding[];
}

const saftPath = (companyId: number): string => `/api/v1/companies/${companyId}/saft`;

function saftForm(file: File, til: string | null): FormData {
  const form = new FormData();
  form.append('file', file);
  if (til !== null && til !== '') form.append('til', til);
  return form;
}

/** What bringing the year's vouchers over from `file` would post. Nothing is posted or kept. */
export const reviewSaftVouchers = (
  companyId: number,
  file: File,
  til: string | null,
): Promise<SaftVoucherImport> =>
  request<SaftVoucherImport>(`${saftPath(companyId)}/bilag/kontroll`, {
    method: 'POST',
    body: saftForm(file, til),
  });

/** Posts the year's vouchers from `file`, all of them or none. */
export const postSaftVouchers = (
  companyId: number,
  file: File,
  til: string | null,
): Promise<ImportedVouchers> =>
  request<ImportedVouchers>(`${saftPath(companyId)}/bilag`, {
    method: 'POST',
    body: saftForm(file, til),
  });

/** The old program's books against Myntos's, from a fresh SAF-T file. Nothing is kept. */
export const compareWithSaft = (
  companyId: number,
  file: File,
  til: string | null,
): Promise<SaftComparison> =>
  request<SaftComparison>(`${saftPath(companyId)}/sammenligning`, {
    method: 'POST',
    body: saftForm(file, til),
  });

// --- The previous program's files, read on the server ---------------------------------
//
// Uploaded once, then read, compared and posted by the server, which the page
// polls. Nothing needs the page to stay open after the upload: see
// backend/src/myntos/saft/jobs.py for why that replaced the calls above.

export type SaftImportStatus = 'reading' | 'ready' | 'posting' | 'posted' | 'failed';

export interface SaftImportFinding extends YearFinding {
  /** The year it is about, or null for the files as a whole. */
  year: number | null;
}

export interface SaftImportYear {
  year: number;
  file_name: string;
  software: string | null;
  software_id?: string | null;
  start_date: string;
  end_date: string;
  /** Whether the file runs to 31 December; only the last year may not. */
  complete: boolean;
  through: string;
  /** Whether the year is new in Myntos. */
  opened: boolean;
  vouchers: number;
  lines: number;
  first_date: string | null;
  last_date: string | null;
  already_imported: number;
  later: number;
  months: { month: number; vouchers: number; total: string }[];
}

export interface SaftDimensionToAdd {
  code: string;
  dimension_description: string;
  dimension_id: number | null;
  value: string;
  description: string;
}

export interface SaftMoveReview {
  kind: 'import';
  postable: boolean;
  vouchers: number;
  first_year_before: number | null;
  first_year_after: number;
  years_opened: number[];
  years: SaftImportYear[];
  opening: {
    year: number;
    action: 'post' | 'replace' | 'keep' | 'none';
    replaces: string | null;
    replaces_year: number | null;
    lines: number;
    total: string;
  } | null;
  accounts_to_add: SaftAccountToAdd[];
  parties_to_add: SaftPartyToAdd[];
  dimensions_to_add: SaftDimensionToAdd[];
  findings: SaftImportFinding[];
  /** The old program's complete exports in the upload, whose documents are kept on the yes. */
  archives: SaftArchive[];
}

/**
 * What keeping one export's documents does: every file in it, in the document
 * store, under the path it had in the export and on no voucher
 * (backend `saft/archive.py`).
 */
export interface SaftArchive {
  file_name: string;
  documents: number;
  bytes: number;
  /** The export's folders by how many files each holds, for showing only. */
  folders: { name: string; documents: number }[];
  /** Up to 50 of the files not kept; `skipped_count` is all of them. */
  skipped: { path: string; reason: 'encrypted' | 'too_large' | 'too_many' | 'broken' }[];
  skipped_count: number;
  /** Null until the documents are kept. */
  kept: number | null;
  already_kept: number | null;
  /** Present for portable regnskap-dump ZIPs (`"kronel"` or `"myntos"`). */
  dump_source?: string | null;
  /** Bilag PDFs/images in a regnskap-dump that bind directly onto their vouchers. */
  voucher_attachments?: number | null;
  attached?: number | null;
  already_attached?: number | null;
  products_count?: number | null;
  products_added?: number | null;
}

export type SaftComparisonReview = Omit<SaftComparison, 'company_id' | 'findings'> & {
  kind: 'sammenligning';
  findings: SaftImportFinding[];
};

export interface SaftImport {
  company_id: number;
  id: number;
  purpose: 'import' | 'sammenligning';
  status: SaftImportStatus;
  til: string | null;
  created_at: string;
  updated_at: string;
  posted_at: string | null;
  /** What the server is doing now, in Norwegian. */
  step: string | null;
  done: number;
  total: number;
  running: boolean;
  files_kept: boolean;
  /** `export`: an old program's complete export, kept whole for its documents. */
  files: { filename: string; size: number; year: number | null; kind: 'read' | 'export' }[];
  review: SaftMoveReview | SaftComparisonReview | null;
  result: SaftMoveReview | null;
  error: string | null;
  error_code: string | null;
  may_post: boolean;
}

export type LedgerFormatOverride =
  | 'auto'
  | 'saft'
  | 'kronel_dump'
  | 'myntos_dump'
  | 'tripletex_csv'
  | 'sie4'
  | 'gbat10'
  | 'journal_csv'
  | 'journal_xlsx';

export type ExportType =
  | 'saft_xml'
  | 'saft_zip'
  | 'kronel_dump'
  | 'myntos_dump'
  | 'complete_export_zip'
  | 'tripletex_csv_dump'
  | 'tripletex_printout_pdf'
  | 'sie4'
  | 'gbat10'
  | 'journal_csv'
  | 'journal_xlsx'
  | 'saldobalanse_csv'
  | 'saldobalanse_xlsx'
  | 'parties_csv'
  | 'parties_xlsx'
  | 'products_csv'
  | 'products_xlsx'
  | 'invoices_csv'
  | 'invoices_xlsx'
  | 'expenses_csv'
  | 'expenses_xlsx'
  | 'bilag_zip'
  | 'bank_camt'
  | 'ehf_invoice'
  | 'mva_melding_xml'
  | 'a07_avstemming'
  | 'unsupported';

export type ImportTargetRoute =
  | 'ledger_import'
  | 'printout_vedlegg'
  | 'bilag_zip'
  | 'saldobalanse'
  | 'parties'
  | 'products'
  | 'invoices_csv'
  | 'expenses_csv'
  | 'bank'
  | 'ehf'
  | 'mva'
  | 'amelding'
  | 'unsupported';

export interface DetectedImportFile {
  filename: string;
  size: number;
  export_type: ExportType;
  export_type_label: string;
  target_route: ImportTargetRoute;
  ledger_format: LedgerFormatOverride | null;
  program_slug: string | null;
  program_name: string | null;
  confidence: 'high' | 'medium' | 'low';
  years: number[];
  orgnr: string | null;
  orgnr_matches: boolean | null;
  summary: string;
  details: Record<string, unknown>;
}

export interface DetectImportResponse {
  company_id: number;
  files: DetectedImportFile[];
  detected_program_slug: string | null;
  detected_program_name: string | null;
  routes: Record<string, number>;
}

export interface SupportedProgramInfo {
  slug: string;
  name: string;
  region: string;
  recommended_format: string;
  supported_formats: string[];
  has_complete_export: boolean;
  export_guide: string;
}

export interface SupportedFormatInfo {
  code: string;
  label: string;
  extensions: string[];
  target_route: string;
  description: string;
}

export interface SupportedFormatsCatalogue {
  company_id: number;
  programs: SupportedProgramInfo[];
  formats: SupportedFormatInfo[];
}

const importPath = (companyId: number): string => `${saftPath(companyId)}/innlesing`;

/**
 * Auto-detect accounting program, export format, years, and target route for uploaded files.
 * Preview-only: stores and posts nothing.
 */
export function detectImportFiles(
  companyId: number,
  files: File[],
): Promise<DetectImportResponse> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  return request<DetectImportResponse>(`/api/v1/companies/${companyId}/import/gjenkjenn`, {
    method: 'POST',
    body: form,
  });
}

/** Catalogue of all supported accounting programs and export formats. */
export function getImportFormats(companyId: number): Promise<SupportedFormatsCatalogue> {
  return request<SupportedFormatsCatalogue>(`/api/v1/companies/${companyId}/import/formater`);
}

/**
 * Uploads accounting export files (SAF-T, Tripletex CSV dump, SIE4, GBAT10, Hovedbok CSV/Excel)
 * to be read on the server, reporting how much has gone up.
 */
export function uploadSaftFiles(
  companyId: number,
  files: File[],
  options: {
    til?: string | null;
    compare?: boolean;
    format?: LedgerFormatOverride;
    program?: string | null;
  },
  onProgress: (sent: number, total: number) => void,
): Promise<SaftImport> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (options.til) form.append('til', options.til);
  if (options.compare) form.append('sammenlign', 'true');
  if (options.format && options.format !== 'auto') form.append('format', options.format);
  if (options.program) form.append('program', options.program);
  return uploadWithProgress<SaftImport>(companyId, importPath(companyId), form, onProgress);
}

/**
 * Posts `form` to `path`, reporting how much has gone up.
 *
 * XMLHttpRequest rather than `request`, because fetch cannot say how far an
 * upload has come, and a year of vouchers is a long upload on a farm's line:
 * a bar that does not move reads as a page that froze. The company wall is the
 * same as `request`'s, checked before sending and on the answer.
 */
function uploadWithProgress<T>(
  companyId: number,
  path: string,
  form: FormData,
  onProgress: (sent: number, total: number) => void,
): Promise<T> {
  const active = activeCompanyId();
  if (active !== null && active !== companyId) {
    return Promise.reject(
      new WrongCompanyError(
        'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
        active,
        companyId,
      ),
    );
  }
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_BASE_URL}${path}`);
    xhr.withCredentials = true;
    if (isEnglish()) xhr.setRequestHeader('Accept-Language', 'en');
    xhr.upload.addEventListener('progress', (event) => {
      if (event.lengthComputable) onProgress(event.loaded, event.total);
    });
    xhr.addEventListener('error', () =>
      reject(
        new ApiError(
          0,
          t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
          'network',
        ),
      ),
    );
    xhr.addEventListener('load', () => {
      let body: unknown = null;
      let invalidJson = false;
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        body = null;
        invalidJson = true;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        const code =
          typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
            ? (body as { code: string }).code
            : null;
        const err = new ApiError(xhr.status, messageFrom(xhr.status, body), code);
        if (xhr.status >= 500 && body === null) {
          reportClientError('api_unexpected_5xx', err);
        }
        reject(err);
        return;
      }
      if (xhr.responseText && invalidJson) {
        const err = new ApiError(
          xhr.status,
          t(
            'Uventet svar fra serveren. Prøv igjen om litt.',
            'Unexpected server response. Please try again.',
          ),
          'invalid_json',
        );
        reportClientError('api_invalid_json', err);
        reject(err);
        return;
      }
      try {
        assertCompanyScope(companyId, body);
      } catch (error) {
        reject(error);
        return;
      }
      resolve(body as T);
    });
    xhr.send(form);
  });
}

export const listSaftImports = (companyId: number): Promise<SaftImport[]> =>
  request<SaftImport[]>(importPath(companyId));

export const getSaftImport = (companyId: number, importId: number): Promise<SaftImport> =>
  request<SaftImport>(`${importPath(companyId)}/${importId}`);

/** Starts posting what the review showed. The server does it; poll the import. */
export const postSaftImport = (companyId: number, importId: number): Promise<SaftImport> =>
  request<SaftImport>(`${importPath(companyId)}/${importId}/foring`, { method: 'POST' });

export const discardSaftImport = (companyId: number, importId: number): Promise<void> =>
  request<void>(`${importPath(companyId)}/${importId}`, { method: 'DELETE' });

/** A file kept from an old program's complete export: on no voucher, under its path there. */
export interface ImportedDocument {
  id: number;
  /** Where it was in the export. Written by whoever made the ZIP: text to show, nothing more. */
  path: string;
  filename: string;
  content_type: string;
  byte_size: number;
  export_name: string;
  software: string | null;
  kept_at: string;
  import_id: number | null;
}

export interface ImportedDocumentPage {
  company_id: number;
  total_count: number;
  offset: number;
  documents: ImportedDocument[];
}

/** The kept documents, by path, a page of 100 at a time; `sok` looks in the path. */
export function listImportedDocuments(
  companyId: number,
  options: { sok?: string; fra?: number } = {},
): Promise<ImportedDocumentPage> {
  const query = new URLSearchParams();
  if (options.sok) query.set('sok', options.sok);
  if (options.fra) query.set('fra', String(options.fra));
  const text = query.toString();
  return request<ImportedDocumentPage>(`${saftPath(companyId)}/dokumenter${text ? `?${text}` : ''}`);
}

/** A plain link, like `documentUrl`: the server answers it as a download. */
export const importedDocumentUrl = (companyId: number, documentId: number): string =>
  `${API_BASE_URL}${saftPath(companyId)}/dokumenter/${documentId}`;

// --- The documents behind the vouchers, from the old program's printout ---------------
//
// The same upload, read, review and yes as the SAF-T files, on the same kind
// of record: see backend/src/myntos/saft/documents.py for how a document finds
// its voucher.

export type DocumentAction =
  | 'attach'
  | 'already_attached'
  | 'no_attachments'
  | 'not_in_books'
  | 'too_large'
  | 'repeated';

export interface PrintedVoucher {
  /** Tripletex's number, «240-2026». */
  number: string;
  file_name: string;
  first_page: number;
  pages: number;
  /** The pages after Tripletex's own: the receipts and invoices. */
  attachment_pages: number;
  printed_on: string | null;
  action: DocumentAction;
  sha256: string | null;
  byte_size: number | null;
  printed_debit: string | null;
  booked_debit: string | null;
  /** The vouchers in Myntos it goes on: more than one when the import split it by date. */
  targets: { voucher_id: number; voucher_no: string; already: boolean }[];
}

export interface DocumentReview {
  kind: 'vedlegg';
  postable: boolean;
  software: string;
  files: { file_name: string; pages: number; vouchers: number; loose_pages: number }[];
  vouchers_in_files: number;
  to_attach: number;
  /** How many files go into the archive: one per voucher in Myntos. */
  documents: number;
  already_attached: number;
  no_attachments: number;
  not_in_books: number;
  too_large: number;
  repeated: number;
  vouchers: PrintedVoucher[];
  findings: SaftImportFinding[];
}

export interface DocumentImport {
  company_id: number;
  id: number;
  status: SaftImportStatus;
  created_at: string;
  updated_at: string;
  posted_at: string | null;
  step: string | null;
  done: number;
  total: number;
  running: boolean;
  files_kept: boolean;
  files: { filename: string; size: number }[];
  review: DocumentReview | null;
  result: DocumentReview | null;
  error: string | null;
  error_code: string | null;
  may_post: boolean;
}

const documentsPath = (companyId: number): string => `${saftPath(companyId)}/vedlegg`;

/** Uploads the old program's printouts to be read on the server, reporting how much has gone up. */
export function uploadPrintouts(
  companyId: number,
  files: File[],
  onProgress: (sent: number, total: number) => void,
): Promise<DocumentImport> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  return uploadWithProgress<DocumentImport>(companyId, documentsPath(companyId), form, onProgress);
}

export const listDocumentImports = (companyId: number): Promise<DocumentImport[]> =>
  request<DocumentImport[]>(documentsPath(companyId));

export const getDocumentImport = (companyId: number, importId: number): Promise<DocumentImport> =>
  request<DocumentImport>(`${documentsPath(companyId)}/${importId}`);

/** Starts putting the documents in the bilag archive. The server does it; poll the upload. */
export const archiveDocumentImport = (
  companyId: number,
  importId: number,
): Promise<DocumentImport> =>
  request<DocumentImport>(`${documentsPath(companyId)}/${importId}/arkivering`, { method: 'POST' });

export const discardDocumentImport = (companyId: number, importId: number): Promise<void> =>
  request<void>(`${documentsPath(companyId)}/${importId}`, { method: 'DELETE' });

// --- The bilagsjournal ----------------------------------------------------------------

export interface VoucherLine {
  account_number: string;
  account_description: string;
  description: string | null;
  debit: string;
  credit: string;
  party_name: string | null;
  tax_code: string | null;
  dimensions: string[];
}

export interface Voucher {
  id: number;
  journal: string;
  journal_description: string;
  voucher_no: string;
  transaction_date: string;
  description: string;
  voucher_type: string | null;
  source_document: string | null;
  total: string;
  reverses_id: number | null;
  reversed_by_id: number | null;
  created_by_name: string | null;
  lines: VoucherLine[];
  /** With an account asked about: the voucher's movement on it, debit positive. */
  movement: string | null;
  balance: string | null;
  /** The files the bilag archive holds for it, each downloaded with `documentUrl`. */
  documents: VoucherDocument[];
}

export interface VoucherDocument {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
}

export interface VoucherPage {
  company_id: number;
  year: number;
  month: number | null;
  total_count: number;
  offset: number;
  vouchers: Voucher[];
  journals: { code: string; description: string; vouchers: number }[];
  account_number: string | null;
  account_description: string | null;
  opening_balance: string | null;
  closing_balance: string | null;
}

export interface VoucherFilter {
  year: number;
  month?: number | null;
  journal?: string | null;
  account?: string | null;
  search?: string | null;
  /** Only vouchers with a document in the bilag archive. */
  withDocuments?: boolean;
  /** The newest first; the API's default is the oldest first. */
  newestFirst?: boolean;
  offset?: number;
}

export function listVouchers(companyId: number, filter: VoucherFilter): Promise<VoucherPage> {
  const query = new URLSearchParams({ aar: String(filter.year) });
  if (filter.month) query.set('maaned', String(filter.month));
  if (filter.journal) query.set('journal', filter.journal);
  if (filter.account) query.set('konto', filter.account);
  if (filter.search) query.set('sok', filter.search);
  if (filter.withDocuments) query.set('med_dokument', 'true');
  if (filter.newestFirst) query.set('rekkefolge', 'nyeste');
  if (filter.offset) query.set('fra', String(filter.offset));
  return request<VoucherPage>(`/api/v1/companies/${companyId}/bilag?${query.toString()}`);
}

/** Posts the opening balance; `correct` reverses the standing one and replaces it. */
export const postOpening = (
  companyId: number,
  lines: OpeningLineInput[],
  correct: boolean,
  source?: OpeningArchiveSource,
): Promise<PostedYearVoucher> =>
  json<PostedYearVoucher>(openingPath(companyId), 'POST', {
    lines,
    korriger: correct,
    ...(source ?? {}),
  });

export const reverseOpening = (companyId: number): Promise<PostedYearVoucher> =>
  request<PostedYearVoucher>(`${openingPath(companyId)}/reversering`, { method: 'POST' });

export interface YearEvent {
  /** `opplost`: the books ended early at the dissolution; `opplost_angret`: undone. */
  action: 'avsluttet' | 'gjenapnet' | 'opplost' | 'opplost_angret';
  occurred_at: string;
  user_id: number | null;
  reason: string | null;
  result: string | null;
  tax: string | null;
  deferred_tax?: string | null;
}

export interface FinancialYearStatus {
  company_id: number;
  year: number;
  start_date: string;
  end_date: string;
  closed: boolean;
  closed_at: string | null;
  events: YearEvent[];
}

export const listFinancialYears = (companyId: number): Promise<FinancialYearStatus[]> =>
  request<FinancialYearStatus[]>(`/api/v1/companies/${companyId}/regnskapsaar`);

export interface PlannedLine {
  account_number: string;
  description: string;
  debit: string;
  credit: string;
}

export interface ClosingPlan {
  company_id: number;
  year: number;
  organisation_form: string | null;
  closed: boolean;
  closed_at: string | null;
  revenue: string;
  costs: string;
  result_before_tax: string;
  tax: string;
  deferred_tax?: string;
  deferred_tax_liability?: string;
  deferred_tax_asset?: string;
  temporary_differences?: string | null;
  recognize_deferred_tax_asset?: boolean;
  result: string;
  tax_lines: PlannedLine[];
  disposition_lines: PlannedLine[];
  closable: boolean;
  findings: YearFinding[];
}

export interface DeferredTaxInput {
  temporaryDifferences?: string | null;
  recognizeDeferredTaxAsset?: boolean;
}

const closingPath = (companyId: number): string => `/api/v1/companies/${companyId}/arsavslutning`;

export const getClosingPlan = (
  companyId: number,
  year: number,
  tax: string,
  deferred?: DeferredTaxInput,
): Promise<ClosingPlan> => {
  const params = new URLSearchParams({ aar: String(year), skattekostnad: tax || '0' });
  if (deferred?.temporaryDifferences !== undefined && deferred.temporaryDifferences !== null) {
    params.set('midlertidige_forskjeller', deferred.temporaryDifferences);
  }
  if (deferred?.recognizeDeferredTaxAsset === true) {
    params.set('balansefor_utsatt_skattefordel', 'true');
  }
  return request<ClosingPlan>(`${closingPath(companyId)}?${params.toString()}`);
};

export const closeYear = (
  companyId: number,
  year: number,
  tax: string,
  deferred?: DeferredTaxInput,
): Promise<ClosingPlan & { vouchers: PostedYearVoucher[] }> =>
  json(closingPath(companyId), 'POST', {
    aar: year,
    skattekostnad: tax || '0',
    ...(deferred?.temporaryDifferences !== undefined && deferred.temporaryDifferences !== null
      ? { midlertidige_forskjeller: deferred.temporaryDifferences }
      : {}),
    balansefor_utsatt_skattefordel: deferred?.recognizeDeferredTaxAsset === true,
    bekreftet: true,
  });

export const reopenYear = (
  companyId: number,
  year: number,
  reason: string,
): Promise<{ company_id: number; year: number; reversals: PostedYearVoucher[] }> =>
  json(`${closingPath(companyId)}/gjenapning`, 'POST', { aar: year, begrunnelse: reason, bekreftet: true });

/** Where a company's books stand at the dissolution. */
export interface WindingUp {
  company_id: number;
  /** The last day of the books, or null while the company is in business. */
  last_day: string | null;
  year: number | null;
  year_closed: boolean;
}

/**
 * End the books on a dissolved company's last day (an ISO date). The year then
 * ends there, nothing can be posted after it, and its skattemelding is a
 * forhåndsfastsetting. Refused with `winding_up_conflict` when anything is
 * dated after the day, and `invalid_winding_up_date` for a day in the future.
 */
export const windUp = (companyId: number, lastDay: string): Promise<WindingUp> =>
  json<WindingUp>(`${closingPath(companyId)}/opplosning`, 'POST', {
    siste_dag: lastDay,
    bekreftet: true,
  });

/** Let the last year run to 31 December again, while it is open. */
export const undoWindUp = (companyId: number): Promise<WindingUp> =>
  request<WindingUp>(`${closingPath(companyId)}/opplosning/angre`, { method: 'POST' });

// --- Manuelt bilag ----------------------------------------------------------------
//
// Accounts with debit and credit and a written reason, no bank line: the
// year-end adjustments. Review-then-post like the opening balance, and the
// review is the backend's. Corrections and reversals are their own routes,
// because the register's reversal refuses a manual voucher.

/** One line as typed. With a `tax_code` the amount includes VAT. */
export interface ManualLineInput {
  account_number: string;
  debit: string;
  credit: string;
  description: string | null;
  party_id: number | null;
  tax_code: string | null;
  /** Kept through a correction so it does not drop what an agent or the register set. */
  dimension_value_ids?: number[];
}

export interface ManualVoucherInput {
  occurred_on: string;
  description: string;
  /** Why it is posted (bokføringsforskriften § 5-12). Filed beside the voucher for good. */
  explanation: string;
  lines: ManualLineInput[];
}

/** A line as it is (or would be) posted. `generated` marks the VAT lines Myntos adds. */
export interface ManualLine {
  from_line: number;
  account_number: string;
  account_description: string | null;
  description: string;
  debit: string;
  credit: string;
  party_id: number | null;
  party_name: string | null;
  tax_code: string | null;
  vat_amount: string | null;
  generated: boolean;
  dimension_value_ids: number[];
}

export interface ManualReview {
  company_id: number;
  year: number;
  occurred_on: string;
  description: string;
  explanation: string;
  corrects_id: number | null;
  lines: ManualLine[];
  total_debit: string;
  total_credit: string;
  difference: string;
  postable: boolean;
  findings: YearFinding[];
}

export interface ManualVoucher {
  company_id: number;
  id: number;
  voucher_no: string;
  journal: string;
  occurred_on: string;
  posted_at: string | null;
  description: string;
  explanation: string | null;
  total: string;
  lines: ManualLine[];
  /** The voucher as it was typed: what a correction starts from. */
  input_lines: (ManualLineInput & { dimension_value_ids: number[] })[];
  is_reversal: boolean;
  reverses_id: number | null;
  reversed_by_id: number | null;
  corrects_id: number | null;
  corrected_by_id: number | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_via: string | null;
  attachments: AttachmentInfo[];
}

export interface ManualVoucherList {
  company_id: number;
  year: number;
  closed: boolean;
  tax_codes: TaxCode[];
  entries: ManualVoucher[];
}

const manualPath = (companyId: number): string => `/api/v1/companies/${companyId}/manuelt-bilag`;

export const listManualVouchers = (companyId: number, year: number): Promise<ManualVoucherList> =>
  request<ManualVoucherList>(`${manualPath(companyId)}?aar=${year}`);

export const getManualVoucher = (companyId: number, voucherId: number): Promise<ManualVoucher> =>
  request<ManualVoucher>(`${manualPath(companyId)}/${voucherId}`);

/** The review. Stores nothing; `correctsId` reviews it as the replacement of that voucher. */
export const reviewManualVoucher = (
  companyId: number,
  voucher: ManualVoucherInput,
  correctsId: number | null = null,
): Promise<ManualReview> =>
  json<ManualReview>(`${manualPath(companyId)}/kontroll`, 'POST', { ...voucher, corrects_id: correctsId });

export const postManualVoucher = (companyId: number, voucher: ManualVoucherInput): Promise<ManualVoucher> =>
  json<ManualVoucher>(manualPath(companyId), 'POST', voucher);

/** Reverses `voucherId` and posts `voucher` in its place, linked. Answers with the replacement. */
export const correctManualVoucher = (
  companyId: number,
  voucherId: number,
  voucher: ManualVoucherInput,
): Promise<ManualVoucher> => json<ManualVoucher>(`${manualPath(companyId)}/${voucherId}`, 'PUT', voucher);

export const reverseManualVoucher = (
  companyId: number,
  voucherId: number,
  explanation: string,
): Promise<ManualVoucher> =>
  json<ManualVoucher>(`${manualPath(companyId)}/${voucherId}/reversering`, 'POST', { explanation });

// --- Kontoplan --------------------------------------------------------------------

export interface LedgerAccount {
  id: number;
  number: string;
  description: string;
  account_type: AccountType;
  is_active: boolean;
  /** Used by Myntos itself: cannot be deactivated or deleted. */
  is_locked: boolean;
  /** Anything ever posted to it; such an account can only be deactivated. */
  has_postings: boolean;
  created_date: string | null;
  /** Null only for an account added after the year was closed. */
  grouping_category: string | null;
  grouping_code: string | null;
  /** Set when a person chose the post; null when the seed or the default did. */
  grouping_chosen_at: string | null;
  /**
   * The company's money sits here, so the overview counts it as the bank:
   * always 1920 and 1900, and any other account marked as a bank account.
   */
  is_bank_account: boolean;
}

export interface GroupingOption {
  category: string;
  code: string;
  description: string;
}

export interface Kontoplan {
  year: number;
  /** A closed year's groupings are not changed. */
  closed: boolean;
  /** Whose published list the options come from; differs from `year` before one is out. */
  list_year: number;
  accounts: LedgerAccount[];
  groupings: GroupingOption[];
}

export const getKontoplan = (companyId: number, year: number): Promise<Kontoplan> =>
  request<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan?aar=${year}`);

export const suggestAccount = (
  companyId: number,
  number: string,
  year: number,
): Promise<{ account_type: AccountType; grouping_category: string; grouping_code: string }> =>
  request(
    `/api/v1/companies/${companyId}/kontoplan/forslag?nummer=${encodeURIComponent(number)}&aar=${year}`,
  );

export const createAccount = (
  companyId: number,
  year: number,
  payload: {
    number: string;
    description: string;
    account_type?: AccountType | null;
    grouping_category?: string | null;
    grouping_code?: string | null;
  },
): Promise<Kontoplan> =>
  json<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan?aar=${year}`, 'POST', payload);

export const updateAccount = (
  companyId: number,
  accountId: number,
  year: number,
  payload: { description?: string; is_active?: boolean; is_bank_account?: boolean },
): Promise<Kontoplan> =>
  json<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan/${accountId}?aar=${year}`, 'PATCH', payload);

export const setGrouping = (
  companyId: number,
  accountId: number,
  payload: { year: number; grouping_category: string; grouping_code: string },
): Promise<Kontoplan> =>
  json<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan/${accountId}/gruppering`, 'PUT', payload);

export const deleteAccount = (companyId: number, accountId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/kontoplan/${accountId}`, { method: 'DELETE' });

// --- Landbruk: the farming add-on ---------------------------------------------------

/**
 * Whether the books have the farming add-on, and why.
 *
 * `source` is `naeringskode` when the company's næringskode decided (01 and 02
 * have it unless somebody said no) and `valgt` when a person did.
 */
export interface Landbruk {
  enabled: boolean;
  source: 'naeringskode' | 'valgt';
  industry_code: string | null;
  /** The add-on's accounts the kontoplan does not have yet. */
  missing_accounts: string[];
  /** Set by a switch: what it added, and what it left alone under the same number. */
  added_accounts: string[];
  kept_accounts: string[];
}

export const getLandbruk = (companyId: number): Promise<Landbruk> =>
  request<Landbruk>(`/api/v1/companies/${companyId}/landbruk`);

/** `true` on, `false` off, `null` to hand the decision back to the næringskode. */
export const setLandbruk = (companyId: number, enabled: boolean | null): Promise<Landbruk> =>
  json<Landbruk>(`/api/v1/companies/${companyId}/landbruk`, 'PUT', { enabled });

// --- Landbruk: the year-end count and private uttak ---------------------------------
//
// Review-then-post, as the opening balance: the values, the VAT and the voucher
// are the backend's (`…/kontroll`), never computed here. The year is a query or
// body field, so the company id stays the only id in a path.

export type CountKind = 'buskap' | 'egenprodusert' | 'innkjopt';
export type CountValuation = 'normalverdi' | 'snitt' | 'kostpris' | 'verdsatt';

/** Which year's takseringsregler the catalogue is from, and whether the year asked for is out. */
export interface FarmRates {
  year: number;
  published: boolean;
  source: string;
  url: string;
}

export interface CountCategory {
  code: string;
  kind: CountKind;
  label: string;
  unit: string;
  value: string | null;
  valuation: CountValuation;
  species: string | null;
  adult: boolean;
  nibio: string | null;
}

/** One row as typed. Quantities and values are decimal strings. */
export interface CountLineInput {
  side: 'inngaende' | 'utgaende';
  category: string;
  quantity: string;
  description?: string;
  kind?: CountKind | null;
  unit?: string | null;
  valuation?: CountValuation | null;
  unit_value?: string | null;
  account_number?: string | null;
}

export interface CountLine {
  side: 'inngaende' | 'utgaende';
  kind: CountKind;
  category: string;
  label: string;
  description: string;
  quantity: string;
  unit: string;
  valuation: string;
  unit_value: string;
  value: string;
  account_number: string;
  nibio: string | null;
}

export interface CountKindTotal {
  kind: CountKind;
  naeringsspesifikasjon: string;
  opening: string;
  closing: string;
}

export interface CountAccountChange {
  account_number: string;
  account_description: string | null;
  kind: CountKind;
  booked: string;
  counted: string;
  change: string;
  opening_booked: string;
  opening_counted: string;
}

export interface FarmVoucherLine {
  account_number: string;
  description: string;
  debit: string;
  credit: string;
}

export interface CountReview {
  company_id: number;
  year: number;
  counted_on: string | null;
  opening_source: string;
  opening: CountLine[];
  closing: CountLine[];
  accounts: CountAccountChange[];
  voucher_lines: FarmVoucherLine[];
  totals: CountKindTotal[];
  postable: boolean;
  findings: YearFinding[];
}

export interface FarmCount {
  company_id: number;
  id: number;
  year: number;
  counted_on: string;
  opening_source: string;
  withdrawn: boolean;
  corrects_id: number | null;
  voucher_id: number | null;
  voucher_no: string | null;
  created_at: string;
  opening: CountLine[];
  closing: CountLine[];
  totals: CountKindTotal[];
}

export interface CountState {
  company_id: number;
  year: number;
  counted_on: string | null;
  allowed: boolean;
  refusal: string | null;
  rates: FarmRates;
  categories: CountCategory[];
  /** `forrige_telling`: last year's closing rows, unchanged; `oppgitt`: typed. */
  opening_source: 'forrige_telling' | 'oppgitt';
  opening: CountLine[];
  booked: { account_number: string; account_description: string; kind: CountKind; balance: string }[];
  standing: FarmCount | null;
  history: FarmCount[];
}

const countPath = (companyId: number): string => `/api/v1/companies/${companyId}/landbruk/telling`;

export const getCountState = (companyId: number, year: number): Promise<CountState> =>
  request<CountState>(`${countPath(companyId)}?aar=${year}`);

export const reviewCount = (companyId: number, year: number, lines: CountLineInput[]): Promise<CountReview> =>
  json<CountReview>(`${countPath(companyId)}/kontroll`, 'POST', { aar: year, lines });

/** Posts the count; `correct` reverses the standing one and replaces it. */
export const postCount = (
  companyId: number,
  year: number,
  lines: CountLineInput[],
  correct: boolean,
): Promise<FarmCount> => json<FarmCount>(countPath(companyId), 'POST', { aar: year, lines, korriger: correct });

export const withdrawCount = (companyId: number, year: number): Promise<FarmCount> =>
  json<FarmCount>(`${countPath(companyId)}/reversering`, 'POST', { aar: year });

export interface UttakProduct {
  code: string;
  label: string;
  unit: string;
  /** The norm per unit, or null for omsetningsverdi (the person states it). */
  value: string | null;
  account: string;
  food: boolean;
  note: string;
}

export interface UttakLineInput {
  product: string;
  quantity: string;
  description?: string;
  unit_value?: string | null;
  unit?: string | null;
  account_number?: string | null;
}

export interface UttakLine {
  product: string;
  label: string;
  description: string;
  quantity: string;
  unit: string;
  unit_value: string;
  value: string;
  account_number: string;
  tax_code: string | null;
  vat_rate: string | null;
  vat: string;
  vat_reason: 'fritatt' | 'avgiftspliktig' | 'uregistrert';
}

export interface UttakReview {
  company_id: number;
  year: number;
  occurred_on: string | null;
  lines: UttakLine[];
  total_value: string;
  total_vat: string;
  postable: boolean;
  findings: YearFinding[];
}

export interface FarmUttak {
  company_id: number;
  id: number;
  year: number;
  occurred_on: string;
  withdrawn: boolean;
  corrects_id: number | null;
  voucher_id: number | null;
  voucher_no: string | null;
  created_at: string;
  lines: UttakLine[];
  total_value: string;
  total_vat: string;
}

export interface UttakState {
  company_id: number;
  year: number;
  occurred_on: string | null;
  allowed: boolean;
  refusal: string | null;
  rates: FarmRates;
  products: UttakProduct[];
  standing: FarmUttak | null;
  history: FarmUttak[];
}

const uttakPath = (companyId: number): string => `/api/v1/companies/${companyId}/landbruk/uttak`;

export const getUttakState = (companyId: number, year: number): Promise<UttakState> =>
  request<UttakState>(`${uttakPath(companyId)}?aar=${year}`);

export const reviewUttak = (
  companyId: number,
  year: number,
  lines: UttakLineInput[],
  date: string | null,
): Promise<UttakReview> =>
  json<UttakReview>(`${uttakPath(companyId)}/kontroll`, 'POST', { aar: year, dato: date, lines });

export const postUttak = (
  companyId: number,
  year: number,
  lines: UttakLineInput[],
  date: string | null,
  correct: boolean,
): Promise<FarmUttak> =>
  json<FarmUttak>(uttakPath(companyId), 'POST', { aar: year, dato: date, lines, korriger: correct });

export const withdrawUttak = (companyId: number, year: number): Promise<FarmUttak> =>
  json<FarmUttak>(`${uttakPath(companyId)}/reversering`, 'POST', { aar: year });

// --- Dimensjoner: avdelinger, prosjekter, driftsgrener ------------------------------

/** One value of a dimension: avdeling 20 «Jordbruk», driftsgren 6110. */
export interface DimensionValue {
  /** What an entry sends in `dimension_value_ids`. */
  id: number;
  /** The code, never changed: «6110», «20», «P-104». */
  value: string;
  description: string;
  is_active: boolean;
  /** Posted lines carrying it. Above zero it is switched off, never deleted. */
  lines: number;
}

/** A second way to sort the books beside the account (SAF-T's analysis type). */
export interface Dimension {
  id: number;
  code: string;
  description: string;
  is_active: boolean;
  /** `AVDELING`, `PROSJEKT`, `DRIFTSGR` or `PRODUKT` when Myntos knows it as one. */
  kind: string | null;
  /** What the report calls lines with no value: «Uten driftsgren». */
  without_label: string;
  values: DimensionValue[];
}

/** NIBIO's lists, offered only when the books have the farming add-on. */
export interface DimensionSuggestions {
  landbruk: boolean;
  source: string | null;
  sets: {
    kind: string;
    description: string;
    dimension_id: number | null;
    values: { code: string; name: string; group: string; added: boolean }[];
  }[];
}

export interface DimensionFigures {
  income: string;
  costs: string;
  result: string;
}

export interface DimensionResultRow {
  /** Null on «Uten …» and on the total. */
  value_id: number | null;
  value: string | null;
  description: string;
  is_active: boolean;
  total: DimensionFigures;
  /** Twelve, January first. */
  months: (DimensionFigures & { month: number })[];
}

export interface DimensionResult {
  year: number;
  dimension: Dimension;
  rows: DimensionResultRow[];
  unallocated: DimensionResultRow;
  total: DimensionResultRow;
  partly_allocated: number;
}

export const listDimensions = (companyId: number): Promise<Dimension[]> =>
  request<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner`);

export const getDimensionSuggestions = (companyId: number): Promise<DimensionSuggestions> =>
  request<DimensionSuggestions>(`/api/v1/companies/${companyId}/dimensjoner/forslag`);

export const addSuggestedDimensions = (
  companyId: number,
  kind: string,
  codes: string[],
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner/forslag`, 'POST', { kind, codes });

export const createDimension = (
  companyId: number,
  payload: { code: string; description: string },
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner`, 'POST', payload);

export const updateDimension = (
  companyId: number,
  dimensionId: number,
  payload: { description?: string; is_active?: boolean },
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner/${dimensionId}`, 'PATCH', payload);

export const deleteDimension = (companyId: number, dimensionId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/dimensjoner/${dimensionId}`, { method: 'DELETE' });

export const createDimensionValue = (
  companyId: number,
  dimensionId: number,
  payload: { value: string; description: string },
): Promise<Dimension[]> =>
  json<Dimension[]>(
    `/api/v1/companies/${companyId}/dimensjoner/${dimensionId}/verdier`,
    'POST',
    payload,
  );

export const updateDimensionValue = (
  companyId: number,
  valueId: number,
  payload: { description?: string; is_active?: boolean },
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjonsverdier/${valueId}`, 'PATCH', payload);

export const deleteDimensionValue = (companyId: number, valueId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/dimensjonsverdier/${valueId}`, {
    method: 'DELETE',
  });

export const getDimensionResult = (
  companyId: number,
  dimensionId: number,
  year: number,
): Promise<DimensionResult> =>
  request<DimensionResult>(
    `/api/v1/companies/${companyId}/dimensjoner/${dimensionId}/resultat?aar=${year}`,
  );

// --- Uttak, tap på krav og justering (mva-meldingens spesifikasjon) --------------

export type Spesifikasjon =
  | 'uttak'
  | 'tapPåKrav'
  | 'justering'
  | 'tilbakeføringAvInngåendeMerverdiavgift';

export interface Adjustment {
  id: number;
  voucher_no: string;
  occurred_on: string;
  spesifikasjon: Spesifikasjon;
  tax_code: string;
  /** Signed as the melding signs it: positive is owed, negative is credited. */
  merverdiavgift: string;
  grunnlag: string | null;
  account_number: string;
  account_description: string;
  description: string;
  is_reversal: boolean;
  reversed_by_id: number | null;
}

export interface AdjustmentList {
  year: number;
  kinds: { spesifikasjon: Spesifikasjon; tax_codes: string[]; default_account: string }[];
  entries: Adjustment[];
}

export const listAdjustments = (companyId: number, year: number): Promise<AdjustmentList> =>
  request<AdjustmentList>(`/api/v1/companies/${companyId}/mva/spesifikasjoner?aar=${year}`);

export const recordAdjustment = (
  companyId: number,
  payload: {
    spesifikasjon: Spesifikasjon;
    occurred_on: string;
    tax_code: string;
    amount: string;
    description: string;
    account_number?: string | null;
    party_id?: number | null;
  },
): Promise<Adjustment> =>
  json<Adjustment>(`/api/v1/companies/${companyId}/mva/spesifikasjoner`, 'POST', payload);

export const reverseAdjustment = (companyId: number, adjustmentId: number): Promise<Adjustment> =>
  json<Adjustment>(
    `/api/v1/companies/${companyId}/mva/spesifikasjoner/${adjustmentId}/reversering`,
    'POST',
    {},
  );

export interface TransferCodeOption {
  code: string;
  description: string;
  side: string;
  rate_percent: string;
  default_account: string;
}

export interface TermTransfer {
  company_id: number;
  id: number;
  from_voucher_id: number;
  from_voucher_no: string;
  from_date: string;
  from_termin_label: string;
  to_voucher_id: number;
  to_voucher_no: string;
  to_date: string;
  to_termin_label: string;
  tax_code: string;
  side: string;
  basis: string;
  vat_amount: string;
  account_number: string;
  account_description: string;
  description: string;
  is_reversed: boolean;
  reversed_by_from_id: number | null;
  reversed_by_to_id: number | null;
}

export interface Code6Reclassification {
  company_id: number;
  id: number;
  voucher_no: string;
  occurred_on: string;
  termin_label: string;
  tax_code: string;
  basis: string;
  account_number: string;
  account_description: string;
  description: string;
  is_reversal: boolean;
  reversed_by_id: number | null;
}

export interface ReclassificationList {
  company_id: number;
  year: number;
  transfer_codes: TransferCodeOption[];
  term_transfers: TermTransfer[];
  code6_reclassifications: Code6Reclassification[];
}

export const listVatReclassifications = (
  companyId: number,
  year: number,
): Promise<ReclassificationList> =>
  request<ReclassificationList>(`/api/v1/companies/${companyId}/mva/omposteringer?aar=${year}`);

export const recordVatTermTransfer = (
  companyId: number,
  payload: {
    from_date: string;
    to_date: string;
    tax_code: string;
    basis: string;
    description: string;
    account_number?: string | null;
  },
): Promise<TermTransfer> =>
  json<TermTransfer>(`/api/v1/companies/${companyId}/mva/terminflytting`, 'POST', payload);

export const reverseVatTermTransfer = (
  companyId: number,
  transferId: number,
): Promise<TermTransfer> =>
  json<TermTransfer>(
    `/api/v1/companies/${companyId}/mva/terminflytting/${transferId}/reversering`,
    'POST',
    {},
  );

export const recordCode6Reclassification = (
  companyId: number,
  payload: {
    occurred_on: string;
    amount: string;
    description: string;
    account_number?: string | null;
  },
): Promise<Code6Reclassification> =>
  json<Code6Reclassification>(
    `/api/v1/companies/${companyId}/mva/omsetning-kode6`,
    'POST',
    payload,
  );

export const reverseCode6Reclassification = (
  companyId: number,
  reclassificationId: number,
): Promise<Code6Reclassification> =>
  json<Code6Reclassification>(
    `/api/v1/companies/${companyId}/mva/omsetning-kode6/${reclassificationId}/reversering`,
    'POST',
    {},
  );

// --- Anlegg og avskrivning -------------------------------------------------------
//
// The anleggsregister and the year's depreciation voucher. The register is data
// that may be changed while its years are open; the voucher is review-then-post,
// corrected by reversal from its own routes like the opening balance.

export type AccountingDepreciationMethod = 'saldo' | 'linear_monthly';

export interface FixedAsset {
  company_id: number;
  id: number;
  description: string;
  saldogruppe: string;
  saldogruppe_label: string;
  rate_variant: string | null;
  account_number: string;
  acquired_on: string;
  cost: string;
  grant: string;
  grant_reduces_cost: boolean;
  voucher_id: number | null;
  building_id: number | null;
  opening_year: number | null;
  opening_value: string | null;
  useful_life_years: number | null;
  accounting_depreciation_method: AccountingDepreciationMethod;
  useful_life_months: number | null;
  residual_value: string;
  depreciation_start_date: string | null;
  disposed_on: string | null;
  disposal_proceeds: string | null;
  note: string | null;
  saldo_key: string;
  created_at: string | null;
}

/** What the form sends. Amounts are decimal strings; null means "not given". */
export interface FixedAssetInput {
  description: string;
  saldogruppe: string;
  account_number: string | null;
  acquired_on: string | null;
  cost: string | null;
  grant: string;
  grant_reduces_cost: boolean;
  rate_variant: string | null;
  voucher_id: number | null;
  building_id: number | null;
  opening_value: string | null;
  useful_life_years: number | null;
  accounting_depreciation_method?: AccountingDepreciationMethod;
  useful_life_months?: number | null;
  residual_value?: string;
  depreciation_start_date?: string | null;
  note: string | null;
}

export interface FixedAssetOpening {
  id: number;
  year: number;
  saldogruppe: string;
  amount: string;
  account_number: string | null;
  building_id: number | null;
}

export interface FixedAssetRegister {
  company_id: number;
  start_year: number | null;
  assets: FixedAsset[];
  openings: FixedAssetOpening[];
  groups: { code: string; label: string; rate: string | null; collective: boolean }[];
  variants: { code: string; label: string; rate: string }[];
  capitalisation_limit: string | null;
}

export interface SaldoYear {
  key: string;
  saldogruppe: string;
  label: string;
  asset_id: number | null;
  rate_variant: string | null;
  rate: string | null;
  opening: string;
  additions: string;
  grants: string;
  disposals: string;
  basis: string;
  max_depreciation: string;
  min_income: string;
  depreciation: string;
  income: string;
  to_gain_loss_account: string;
  closing: string;
  small_rest: boolean;
}

export interface SaldoSpecification {
  company_id: number;
  year: number;
  start_year: number;
  rules_from_year: number | null;
  rates_confirmed: boolean;
  posted: boolean;
  saldi: SaldoYear[];
  gain_loss_account: {
    opening: string;
    gains: string;
    losses: string;
    basis: string;
    income: string;
    deduction: string;
    closing: string;
  };
  unposted_years: number[];
}

export interface DepreciationVoucher {
  id: number;
  voucher_no: string;
  year: number;
  transaction_date: string;
  posted_at: string | null;
  is_reversal: boolean;
  reversed: boolean;
  corrects_id: number | null;
  total: string;
}

export interface DepreciationPlan {
  company_id: number;
  year: number;
  specification: SaldoSpecification;
  lines: (PlannedLine & { saldo_key: string; kind: string })[];
  total: string;
  postable: boolean;
  findings: YearFinding[];
  standing: DepreciationVoucher | null;
  history: DepreciationVoucher[];
}

const anleggPath = (companyId: number): string => `/api/v1/companies/${companyId}/anlegg`;

export const getFixedAssets = (companyId: number): Promise<FixedAssetRegister> =>
  request<FixedAssetRegister>(anleggPath(companyId));

export const createFixedAsset = (companyId: number, asset: FixedAssetInput): Promise<FixedAsset> =>
  json<FixedAsset>(anleggPath(companyId), 'POST', asset);

export const updateFixedAsset = (
  companyId: number,
  assetId: number,
  asset: Partial<FixedAssetInput>,
): Promise<FixedAsset> => json<FixedAsset>(`${anleggPath(companyId)}/${assetId}`, 'PATCH', asset);

export const deleteFixedAsset = (companyId: number, assetId: number): Promise<void> =>
  request<void>(`${anleggPath(companyId)}/${assetId}`, { method: 'DELETE' });

export const disposeFixedAsset = (
  companyId: number,
  assetId: number,
  disposedOn: string,
  proceeds: string,
): Promise<FixedAsset> =>
  json<FixedAsset>(`${anleggPath(companyId)}/${assetId}/avgang`, 'POST', {
    disposed_on: disposedOn,
    proceeds,
  });

export const undoFixedAssetDisposal = (companyId: number, assetId: number): Promise<FixedAsset> =>
  request<FixedAsset>(`${anleggPath(companyId)}/${assetId}/avgang`, { method: 'DELETE' });

export const setFixedAssetOpenings = (
  companyId: number,
  year: number,
  rows: { saldogruppe: string; amount: string; account_number: string | null; building_id: number | null }[],
): Promise<FixedAssetOpening[]> =>
  json<FixedAssetOpening[]>(`${anleggPath(companyId)}/inngaende-saldo`, 'PUT', { aar: year, rows });

export const getDepreciation = (companyId: number, year: number): Promise<DepreciationPlan> =>
  request<DepreciationPlan>(`${anleggPath(companyId)}/avskrivning?aar=${year}`);

/** The review with the person's own amounts per saldo key. Stores nothing. */
export const reviewDepreciation = (
  companyId: number,
  year: number,
  choices: Record<string, string>,
): Promise<DepreciationPlan> =>
  json<DepreciationPlan>(`${anleggPath(companyId)}/avskrivning/kontroll`, 'POST', {
    aar: year,
    valg: choices,
  });

/** Posts the year's depreciation; `correct` reverses the standing voucher and replaces it. */
export const postDepreciation = (
  companyId: number,
  year: number,
  choices: Record<string, string>,
  correct: boolean,
): Promise<PostedYearVoucher> =>
  json<PostedYearVoucher>(`${anleggPath(companyId)}/avskrivning`, 'POST', {
    aar: year,
    valg: choices,
    korriger: correct,
  });

export const reverseDepreciation = (companyId: number, year: number): Promise<PostedYearVoucher> =>
  json<PostedYearVoucher>(`${anleggPath(companyId)}/avskrivning/reversering`, 'POST', { aar: year });

export interface FixedAssetAccountingEvent {
  id: number;
  company_id: number;
  asset_id: number;
  asset_description: string;
  event_type: 'linear_monthly' | 'nedskrivning';
  event_date: string;
  period_year: number;
  period_month: number;
  amount: string;
  expense_account_number: string;
  asset_account_number: string;
  reason: string | null;
  voucher_id: number;
  voucher_no: string;
  reversed: boolean;
  reversal_voucher_id: number | null;
  reversal_voucher_no: string | null;
  reversal_reason: string | null;
  created_at: string;
}

export interface MonthlyDepreciationPreviewItem {
  asset_id: number;
  description: string;
  saldogruppe: string;
  account_number: string;
  expense_account_number: string;
  useful_life_months: number;
  remaining_months: number;
  residual_value: string;
  carrying_value_before: string;
  amount: string;
  carrying_value_after: string;
  already_posted: boolean;
  posted_event_id: number | null;
  posted_voucher_no: string | null;
}

export interface MonthlyDepreciationPreview {
  company_id: number;
  year: number;
  month: number;
  voucher_date: string;
  items: MonthlyDepreciationPreviewItem[];
  total_to_post: string;
  total_already_posted: string;
  events: FixedAssetAccountingEvent[];
}

export interface MonthlyDepreciationPostResult {
  company_id: number;
  year: number;
  month: number;
  already_posted: boolean;
  voucher_id: number;
  voucher_no: string;
  voucher_date: string;
  total: string;
  events: FixedAssetAccountingEvent[];
}

export interface MonthlyDepreciationReversalResult {
  company_id: number;
  reversal: PostedYearVoucher;
  events: FixedAssetAccountingEvent[];
}

export interface AssetTemporaryDifference {
  asset_id: number | null;
  description: string;
  saldogruppe: string;
  saldo_key: string;
  account_number: string | null;
  accounting_method: AccountingDepreciationMethod;
  accounting_value: string;
  tax_value: string;
  temporary_difference: string;
  accounting_depreciation_year: string;
  tax_depreciation_year: string;
  writedowns_year: string;
  cumulative_writedowns: string;
}

export interface TemporaryDifferencesReport {
  company_id: number;
  year: number;
  tax_posted: boolean;
  items: AssetTemporaryDifference[];
  total_accounting_value: string;
  total_tax_value: string;
  total_temporary_difference: string;
  total_accounting_depreciation_year: string;
  total_tax_depreciation_year: string;
  total_writedowns_year: string;
  deferred_tax_rate: string;
  estimated_deferred_tax: string;
  writedowns: FixedAssetAccountingEvent[];
}

export interface WritedownReversalResult {
  company_id: number;
  reversal: PostedYearVoucher;
  event: FixedAssetAccountingEvent;
}

export const previewMonthlyDepreciation = (
  companyId: number,
  year: number,
  month: number,
): Promise<MonthlyDepreciationPreview> =>
  request<MonthlyDepreciationPreview>(
    `${anleggPath(companyId)}/regnskapsmessig/forhandsvis?year=${year}&month=${month}`,
  );

export const postMonthlyDepreciation = (
  companyId: number,
  year: number,
  month: number,
  assetIds?: number[],
): Promise<MonthlyDepreciationPostResult> =>
  json<MonthlyDepreciationPostResult>(`${anleggPath(companyId)}/regnskapsmessig/for`, 'POST', {
    year,
    month,
    ...(assetIds !== undefined ? { asset_ids: assetIds } : {}),
  });

export const reverseMonthlyDepreciation = (
  companyId: number,
  eventId: number,
  reason?: string | null,
): Promise<MonthlyDepreciationReversalResult> =>
  json<MonthlyDepreciationReversalResult>(
    `${anleggPath(companyId)}/regnskapsmessig/${eventId}/reverser`,
    'POST',
    { reason: reason ?? null },
  );

export const getAssetTemporaryDifferences = (
  companyId: number,
  year: number,
): Promise<TemporaryDifferencesReport> =>
  request<TemporaryDifferencesReport>(`${anleggPath(companyId)}/forskjeller?year=${year}`);

export const postAssetWritedown = (
  companyId: number,
  assetId: number,
  payload: { event_date: string; amount: string; reason: string },
): Promise<FixedAssetAccountingEvent> =>
  json<FixedAssetAccountingEvent>(
    `${anleggPath(companyId)}/${assetId}/nedskrivning`,
    'POST',
    payload,
  );

export const reverseAssetWritedown = (
  companyId: number,
  assetId: number,
  eventId: number,
  reason: string,
): Promise<WritedownReversalResult> =>
  json<WritedownReversalResult>(
    `${anleggPath(companyId)}/${assetId}/nedskrivning/${eventId}/reverser`,
    'POST',
    { reason },
  );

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
}

const FEEDBACK = '/api/v1/tilbakemeldinger';

/** `source` stays the API's default, `person`: whoever presses the button on the page is one. */
export const sendFeedback = (fields: {
  kind: FeedbackKind;
  text: string;
  page: string | null;
  contact_email?: string | null;
}): Promise<FeedbackSent> => json<FeedbackSent>(FEEDBACK, 'POST', fields);

export const getFeedback = (reference: string): Promise<FeedbackItem> =>
  request<FeedbackItem>(`${FEEDBACK}/${encodeURIComponent(reference)}`);

export const withdrawFeedback = (reference: string): Promise<void> =>
  request<void>(`${FEEDBACK}/${encodeURIComponent(reference)}`, { method: 'DELETE' });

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
}

const DRIFT = '/api/v1/drift';

function asOperator(key: string, init: RequestInit = {}): RequestInit {
  return {
    ...init,
    credentials: 'omit',
    headers: { ...(init.headers as Record<string, string> | undefined), Authorization: `Bearer ${key}` },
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
  request<OperatorFeedback[]>(`${DRIFT}/tilbakemeldinger?status=${status}`, asOperator(key));

export const setOperatorFeedbackStatus = (
  key: string,
  number: number,
  status: FeedbackStatus,
): Promise<OperatorFeedback> =>
  operatorJson<OperatorFeedback>(key, `${DRIFT}/tilbakemeldinger/${number}/status`, 'PUT', { status });

export const listServerErrors = (
  key: string,
  status: ServerErrorStatus | 'all' = 'open',
): Promise<ServerErrorEntry[]> =>
  request<ServerErrorEntry[]>(`${DRIFT}/feil?status=${status}`, asOperator(key));

export type KiQuestionSurface =
  | 'frontpage'
  | 'chat'
  | 'help'
  | 'timelister'
  | 'ansatt'
  | 'faktura'
  | 'bilag';

export interface OperatorKiQuestionTurn {
  role: 'user' | 'assistant';
  text: string;
}

export interface OperatorKiQuestion {
  number: number;
  surface: KiQuestionSurface;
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
  created_at: string;
}

export interface OperatorKiQuestionsView {
  total_7d: number;
  total_30d: number;
  by_surface: Record<string, number>;
  by_outcome: Record<string, number>;
  items: OperatorKiQuestion[];
}

export const listOperatorKiQuestions = (
  key: string,
  options: {
    surface?: KiQuestionSurface | 'all';
    outcome?: string;
    q?: string;
    limit?: number;
  } = {},
): Promise<OperatorKiQuestionsView> => {
  const params = new URLSearchParams();
  if (options.surface && options.surface !== 'all') params.set('surface', options.surface);
  if (options.outcome) params.set('outcome', options.outcome);
  if (options.q && options.q.trim() !== '') params.set('q', options.q.trim());
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  const query = params.toString();
  return request<OperatorKiQuestionsView>(
    `${DRIFT}/ki-sporsmal${query === '' ? '' : `?${query}`}`,
    asOperator(key),
  );
};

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

// --- KI: levels, plans, subscriptions, invoices, file reading, and chat -----------

/**
 * The four levels beside every KI text box, cheapest first. `free` is unlimited
 * for every company with KI on; `medium` and `thinking` require an active KI plan
 * with weekly quota left; `ultra` runs on Google Cloud Vertex AI in the EU and
 * requires `KI Pro` or `KI Ekspert`. A paid level asked for without eligibility
 * falls back gracefully with a warning, never refused.
 */
export type KiLevel = 'free' | 'medium' | 'thinking' | 'ultra';

/** A KI plan available for monthly subscription (or one-off Mollie checkout). */
export interface KiPlan {
  code: string;
  name: string;
  /** Kroner, decimal strings like every amount. */
  price_excl_vat: string;
  vat: string;
  price_incl_vat: string;
  quota_label: string;
  summary: string;
  includes_ultra?: boolean;
  ehf_monthly_limit?: number | null;
}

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

/** Activate or switch the company's monthly invoiced KI subscription (owner only). */
export const setKiSubscription = (
  companyId: number,
  plan: string,
  billingEmail?: string | null,
  termsAccepted = true,
): Promise<KiSubscriptionActivation> =>
  json<KiSubscriptionActivation>(`/api/v1/companies/${companyId}/ki/abonnement`, 'PUT', {
    plan,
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
 * box. Uses Løynd's Norwegian extractor/vision model (with local PDF fallback),
 * stores nothing, and counts against no weekly quota.
 */
export const readKiFile = (companyId: number, file: File): Promise<ReadKiFileResult> => {
  const form = new FormData();
  form.append('file', file);
  return request(`/api/v1/companies/${companyId}/ki/les`, { method: 'POST', body: form });
};

// --- Front-page KI intent router ---------------------------------------------------

export type KiRouteActionKind =
  | 'inline_answer'
  | 'ki_chat'
  | 'faktura_fyll'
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
  ki_level: KiLevel | null;
  notices: string[];
  tilbud: TilbudPrefill | null;
  kontantstrom: KontantstromPrefill | null;
  manuelt_bilag: ManueltBilagPrefill | null;
}

export interface KiRouteStreamHandlers {
  onStatus?: (status: KiStatusEvent) => void;
  onThinking?: (text: string) => void;
  onDelta?: (text: string) => void;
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
    throw new ApiError(0, 'Fikk ikke lest svaret fra serveren.', 'network');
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
      'Svaret ble avbrutt før det ble ferdig. Prøv igjen.',
      'ki_stream_incomplete',
    );
  }
  if (scope !== null) {
    assertCompanyScope(scope, state.decision);
  }
  return state.decision;
};

// --- KI Chat -----------------------------------------------------------------------

export interface KiChatThreadSummary {
  id: number;
  title: string;
  message_count: number;
  preview: string | null;
  created_at: string;
  updated_at: string;
}

export type ChatPdfDisplayMode = 'forhandsvisning' | 'nedlasting';

export type ChatPdfKind = 'dokument' | 'rapport';

export interface ChatPdfDocument {
  document_id: number | null;
  title: string;
  subtitle: string | null;
  filename: string;
  display_mode: ChatPdfDisplayMode;
  doc_kind: ChatPdfKind;
  page_count: number;
  byte_size: number;
}

export interface KiChatMessage {
  id: number;
  role: 'user' | 'assistant' | string;
  content: string;
  thinking?: string | null;
  level: KiLevel | null;
  requested_level: KiLevel | null;
  notices: string[];
  charts: Chart[];
  documents?: ChatPdfDocument[];
  attachments?: KiChatAttachmentSummary[];
  created_at: string;
}

export interface KiChatThreadDetail {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
  messages: KiChatMessage[];
}

export interface KiChatTurn {
  thread: KiChatThreadSummary;
  user_message: KiChatMessage;
  assistant_message: KiChatMessage;
  ki_level: KiLevel;
  notices: string[];
}

export interface KiChatStreamStart {
  thread_id: number;
  thread_title: string;
  user_message: KiChatMessage;
  ki_level: KiLevel;
  reads_books?: boolean;
}

export type KiChatSurface = 'chat' | 'help';

export interface KiChatContextOptions {
  /** Optional site-relative Myntos path the user is currently viewing (e.g. `/faktura/`). */
  currentPage?: string;
  /** Optional UI surface (`help` for the help window / Kontohjelp, `chat` for full KI chat). */
  surface?: KiChatSurface;
  /** Optional extracted file context attached to this user message. */
  attachments?: KiChatAttachmentInput[];
}

export interface KiChatStreamHandlers extends KiChatContextOptions {
  onStart?: (info: KiChatStreamStart) => void;
  onStatus?: (status: KiStatusEvent) => void;
  onThinking?: (text: string) => void;
  onDelta?: (text: string) => void;
  onReset?: () => void;
  onChart?: (chart: Chart) => void;
  onDocument?: (doc: ChatPdfDocument) => void;
}

export interface KiChatInitialTurn {
  user_content: string;
  assistant_content: string;
  level?: KiLevel | null;
  requested_level?: KiLevel | null;
  thinking?: string | null;
  notices?: string[];
  user_attachments?: KiChatAttachmentInput[];
}

export interface CreateKiChatThreadOptions {
  title?: string;
  initial_turn?: KiChatInitialTurn;
}

export const listKiChatThreads = (companyId: number): Promise<KiChatThreadSummary[]> =>
  request<KiChatThreadSummary[]>(`/api/v1/companies/${companyId}/ki/samtaler`);

export const createKiChatThread = (
  companyId: number,
  options?: string | CreateKiChatThreadOptions,
): Promise<KiChatThreadDetail> => {
  const payload =
    typeof options === 'string' ? { title: options } : options !== undefined ? options : {};
  return json<KiChatThreadDetail>(`/api/v1/companies/${companyId}/ki/samtaler`, 'POST', payload);
};

export const getKiChatThread = (
  companyId: number,
  threadId: number,
): Promise<KiChatThreadDetail> =>
  request<KiChatThreadDetail>(`/api/v1/companies/${companyId}/ki/samtaler/${threadId}`);

export const deleteKiChatThread = (companyId: number, threadId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/ki/samtaler/${threadId}`, { method: 'DELETE' });

/** Direct attachment download URL for an AI-generated PDF inside a KI chat thread. */
export const kiChatDocumentPdfUrl = (
  companyId: number,
  threadId: number,
  documentId: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/ki/samtaler/${threadId}/dokumenter/${documentId}/pdf`;

/**
 * Fetch an AI-generated chat PDF as a verified `application/pdf` Blob for
 * inline preview inside the chat window (docs/frontend-conventions.md).
 *
 * Refuses with `WrongCompanyError` if `companyId` disagrees with the active
 * company, and returns `null` unless the response is genuinely `application/pdf`
 * so an object URL can never frame HTML on the page's origin.
 */
export const fetchKiChatDocumentPdf = async (
  companyId: number,
  threadId: number,
  documentId: number,
  signal?: AbortSignal,
): Promise<Blob | null> => {
  const path = `/api/v1/companies/${companyId}/ki/samtaler/${threadId}/dokumenter/${documentId}/pdf`;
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
      signal,
    });
    const type = response.headers.get('Content-Type') ?? '';
    if (!response.ok || !type.startsWith('application/pdf')) return null;
    return await response.blob();
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    return null;
  }
};

/**
 * Send a chat question and stream the assistant's reply over Server-Sent Events.
 * Refusals (404, 409, 502) arrive as `ApiError` before the stream opens.
 */
export const streamKiChatMessage = async (
  companyId: number,
  threadId: number,
  content: string,
  level: KiLevel,
  handlers: KiChatStreamHandlers = {},
  signal?: AbortSignal,
): Promise<KiChatTurn> => {
  const path = `/api/v1/companies/${companyId}/ki/samtaler/${threadId}/meldinger/strom`;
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

  const payload: Record<string, unknown> = { content, level };
  if (handlers.currentPage !== undefined && handlers.currentPage.trim() !== '') {
    payload.current_page = handlers.currentPage;
  }
  if (handlers.surface !== undefined) {
    payload.surface = handlers.surface;
  }
  if (handlers.attachments !== undefined && handlers.attachments.length > 0) {
    payload.attachments = handlers.attachments;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      credentials: 'include',
      ...withLanguageInit({
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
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
    const text = await response.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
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
    throw new ApiError(0, 'Fikk ikke lest svaret fra serveren.', 'network');
  }

  const state: { doneTurn: KiChatTurn | null; failure: string | null } = {
    doneTurn: null,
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
    if (name === 'start') handlers.onStart?.(payload as KiChatStreamStart);
    else if (name === 'status') handlers.onStatus?.(payload as KiStatusEvent);
    else if (name === 'tenker') handlers.onThinking?.((payload as { tekst: string }).tekst);
    else if (name === 'delta') handlers.onDelta?.((payload as { tekst: string }).tekst);
    else if (name === 'nullstill') handlers.onReset?.();
    else if (name === 'diagram') handlers.onChart?.(payload as Chart);
    else if (name === 'dokument') handlers.onDocument?.(payload as ChatPdfDocument);
    else if (name === 'ferdig') state.doneTurn = payload as KiChatTurn;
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
  if (state.doneTurn === null) {
    throw new ApiError(502, 'Svaret ble avbrutt før det ble ferdig. Prøv igjen.', 'ki_stream_incomplete');
  }
  if (scope !== null) {
    assertCompanyScope(scope, state.doneTurn);
    assertCompanyScope(scope, state.doneTurn.thread);
  }
  return state.doneTurn;
};

// --- Analyse: the chart spec (backend/src/myntos/domain/analyse/charts.py) -----------

/**
 * How a chart is drawn. A dataset names the views it may be drawn as, and the
 * backend refuses any other combination before it sends one.
 */
export type ChartView = 'kolonner' | 'linje' | 'smultring' | 'stolper' | 'tabell' | 'tall';

export type ChartUnit = 'kr' | 'prosent' | 'antall';

/**
 * `hoved` is the period being looked at, `sammenligning` the same dates a
 * year earlier, drawn quieter behind it; `serie` is one of several equal
 * series (income, costs and result side by side).
 */
export type ChartSeriesRole = 'hoved' | 'sammenligning' | 'serie';

export interface ChartAxis {
  kind: 'maned' | 'dato' | 'kategori';
  /** `YYYY-MM` when `kind` is `maned`, `YYYY-MM-DD` when `kind` is `dato`. */
  labels: string[];
}

export interface ChartSeries {
  key: string;
  /** «2026», «Samme tid i fjor», «Inntekter». */
  label: string;
  role: ChartSeriesRole;
  /**
   * One per x label. `null` is a month with no books, which is not the same as
   * a month that came to zero: a company that started in May has no January,
   * and a zero column would read as a bad January.
   */
  values: Array<string | null>;
}

export interface ChartSlice {
  key: string;
  label: string;
  value: string;
  /** A fraction of the whole (`"0.38"`). The backend lets «Andre» absorb the rounding, so they sum to 1. */
  share: string;
}

/**
 * One chart, whoever asked for it: the default page picks datasets in code, a
 * model picks a dataset, a view and a period, and the backend fills the
 * numbers either way. It carries no colour, font or markup; `lib/charts.ts`
 * draws it with the site's tokens.
 *
 * Amounts are decimal strings, as everywhere in the API. With `unit: 'prosent'`
 * a value is a fraction like `share` (`"0.125"` is 12,5 %).
 */
export interface Chart {
  /** Unique in its response; used for aria ids and anchors. */
  id: string;
  view: ChartView;
  /** Bokmål, at most 60 characters. */
  title: string;
  /** One sentence under the chart, at most 200 characters. */
  caption: string | null;
  unit: ChartUnit;
  /** `kolonner` and `linje` have one; the views over slices do not. */
  x: ChartAxis | null;
  /** At most four, on `kolonner` and `linje`; `tabell` may use them instead of slices. */
  series: ChartSeries[];
  /** `smultring` (at most six), `stolper` (at most ten), or `tabell`. */
  slices: ChartSlice[] | null;
  /** The whole the slices are parts of, or the one value a `tall` shows. */
  total: string | null;
  /** Whether `kolonner` series stack vertically per month rather than standing side by side (WP6). */
  stacked?: boolean;
  /** Where the numbers came from. */
  dataset: { name: string; params: Record<string, string> };
}

// --- Analyse: the figures (optional `myntos-ki` plugin responses) --------------------

export interface AnalysisPeriod {
  /** ISO dates, both included. */
  fra: string;
  til: string;
}

export interface AnalysisTotals {
  inntekter: string;
  kostnader: string;
  /** Before tax: accounts 83-89 are out. */
  resultat: string;
}

export interface AnalysisKeyFigures extends AnalysisTotals {
  /** The same dates a year earlier, or null when there is nothing to compare with. */
  forrige: AnalysisTotals | null;
}

/** A KI reading going on now, started by this request or an earlier one (WP5b). */
export interface AnalysisReading {
  id: number;
  status: 'queued' | 'running';
  /** «Venter på tur» or «Leser bilagene», in bokmål; null before the first step. */
  step: string | null;
  /** Vouchers read so far, of `total`. */
  done: number;
  total: number;
}

/**
 * Per side, the share of the period's amount on lines KI has given a `hva`,
 * as a decimal string rounded down to two places ("0.89" is not yet 90 %),
 * or null for a side that comes to nothing.
 */
export interface AnalysisCoverage {
  inntekter: string | null;
  kostnader: string | null;
}

export interface AnalysisKi {
  /** Null when nothing is being read, or when the period is read already. */
  lesing: AnalysisReading | null;
  dekning: AnalysisCoverage;
}

/**
 * The default Analyse page in one answer. Every number is the books', and
 * no model wrote any of it: `tekst` is fixed templates over the figures.
 * With KI on, KI's tags may choose which slice a line goes in (WP5b).
 */
export interface AnalysisFigures {
  periode: AnalysisPeriod;
  /**
   * Null when not asked for, or when the books do not cover every month of
   * the same dates a year earlier: a comparison with a year the company was
   * only partly in Myntos for would mislead.
   */
  sammenligning: AnalysisPeriod | null;
  /** Income and costs as the income statement counts them, not the bank. */
  grunnlag: 'regnskap';
  /** The last voucher's date, or null for books with nothing in them yet. */
  bokfort_til: string | null;
  nokkeltall: AnalysisKeyFigures;
  /** Two to four bokmål sentences, to be shown as text. */
  tekst: string[];
  /**
   * Income per month, costs per month, income split, costs split, in that
   * order. A side KI has read to 90 % is split by `hva` (`*_per_hva`).
   */
  diagrammer: Chart[];
  /** Null when the company's KI is off: nothing read, splits by account. */
  ki: AnalysisKi | null;
}

export interface AnalysisQuery {
  /** Both or neither; without them the backend reads this year so far, in Norway. */
  fra?: string;
  til?: string;
  sammenlign: boolean;
}

/** Income, costs and result before tax for a period, with sentences and four charts. */
export const getAnalysis = (companyId: number, query: AnalysisQuery): Promise<AnalysisFigures> => {
  const params = new URLSearchParams({ sammenlign: String(query.sammenlign) });
  if (query.fra !== undefined) params.set('fra', query.fra);
  if (query.til !== undefined) params.set('til', query.til);
  return request<AnalysisFigures>(`/api/v1/companies/${companyId}/analyse?${params.toString()}`);
};

/** One piece of KI's background work for a company, as `GET …/analyse/kjoringer/{id}` answers it. */
export interface AnalysisRun {
  id: number;
  type: 'merking' | 'dyp' | 'revisor' | 'rydding';
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled';
  step: string | null;
  done: number;
  total: number;
  /** The level asked for: always `free` for the reading «Analyse» starts. */
  niva: string;
  periode: AnalysisPeriod | null;
  notices: string[];
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  /** Why a `failed` run stopped, for the code to read; never shown as it is. */
  error_code: string | null;
  /** Finished report id once a `dyp` or `revisor` run has ended `done`, else null (WP6). */
  report_id?: number | null;
}

/** How far a run has come; 404 for one that is not this company's. */
export const getAnalysisRun = (companyId: number, runId: number): Promise<AnalysisRun> =>
  request<AnalysisRun>(`/api/v1/companies/${companyId}/analyse/kjoringer/${runId}`);

// --- Analyse: «Dyp KI-analyse» and «KI-revisor» runs and reports (WP6/WP7) ----------

export interface AnalysisStale {
  nye_bilag: number;
}

export interface AnalysisReportSummary {
  id: number;
  run_id: number;
  type: 'dyp' | 'revisor';
  periode: AnalysisPeriod;
  /** The level that answered (`free`, `medium`, `thinking`). */
  niva: string;
  requested_level: string;
  overskrift: string;
  created_at: string;
  utdatert: AnalysisStale | null;
}

export interface AnalysisReportSection {
  tittel: string;
  tekst: string;
  diagram: Chart | null;
}

export interface AnalysisReportSuggestion {
  tittel: string;
  tekst: string;
}

export type RevisorSeverity = 'viktig' | 'se-pa' | 'trolig-ok';

export interface RevisorFinding {
  kode: string;
  emne: string;
  kilde: 'kontroll' | 'ki';
  alvor: RevisorSeverity;
  min_alvor: RevisorSeverity | null;
  tittel: string;
  forklaring: string;
  hva_gjore: string;
  bilag: string[];
  avvist: boolean;
  avvist_merknad: string | null;
  avvist_tidspunkt: string | null;
}

export interface DismissedFinding {
  kode: string;
  emne: string;
  tittel: string;
  merknad: string | null;
  avvist_tidspunkt: string;
  bilag: string[];
}

export interface AnalysisReport extends AnalysisReportSummary {
  sammendrag: string;
  avsnitt: AnalysisReportSection[];
  forslag: AnalysisReportSuggestion[];
  /** Verbatim D1 disclaimer for `revisor` reports, null for `dyp`. */
  forbehold?: string | null;
  /** Grouped findings for `revisor` reports, empty for `dyp`. */
  funn?: RevisorFinding[];
  /** Previously dismissed findings excluded from this `revisor` run. */
  avviste_funn?: DismissedFinding[];
}

export interface StartAnalysisRequest {
  type: 'dyp' | 'revisor' | 'rydding';
  fra?: string;
  til?: string;
  niva?: KiLevel;
}

export interface StartAnalysisResult {
  /** Queued or running job (HTTP 202), else null. */
  kjoring: AnalysisRun | null;
  /** Cached report when the exact packet already had one at this level or higher (HTTP 200). */
  rapport: AnalysisReport | null;
}

/** Start a deep KI analysis or KI-revisor run, or return a cached report with 0 tokens. */
export const startAnalysis = (
  companyId: number,
  body: StartAnalysisRequest,
): Promise<StartAnalysisResult> =>
  json<StartAnalysisResult>(`/api/v1/companies/${companyId}/analyse/kjoringer`, 'POST', body);

/** Stop an active analysis run before its next step or batch. */
export const cancelAnalysisRun = (companyId: number, runId: number): Promise<AnalysisRun> =>
  request<AnalysisRun>(`/api/v1/companies/${companyId}/analyse/kjoringer/${runId}/avbryt`, {
    method: 'POST',
  });

export interface AnalysisReportsList {
  rapporter: AnalysisReportSummary[];
  /** Most recent active deep or revisor run, so a reopened page resumes showing progress. */
  aktiv_kjoring?: AnalysisRun | null;
  /** All active deep and revisor runs for this company, newest first. */
  aktive_kjoringer?: AnalysisRun[];
}

/** List finished analysis reports for this company, newest first. */
export const listAnalysisReports = (
  companyId: number,
  type?: 'dyp' | 'revisor',
): Promise<AnalysisReportsList> => {
  const query = type !== undefined ? `?type=${encodeURIComponent(type)}` : '';
  return request<AnalysisReportsList>(
    `/api/v1/companies/${companyId}/analyse/rapporter${query}`,
  );
};

/** Read one finished report, with live charts or live finding dismissals hydrated from the books. */
export const getAnalysisReport = (companyId: number, reportId: number): Promise<AnalysisReport> =>
  request<AnalysisReport>(`/api/v1/companies/${companyId}/analyse/rapporter/${reportId}`);

export interface DismissFindingRequest {
  kode: string;
  emne: string;
  merknad?: string | null;
}

export interface UndoDismissFindingRequest {
  kode: string;
  emne: string;
}

export interface FindingDismissalResult {
  kode: string;
  emne: string;
  avvist: boolean;
  merknad: string | null;
  avvist_tidspunkt: string | null;
}

/** Dismiss a KI-revisor finding («Dette er riktig») so future reviews skip it. */
export const dismissAnalysisFinding = (
  companyId: number,
  body: DismissFindingRequest,
): Promise<FindingDismissalResult> =>
  json<FindingDismissalResult>(`/api/v1/companies/${companyId}/analyse/funn/avvis`, 'POST', body);

/** Undo a finding dismissal so future KI-revisor runs include it again. */
export const undoAnalysisFindingDismissal = (
  companyId: number,
  body: UndoDismissFindingRequest,
): Promise<FindingDismissalResult> =>
  json<FindingDismissalResult>(`/api/v1/companies/${companyId}/analyse/funn/angre`, 'POST', body);

export interface DeletedKiData {
  cancelled_runs: number;
  line_tags: number;
  finding_dismissals: number;
  reports: number;
  voucher_analyses: number;
  tags: number;
  runs: number;
  total: number;
}

/** Delete every stored KI analysis row for this company without touching ledger vouchers. */
export const deleteCompanyKiAnalysisData = (companyId: number): Promise<DeletedKiData> =>
  request<DeletedKiData>(`/api/v1/companies/${companyId}/analyse/ki-data`, {
    method: 'DELETE',
  });

// --- Altinn 3 systembruker -------------------------------------------------------

export interface SystemUserItem {
  id: number;
  system_id: string;
  status: string;
  approved: boolean;
  resources: string[];
  access_packages: string[];
  confirm_url: string | null;
  requested_at: string;
  checked_at: string | null;
  approved_at: string | null;
}

export interface SystemUserStatus {
  company_id: number;
  available: boolean;
  approved: boolean;
  system_id: string | null;
  system_user: SystemUserItem | null;
  resource_labels: Record<string, string>;
}

export const getSystemUserStatus = (companyId: number): Promise<SystemUserStatus> =>
  request<SystemUserStatus>(`/api/v1/companies/${companyId}/altinn/systembruker`);

export const createSystemUserRequest = (
  companyId: number,
  resources?: string[],
): Promise<SystemUserStatus> =>
  json<SystemUserStatus>(
    `/api/v1/companies/${companyId}/altinn/systembruker`,
    'POST',
    resources ? { resources } : {},
  );

export const refreshSystemUserStatus = (companyId: number): Promise<SystemUserStatus> =>
  request<SystemUserStatus>(`/api/v1/companies/${companyId}/altinn/systembruker/oppdater`, {
    method: 'POST',
  });

// --- Aksjeeierbok og aksjonærregisteroppgaven (RF-1086) --------------------------

export interface AksjonaerFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

export interface ShareClassSnapshot {
  shares: number;
  par_value: string;
  share_capital: string;
  paid_in_capital: string;
  paid_in_premium: string;
}

export interface ShareEventLine {
  id: number;
  shareholder_id: number;
  shareholder_name: string;
  role: 'mottaker' | 'avgiver';
  shares: number;
  amount: string | null;
  paid_in_premium: string | null;
  withholding_tax: string | null;
  withholding_tax_rate: number | null;
  withholding_tax_country: string | null;
  counterparty_national_id_masked: string | null;
  counterparty_orgnr: string | null;
}

export interface ShareEvent {
  id: number;
  company_id: number;
  share_class_id: number;
  share_class_code: string;
  event_type: string;
  subtype: string | null;
  event_date: string;
  description: string | null;
  total_shares: number | null;
  par_value_after: string | null;
  total_amount: string | null;
  premium_amount: string | null;
  amount_per_share: string | null;
  details?: Record<string, unknown> | null;
  lines: ShareEventLine[];
}

export interface ShareholderHolding {
  shareholder_id: number;
  kind: 'person' | 'selskap' | 'utenlandsk';
  name: string;
  national_id_masked: string | null;
  has_national_id: boolean;
  orgnr: string | null;
  foreign_id: string | null;
  country_code: string;
  is_own_shares: boolean;
  opening_shares: number;
  closing_shares: number;
  ownership_percent: string;
  dividends_total: string;
}

export interface ShareClassYear {
  id: number;
  company_id: number;
  code: string;
  name: string;
  isin: string | null;
  opening_year: number | null;
  opening_shares: number;
  opening_par_value: string;
  opening_share_capital: string;
  opening_paid_in_capital: string;
  opening_paid_in_premium: string;
  opening: ShareClassSnapshot;
  closing: ShareClassSnapshot;
  liquidated: boolean;
  blocked: boolean;
  findings: AksjonaerFinding[];
  shareholders: ShareholderHolding[];
}

export interface ShareClass {
  id: number;
  company_id: number;
  code: string;
  name: string;
  isin: string | null;
  opening_year: number | null;
  opening_shares: number;
  opening_par_value: string;
  opening_share_capital: string;
  opening_paid_in_capital: string;
  opening_paid_in_premium: string;
}

export interface Shareholder {
  id: number;
  company_id: number;
  kind: 'person' | 'selskap' | 'utenlandsk';
  name: string;
  national_id_masked: string | null;
  has_national_id: boolean;
  orgnr: string | null;
  foreign_id: string | null;
  address: string | null;
  postal_code: string | null;
  city: string | null;
  country_code: string;
  email: string | null;
  is_own_shares: boolean;
  opening_holdings: Record<string, number>;
}

export interface AksjonaerFilingDocument {
  document_type: string;
  filename: string;
  content_type: string;
  byte_size: number;
  fetched_at: string;
}

export interface AksjonaerFiling {
  id: number;
  company_id: number;
  share_class_id: number | null;
  share_class_code: string;
  year: number;
  status: 'sendt' | 'bekreftet' | 'feilet';
  underskjema_count: number;
  hovedskjema_id: string | null;
  leveranse_referanse: string | null;
  dialog_id: string | null;
  forsendelse_id: string | null;
  contact_email: string | null;
  contact_name: string | null;
  findings: AksjonaerFinding[];
  submitted_at: string;
  error: string | null;
  documents: AksjonaerFilingDocument[];
}

export interface AksjonaerCodes {
  share_classes: Record<string, string>;
  utbytte_subtypes: Record<string, string>;
  emisjon_subtypes: Record<string, string>;
  overdragelse_subtypes: Record<string, string>;
  fondsemisjon_subtypes: Record<string, string>;
  kapitalforhoyelse_palydende_subtypes: Record<string, string>;
  kapitalnedsettelse_subtypes: Record<string, string>;
  likvidasjon_subtypes: Record<string, string>;
  fusjon_tilgang_subtypes: Record<string, string>;
  fisjon_tilgang_subtypes: Record<string, string>;
  fusjon_avgang_subtypes: Record<string, string>;
  fisjon_avgang_subtypes: Record<string, string>;
  utfisjonering_subtypes: Record<string, string>;
  klasseendring_subtypes: Record<string, string>;
  tilbakebetaling_kapital_subtypes: Record<string, string>;
}

export interface RegisterRoleCandidate {
  name: string;
  role_code: string;
  role_description: string;
  group: string;
  orgnr: string | null;
  kind: 'person' | 'selskap';
}

export interface RegisterPrefill {
  fetched_at: string;
  established_on: string | null;
  registered_in_foretaksregisteret_on: string | null;
  share_capital: string | null;
  currency: string | null;
  shares: number | null;
  par_value: string | null;
  par_value_exact: boolean;
  newly_founded_in_year: boolean;
  role_candidates: RegisterRoleCandidate[];
}

export interface AksjonaerYear {
  company_id: number;
  company_name: string;
  orgnr: string | null;
  organisation_form: string | null;
  year: number;
  submission_available: boolean;
  systembruker_approved: boolean;
  contact_email_default: string | null;
  contact_name_default: string | null;
  company_opening_capital: string;
  company_closing_capital: string;
  ledger_share_capital: string | null;
  classes: ShareClassYear[];
  shareholders: Shareholder[];
  events: ShareEvent[];
  findings: AksjonaerFinding[];
  blocked: boolean;
  filings: AksjonaerFiling[];
  codes: AksjonaerCodes;
  register_prefill: RegisterPrefill | null;
}

export interface AksjonaerPrefillResult {
  company_id: number;
  year: number;
  oppgave_status: string | null;
  share_classes_imported: number;
  shareholders_imported: number;
}

export interface RegisterPrefillImportResult {
  company_id: number;
  year: number;
  register_prefill: RegisterPrefill;
  share_class_created: boolean;
  share_class: ShareClass | null;
}

export interface ShareClassPayload {
  code?: string;
  name?: string;
  isin?: string | null;
  clear_isin?: boolean;
  opening_year?: number | null;
  clear_opening_year?: boolean;
  opening_shares?: number;
  opening_par_value?: string;
  opening_share_capital?: string;
  opening_paid_in_capital?: string;
  opening_paid_in_premium?: string;
}

export interface ShareholderPayload {
  kind?: 'person' | 'selskap' | 'utenlandsk';
  name?: string;
  national_id?: string | null;
  orgnr?: string | null;
  foreign_id?: string | null;
  address?: string | null;
  postal_code?: string | null;
  city?: string | null;
  country_code?: string;
  email?: string | null;
  is_own_shares?: boolean;
  opening_holdings?: Record<number, number>;
}

export interface ShareEventLinePayload {
  shareholder_id: number;
  role?: 'mottaker' | 'avgiver';
  shares?: number;
  amount?: string | null;
  paid_in_premium?: string | null;
  withholding_tax?: string | null;
  withholding_tax_rate?: number | null;
  withholding_tax_country?: string | null;
  counterparty_national_id?: string | null;
  counterparty_orgnr?: string | null;
}

export interface ShareEventPayload {
  share_class_id: number;
  event_type: string;
  subtype?: string | null;
  event_date: string;
  description?: string | null;
  total_shares?: number | null;
  par_value_after?: string | null;
  total_amount?: string | null;
  premium_amount?: string | null;
  amount_per_share?: string | null;
  details?: Record<string, unknown> | null;
  lines: ShareEventLinePayload[];
}

export const getAksjonaer = (companyId: number, year?: number): Promise<AksjonaerYear> => {
  const query = year !== undefined ? `?aar=${year}` : '';
  return request<AksjonaerYear>(`/api/v1/companies/${companyId}/aksjonaer${query}`);
};

export const createShareClass = (
  companyId: number,
  payload: ShareClassPayload,
): Promise<ShareClass> =>
  json<ShareClass>(`/api/v1/companies/${companyId}/aksjonaer/aksjeklasser`, 'POST', payload);

export const updateShareClass = (
  companyId: number,
  shareClassId: number,
  payload: ShareClassPayload,
): Promise<ShareClass> =>
  json<ShareClass>(
    `/api/v1/companies/${companyId}/aksjonaer/aksjeklasser/${shareClassId}`,
    'PATCH',
    payload,
  );

export const deleteShareClass = (companyId: number, shareClassId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/aksjonaer/aksjeklasser/${shareClassId}`, {
    method: 'DELETE',
  });

export const createShareholder = (
  companyId: number,
  payload: ShareholderPayload,
): Promise<Shareholder> =>
  json<Shareholder>(`/api/v1/companies/${companyId}/aksjonaer/aksjonaerer`, 'POST', payload);

export const updateShareholder = (
  companyId: number,
  shareholderId: number,
  payload: ShareholderPayload,
): Promise<Shareholder> =>
  json<Shareholder>(
    `/api/v1/companies/${companyId}/aksjonaer/aksjonaerer/${shareholderId}`,
    'PATCH',
    payload,
  );

export const deleteShareholder = (companyId: number, shareholderId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/aksjonaer/aksjonaerer/${shareholderId}`, {
    method: 'DELETE',
  });

export const createShareEvent = (
  companyId: number,
  payload: ShareEventPayload,
): Promise<ShareEvent> =>
  json<ShareEvent>(`/api/v1/companies/${companyId}/aksjonaer/hendelser`, 'POST', payload);

export const deleteShareEvent = (companyId: number, eventId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/aksjonaer/hendelser/${eventId}`, {
    method: 'DELETE',
  });

export const importAksjonaerPrefill = (
  companyId: number,
  year: number,
): Promise<AksjonaerPrefillResult> =>
  json<AksjonaerPrefillResult>(`/api/v1/companies/${companyId}/aksjonaer/prefill`, 'POST', {
    aar: year,
  });

export const fetchAksjonaerFromRegister = (
  companyId: number,
  year: number,
  createShareClass = false,
): Promise<RegisterPrefillImportResult> =>
  json<RegisterPrefillImportResult>(
    `/api/v1/companies/${companyId}/aksjonaer/hent-fra-register`,
    'POST',
    {
      aar: year,
      opprett_aksjeklasse: createShareClass,
    },
  );

export const importAksjonaerXml = (
  companyId: number,
  year: number,
  files: readonly File[],
): Promise<AksjonaerPrefillResult> => {
  const form = new FormData();
  form.append('aar', String(year));
  for (const file of files) form.append('files', file);
  return request<AksjonaerPrefillResult>(
    `/api/v1/companies/${companyId}/aksjonaer/importer-xml`,
    { method: 'POST', body: form },
  );
};

export const sendAksjonaer = (
  companyId: number,
  payload: {
    aar: number;
    share_class_id?: number | null;
    contact_email?: string | null;
    contact_name?: string | null;
    contact_role?: string | null;
    contact_phone?: string | null;
    bekreftet: boolean;
  },
): Promise<AksjonaerFiling> =>
  json<AksjonaerFiling>(`/api/v1/companies/${companyId}/aksjonaer/send`, 'POST', payload);

export const aksjonaerXmlUrl = (
  companyId: number,
  year: number,
  klasse: string,
  skjema: 'hovedskjema' | 'underskjema',
  aksjonaerId?: number,
): string => {
  const params = new URLSearchParams({ aar: String(year), klasse, skjema });
  if (aksjonaerId !== undefined) params.set('aksjonaer_id', String(aksjonaerId));
  return `${API_BASE_URL}/api/v1/companies/${companyId}/aksjonaer/xml?${params.toString()}`;
};

export const aksjonaerDocumentUrl = (
  companyId: number,
  filingId: number,
  documentType: string,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aksjonaer/innsendinger/${filingId}/dokument?type=${encodeURIComponent(documentType)}`;

export const aksjeeierbokPdfUrl = (companyId: number, year: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aksjonaer/aksjeeierbok.pdf?aar=${year}`;

// --- Årsregnskap til Regnskapsregisteret (RR-0002) --------------------------------

export interface AarsregnskapFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

export interface AarsregnskapLine {
  key: string;
  label: string;
  kind: 'post' | 'sum';
  section: string;
  orid_current: number | null;
  orid_prior: number | null;
  current: number;
  prior: number | null;
  note_ref: string | null;
  editable_prior: boolean;
  accounts?: string[];
}

export interface AarsregnskapAccountAssignment {
  account_number: string;
  description: string;
  statement: 'resultat' | 'balanse';
  default_key: string;
  mapped_key: string;
  is_custom: boolean;
  amount: number;
}

export interface AarsregnskapLineOption {
  key: string;
  label: string;
}

export interface AarsregnskapPriorImportResult {
  source: string;
  source_year: number | null;
  lines_imported: number;
  notes: string[];
  overview: AarsregnskapOverview;
}

export interface AarsregnskapShareholderSummary {
  name: string;
  shares: number;
  ownership_percent: string;
  share_class: string;
}

export interface AarsregnskapFixedAssetNote {
  tangible_opening_cost: number;
  tangible_additions: number;
  tangible_disposals: number;
  tangible_closing_cost: number;
  tangible_year_depreciation: number;
  tangible_accumulated_depreciation: number;
  tangible_carrying_value: number;
  intangible_opening_cost: number;
  intangible_additions: number;
  intangible_disposals: number;
  intangible_closing_cost: number;
  intangible_year_depreciation: number;
  intangible_accumulated_depreciation: number;
  intangible_carrying_value: number;
}

export interface AarsregnskapCustomNote {
  tittel: string;
  tekst: string;
}

export interface AarsregnskapNotes {
  regnskapsprinsipper: string;
  usikkerhet_fortsatt_drift: boolean;
  usikkerhet_fortsatt_drift_tekst: string;
  antall_aarsverk: string;
  har_otp_plikt: boolean;
  otp_tekst: string;
  lonn_aarets: number;
  lonn_fjoraarets: number | null;
  arbeidsgiveravgift_aarets: number;
  arbeidsgiveravgift_fjoraarets: number | null;
  pensjon_aarets: number;
  pensjon_fjoraarets: number | null;
  andre_ytelser_aarets: number;
  andre_ytelser_fjoraarets: number | null;
  sum_lonnskostnad_aarets: number;
  sum_lonnskostnad_fjoraarets: number | null;
  lonnskostnad_fritekst: string;
  aksjekapital_tekst: string;
  antall_aksjer: number | null;
  paalydende: string | null;
  aksjonaerer: AarsregnskapShareholderSummary[];
  egne_aksjer_antall: number;
  anleggsmidler: AarsregnskapFixedAssetNote;
  anleggsmidler_fritekst: string;
  bundne_bankinnskudd: number;
  gjeld_over_fem_aar: number;
  pantstillelser_gjeld: number;
  pantsatte_eiendeler_verdi: number;
  garantiforpliktelser: number;
  gjeld_fritekst: string;
  laan_til_styret: number;
  laan_til_daglig_leder: number;
  sikkerhet_styret: number;
  sikkerhet_daglig_leder: number;
  laan_rentesats_styret: string | null;
  laan_rentesats_daglig_leder: string | null;
  laan_vilkaar_styret: string;
  laan_vilkaar_daglig_leder: string;
  laan_fritekst: string;
  egenkapital_ib: number;
  egenkapital_aarsresultat: number;
  egenkapital_utbytte: number;
  egenkapital_andre_endringer: number;
  egenkapital_ub: number;
  skatt_tekst: string;
  ytterligere_opplysninger: string;
  egendefinerte_noter: AarsregnskapCustomNote[];
}

export interface AarsregnskapBoardMember {
  name: string;
  role: string;
}

export interface AarsregnskapDraftSettings {
  small_company: boolean;
  is_parent: boolean;
  consolidated: boolean;
  winding_up_accounts: boolean;
  auditor_elected_out: boolean;
  prepared_by_external_accountant: boolean;
  external_accountant_assistance: boolean;
  approval_date: string | null;
  confirming_representative: string | null;
  contact_email: string | null;
  board_meeting_date: string | null;
  board_place: string | null;
  board_members: AarsregnskapBoardMember[];
  general_meeting_date: string | null;
  general_meeting_place: string | null;
  general_meeting_chair: string | null;
  general_meeting_cosigner: string | null;
  dividend_proposed: string;
  prior_year_overrides: Record<string, number>;
  account_mapping?: Record<string, string>;
}

export interface AarsregnskapFilingDocument {
  id: number;
  document_type: string;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
  fetched_at: string;
}

export type AarsregnskapFilingStatus = 'klargjort' | 'laast' | 'signert' | 'mottatt' | 'feilet';

export interface AarsregnskapFiling {
  id: number;
  year: number;
  status: AarsregnskapFilingStatus;
  auth_method: 'systembruker' | 'id_porten';
  altinn_instance_id: string | null;
  hovedskjema_data_id: string | null;
  underskjema_data_id: string | null;
  altinn_portal_url: string | null;
  content_hash: string;
  stale: boolean;
  aarsresultat: string;
  sum_eiendeler: string;
  sum_egenkapital: string;
  fastsettelsedato: string | null;
  bekreftende_representant: string | null;
  validation_issues: Record<string, unknown>[];
  findings: AarsregnskapFinding[];
  signed_by_name: string | null;
  created_at: string;
  locked_at: string | null;
  signed_at: string | null;
  receipt_received_at: string | null;
  error: string | null;
  documents: AarsregnskapFilingDocument[];
}

export interface AarsregnskapOverview {
  company_id: number;
  orgnr: string | null;
  company_name: string;
  organisation_form: string | null;
  year: number;
  start_date: string;
  end_date: string;
  year_closed: boolean;
  has_prior_year_in_books: boolean;
  uses_prior_year_overrides: boolean;
  driftsinntekter: number;
  driftsresultat: number;
  resultat_for_skatt: number;
  skattekostnad: number;
  aarsresultat: number;
  sum_anleggsmidler: number;
  sum_omlopsmidler: number;
  sum_eiendeler: number;
  sum_innskutt_egenkapital: number;
  sum_opptjent_egenkapital: number;
  sum_egenkapital: number;
  sum_langsiktig_gjeld: number;
  sum_kortsiktig_gjeld: number;
  sum_gjeld: number;
  sum_egenkapital_og_gjeld: number;
  balance_diff: number;
  rounding_adjustment: number;
  content_hash: string;
  result_lines: AarsregnskapLine[];
  disposition_lines: AarsregnskapLine[];
  balance_asset_lines: AarsregnskapLine[];
  balance_equity_liability_lines: AarsregnskapLine[];
  off_balance_lines: AarsregnskapLine[];
  account_assignments?: AarsregnskapAccountAssignment[];
  available_result_lines?: AarsregnskapLineOption[];
  available_balance_lines?: AarsregnskapLineOption[];
  draft: AarsregnskapDraftSettings;
  notes: AarsregnskapNotes;
  findings: AarsregnskapFinding[];
  blocked: boolean;
  submission_available: boolean;
  systembruker_available: boolean;
  systembruker_approved: boolean;
  id_porten_available: boolean;
  id_porten_logged_in: boolean;
  filings: AarsregnskapFiling[];
}

export interface SaveAarsregnskapDraftPayload {
  aar: number;
  small_company?: boolean;
  is_parent?: boolean;
  consolidated?: boolean;
  winding_up_accounts?: boolean;
  auditor_elected_out?: boolean;
  prepared_by_external_accountant?: boolean;
  external_accountant_assistance?: boolean;
  approval_date?: string | null;
  confirming_representative?: string | null;
  contact_email?: string | null;
  board_meeting_date?: string | null;
  board_place?: string | null;
  board_members?: AarsregnskapBoardMember[];
  general_meeting_date?: string | null;
  general_meeting_place?: string | null;
  general_meeting_chair?: string | null;
  general_meeting_cosigner?: string | null;
  dividend_proposed?: string;
  prior_year_overrides?: Record<string, number | null>;
  account_mapping?: Record<string, string | null>;
  notes?: Record<string, unknown>;
}

export const getAarsregnskap = (
  companyId: number,
  year?: number,
): Promise<AarsregnskapOverview> => {
  const query = year !== undefined ? `?aar=${year}` : '';
  return request<AarsregnskapOverview>(`/api/v1/companies/${companyId}/aarsregnskap${query}`);
};

export const saveAarsregnskapDraft = (
  companyId: number,
  payload: SaveAarsregnskapDraftPayload,
): Promise<AarsregnskapOverview> =>
  json<AarsregnskapOverview>(`/api/v1/companies/${companyId}/aarsregnskap`, 'PUT', payload);

export const fetchAarsregnskapFromBrreg = (
  companyId: number,
  year: number,
): Promise<AarsregnskapPriorImportResult> =>
  json<AarsregnskapPriorImportResult>(
    `/api/v1/companies/${companyId}/aarsregnskap/hent-brreg`,
    'POST',
    { aar: year },
  );

export const importAarsregnskapPriorFiles = (
  companyId: number,
  year: number,
  files: readonly File[],
): Promise<AarsregnskapPriorImportResult> => {
  const form = new FormData();
  form.append('aar', String(year));
  for (const file of files) form.append('files', file);
  return request<AarsregnskapPriorImportResult>(
    `/api/v1/companies/${companyId}/aarsregnskap/importer-fjoraret`,
    { method: 'POST', body: form },
  );
};

export const prepareAarsregnskapSystembruker = (
  companyId: number,
  payload: {
    aar: number;
    aarsresultat: number;
    sum_eiendeler: number;
    bekreftet: boolean;
    laas?: boolean;
    legg_ved_pdf?: boolean;
  },
): Promise<AarsregnskapFiling> =>
  json<AarsregnskapFiling>(`/api/v1/companies/${companyId}/aarsregnskap/klargjor`, 'POST', payload);

export const sendAarsregnskapIdPorten = (
  companyId: number,
  payload: {
    aar: number;
    aarsresultat: number;
    sum_eiendeler: number;
    bekreftet: boolean;
    laas?: boolean;
    signer_direkte?: boolean;
    legg_ved_pdf?: boolean;
  },
): Promise<AarsregnskapFiling> =>
  json<AarsregnskapFiling>(`/api/v1/companies/${companyId}/aarsregnskap/send`, 'POST', payload);

export const signAarsregnskapFiling = (
  companyId: number,
  filingId: number,
  payload: { bekreftet: boolean; sjekk_endringer?: boolean },
): Promise<AarsregnskapFiling> =>
  json<AarsregnskapFiling>(
    `/api/v1/companies/${companyId}/aarsregnskap/innsendinger/${filingId}/signer`,
    'POST',
    payload,
  );

export const refreshAarsregnskapStatus = (
  companyId: number,
  filingId: number,
): Promise<AarsregnskapFiling> =>
  request<AarsregnskapFiling>(
    `/api/v1/companies/${companyId}/aarsregnskap/innsendinger/${filingId}/status`,
    { method: 'POST' },
  );

export const aarsregnskapXmlUrl = (
  companyId: number,
  year: number,
  part: 'hovedskjema' | 'underskjema',
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aarsregnskap/xml?aar=${year}&del=${part}`;

export const aarsregnskapPdfUrl = (
  companyId: number,
  year: number,
  doc: 'aarsregnskap' | 'styreprotokoll' | 'generalforsamling',
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aarsregnskap/pdf?aar=${year}&dokument=${doc}`;

export const aarsregnskapDocumentUrl = (
  companyId: number,
  filingId: number,
  documentType: string,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/aarsregnskap/innsendinger/${filingId}/dokument?type=${encodeURIComponent(documentType)}`;

// --- Periodisering (accruals) ----------------------------------------------------

export type AccrualKind = 'forskuddsbetalt_kostnad' | 'forskuddsfakturert_inntekt';
export type AccrualStatus = 'aktiv' | 'fullfort' | 'avbrutt' | 'reversert';
export type InstallmentStatus = 'planlagt' | 'bokfort' | 'avbrutt' | 'reversert';

export interface AccrualPreviewPayload {
  kind: AccrualKind;
  description: string;
  total_amount: string;
  result_account_number: string;
  balance_account_number?: string | null;
  start_month: string;
  months: number;
  for_omklassifisering?: boolean;
  reclassification_date?: string | null;
  source_transaction_id?: number | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  note?: string | null;
}

export interface AccrualCreatePayload extends AccrualPreviewPayload {
  bokfor_forfalte?: boolean;
}

export interface PlannedInstallment {
  installment_no: number;
  period_year: number;
  period_month: number;
  posting_date: string;
  amount: string;
}

export interface PreviewWarning {
  code: string;
  blocking: boolean;
  message: string;
}

export interface ReclassificationPreview {
  posting_date: string;
  debit_account_number: string;
  debit_account_description: string;
  credit_account_number: string;
  credit_account_description: string;
  amount: string;
}

export interface AccrualPreview {
  company_id: number;
  kind: AccrualKind;
  description: string;
  note: string | null;
  total_amount: string;
  result_account_number: string;
  result_account_description: string;
  balance_account_number: string;
  balance_account_description: string;
  will_create_balance_account: boolean;
  start_year: number;
  start_month: number;
  months: number;
  for_omklassifisering: boolean;
  reclassification: ReclassificationPreview | null;
  source_transaction_id: number | null;
  source_voucher_no: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  installments: PlannedInstallment[];
  warnings: PreviewWarning[];
  postable: boolean;
}

export interface AccrualInstallment {
  id: number;
  installment_no: number;
  period_year: number;
  period_month: number;
  posting_date: string;
  amount: string;
  status: InstallmentStatus;
  transaction_id: number | null;
  voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  posted_at: string | null;
  reversed_at: string | null;
}

export interface AccrualSchedule {
  company_id: number;
  id: number;
  journal: string;
  kind: AccrualKind;
  status: AccrualStatus;
  description: string;
  note: string | null;
  total_amount: string;
  result_account_number: string;
  result_account_description: string | null;
  balance_account_number: string;
  balance_account_description: string | null;
  start_year: number;
  start_month: number;
  months: number;
  for_omklassifisering: boolean;
  reclassification_date: string | null;
  reclassification_transaction_id: number | null;
  reclassification_voucher_no: string | null;
  reclassification_reversal_transaction_id: number | null;
  reclassification_reversal_voucher_no: string | null;
  source_transaction_id: number | null;
  source_voucher_no: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  posted_count: number;
  remaining_count: number;
  cancelled_count: number;
  reversed_count: number;
  due_count: number;
  posted_amount: string;
  remaining_amount: string;
  cancelled_at: string | null;
  cancel_reason: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  installments: AccrualInstallment[];
}

export interface AccrualListResponse {
  company_id: number;
  journal: string;
  default_balance_accounts: Record<string, string>;
  schedules: AccrualSchedule[];
}

export interface AccrualPostResponse {
  schedule: AccrualSchedule;
  posted_voucher_ids: number[];
  posted_voucher_nos: string[];
}

export interface AccrualReversalResponse {
  schedule: AccrualSchedule;
  reversal_voucher_ids: number[];
  reversal_voucher_nos: string[];
}

export const previewPeriodisering = (
  companyId: number,
  payload: AccrualPreviewPayload,
): Promise<AccrualPreview> =>
  json<AccrualPreview>(`/api/v1/companies/${companyId}/periodisering/forhandsvis`, 'POST', payload);

export const listPeriodisering = (
  companyId: number,
  status?: AccrualStatus,
): Promise<AccrualListResponse> => {
  const query = status ? `?status=${encodeURIComponent(status)}` : '';
  return request<AccrualListResponse>(`/api/v1/companies/${companyId}/periodisering${query}`);
};

export const getPeriodisering = (
  companyId: number,
  scheduleId: number,
): Promise<AccrualSchedule> =>
  request<AccrualSchedule>(`/api/v1/companies/${companyId}/periodisering/${scheduleId}`);

export const createPeriodisering = (
  companyId: number,
  payload: AccrualCreatePayload,
): Promise<AccrualSchedule> =>
  json<AccrualSchedule>(`/api/v1/companies/${companyId}/periodisering`, 'POST', payload);

export const postPeriodiseringInstallments = (
  companyId: number,
  scheduleId: number,
  payload: { up_to_date?: string | null; installment_ids?: number[] | null } = {},
): Promise<AccrualPostResponse> =>
  json<AccrualPostResponse>(
    `/api/v1/companies/${companyId}/periodisering/${scheduleId}/bokfor`,
    'POST',
    payload,
  );

export const cancelPeriodisering = (
  companyId: number,
  scheduleId: number,
  payload: { reason?: string | null } = {},
): Promise<AccrualSchedule> =>
  json<AccrualSchedule>(
    `/api/v1/companies/${companyId}/periodisering/${scheduleId}/avbryt`,
    'POST',
    payload,
  );

export const reversePeriodisering = (
  companyId: number,
  scheduleId: number,
  payload: {
    explanation: string;
    installment_ids?: number[] | null;
    include_reclassification?: boolean | null;
  },
): Promise<AccrualReversalResponse> =>
  json<AccrualReversalResponse>(
    `/api/v1/companies/${companyId}/periodisering/${scheduleId}/reverser`,
    'POST',
    payload,
  );

// --- Monthly period locks (periodelås) and audit log (hendelseslogg) ----------------

export interface MonthLockStatus {
  year: number;
  month: number;
  period: string;
  locked: boolean;
  locked_at: string | null;
  locked_by_name: string | null;
  unlocked_at: string | null;
  unlocked_by_name: string | null;
  last_reason: string | null;
  voucher_count: number;
}

export interface PeriodLockEvent {
  id: number;
  year: number;
  month: number;
  period: string;
  action: 'laast' | 'laast_opp' | string;
  occurred_at: string;
  actor_name: string | null;
  reason: string | null;
}

export interface PeriodLockOverview {
  company_id: number;
  year: number;
  year_closed: boolean;
  available_years: number[];
  months: MonthLockStatus[];
  events: PeriodLockEvent[];
}

export interface LockActionResponse {
  company_id: number;
  year: number;
  locked_periods: string[];
  overview: PeriodLockOverview;
}

export interface UnlockActionResponse {
  company_id: number;
  year: number;
  unlocked_period: string;
  overview: PeriodLockOverview;
}

export type AuditCategory = 'bilag' | 'periodelas' | 'arsavslutning' | 'innsending' | 'tilgang';

export interface AuditEntry {
  id: string;
  occurred_at: string;
  category: AuditCategory;
  action: string;
  reference: string | null;
  summary: string;
  reason: string | null;
  actor_name: string | null;
  via_agent_key: string | null;
}

export interface AuditLogResponse {
  company_id: number;
  total: number;
  limit: number;
  offset: number;
  fra: string | null;
  til: string | null;
  category: AuditCategory | null;
  entries: AuditEntry[];
}

export const getPeriodLocks = (companyId: number, year?: number): Promise<PeriodLockOverview> =>
  request<PeriodLockOverview>(
    `/api/v1/companies/${companyId}/periodelas${year === undefined ? '' : `?aar=${year}`}`,
  );

export const lockPeriod = (
  companyId: number,
  payload: { aar: number; maaned: number; notat?: string | null },
): Promise<LockActionResponse> =>
  json<LockActionResponse>(`/api/v1/companies/${companyId}/periodelas/laas`, 'POST', payload);

export const lockPeriodsUpTo = (
  companyId: number,
  payload: { aar: number; til_og_med_maaned: number; notat?: string | null },
): Promise<LockActionResponse> =>
  json<LockActionResponse>(`/api/v1/companies/${companyId}/periodelas/laas-til`, 'POST', payload);

export const unlockPeriod = (
  companyId: number,
  payload: { aar: number; maaned: number; begrunnelse: string },
): Promise<UnlockActionResponse> =>
  json<UnlockActionResponse>(`/api/v1/companies/${companyId}/periodelas/laas-opp`, 'POST', payload);

export const getAuditLog = (
  companyId: number,
  params?: {
    fra?: string;
    til?: string;
    type?: AuditCategory;
    limit?: number;
    offset?: number;
  },
): Promise<AuditLogResponse> =>
  request<AuditLogResponse>(
    `/api/v1/companies/${companyId}/hendelseslogg${queryString({
      fra: params?.fra,
      til: params?.til,
      type: params?.type,
      limit: params?.limit === undefined ? undefined : String(params.limit),
      offset: params?.offset === undefined ? undefined : String(params.offset),
    })}`,
  );

export const auditLogCsvUrl = (
  companyId: number,
  params?: { fra?: string; til?: string; type?: AuditCategory },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/hendelseslogg/csv${queryString({
    fra: params?.fra,
    til: params?.til,
    type: params?.type,
  })}`;

// --- Revocable iCal (.ics) deadline subscription feed -------------------------------

export interface CalendarFeedStatus {
  company_id: number;
  active: boolean;
  created_at: string | null;
  rotated_at: string | null;
}

export interface CalendarFeedCreated extends CalendarFeedStatus {
  feed_url: string;
}

export const getCalendarFeedStatus = (companyId: number): Promise<CalendarFeedStatus> =>
  request<CalendarFeedStatus>(`/api/v1/companies/${companyId}/frister/kalender`);

export const createOrRotateCalendarFeed = (companyId: number): Promise<CalendarFeedCreated> =>
  request<CalendarFeedCreated>(`/api/v1/companies/${companyId}/frister/kalender`, {
    method: 'POST',
  });

export const revokeCalendarFeed = (companyId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/frister/kalender`, { method: 'DELETE' });

// --- Meldinger (Altinn Dialogporten) og krav og betalinger (Skatteetaten) -----------

export interface KravItem {
  krav_id: string | null;
  kravtype: string;
  beskrivelse: string;
  periode: string | null;
  opprinnelig_belop: string;
  gjenstaaende_belop: string;
  renter_belop: string;
  gebyr_belop: string;
  forfallsdato: string | null;
  kid: string | null;
  kontonummer: string | null;
  status: string;
}

export interface BetalingItem {
  betaling_id: string | null;
  retning: 'innbetaling' | 'utbetaling';
  dato: string | null;
  belop: string;
  beskrivelse: string;
  kid: string | null;
  kontonummer: string | null;
  status: string | null;
}

export interface TilgodeItem {
  tilgode_id: string | null;
  beskrivelse: string;
  belop: string;
  periode: string | null;
  status: string | null;
}

export interface KravOgBetalinger {
  company_id: number;
  tilgjengelig: boolean;
  status: 'ok' | 'ikke_konfigurert' | 'mangler_systembruker' | 'ingen_tilgang_pilot' | 'utilgjengelig';
  status_melding: string | null;
  pilot_merknad: string;
  systembruker_godkjent: boolean;
  fra_dato: string;
  til_dato: string;
  hentet_tidspunkt: string | null;
  sum_utestaaende: string;
  sum_forfalt: string;
  sum_renter: string;
  sum_tilgode: string;
  sum_innbetalinger: string;
  sum_utbetalinger: string;
  netto_saldo: string;
  krav: KravItem[];
  betalinger: BetalingItem[];
  tilgode: TilgodeItem[];
}

export interface DialogGuiAction {
  id: string | null;
  title: string;
  url: string;
  priority: string | null;
  action: string | null;
}

export interface DialogAttachment {
  id: string | null;
  display_name: string;
  url: string | null;
  media_type: string | null;
}

export interface DialogTransmission {
  id: string | null;
  type: string;
  created_at: string | null;
  sender_name: string | null;
  title: string;
  summary: string | null;
  attachments: DialogAttachment[];
}

export interface DialogSummary {
  dialog_id: string;
  org: string;
  service_resource: string;
  party: string;
  title: string;
  summary: string | null;
  sender_name: string;
  status: string;
  extended_status: string | null;
  created_at: string | null;
  updated_at: string | null;
  due_at: string | null;
  has_unopened_content: boolean;
  is_unread: boolean;
  from_service_owner_transmissions_count: number;
  altinn_url: string;
}

export interface DialogerList {
  company_id: number;
  tilgjengelig: boolean;
  status: 'ok' | 'ikke_konfigurert' | 'mangler_systembruker' | 'utilgjengelig';
  status_melding: string | null;
  systembruker_godkjent: boolean;
  altinn_innboks_url: string;
  items: DialogSummary[];
  has_next_page: boolean;
  continuation_token: string | null;
}

export interface DialogDetail extends DialogSummary {
  company_id: number;
  additional_info: string | null;
  transmissions: DialogTransmission[];
  attachments: DialogAttachment[];
  gui_actions: DialogGuiAction[];
}

export const getKravOgBetalinger = (
  companyId: number,
  params?: { fraDato?: string; tilDato?: string },
): Promise<KravOgBetalinger> =>
  request<KravOgBetalinger>(
    `/api/v1/companies/${companyId}/skatt/krav-og-betalinger${queryString({
      fra_dato: params?.fraDato,
      til_dato: params?.tilDato,
    })}`,
  );

export const listAltinnDialoger = (
  companyId: number,
  params?: {
    org?: string;
    status?: string;
    sok?: string;
    limit?: number;
    continuationToken?: string;
  },
): Promise<DialogerList> =>
  request<DialogerList>(
    `/api/v1/companies/${companyId}/altinn/dialoger${queryString({
      org: params?.org,
      status: params?.status,
      sok: params?.sok,
      limit: params?.limit === undefined ? undefined : String(params.limit),
      continuation_token: params?.continuationToken,
    })}`,
  );

export const getAltinnDialog = (companyId: number, dialogId: string): Promise<DialogDetail> =>
  request<DialogDetail>(
    `/api/v1/companies/${companyId}/altinn/dialoger/${encodeURIComponent(dialogId)}`,
  );

// --- Multi-client overview and Altinn client delegations ---------------------------

export interface ClientDeadline {
  title: string;
  due_date: string;
  overdue: boolean;
  kind: string;
}

export interface ClientOverviewRow {
  company_id: number;
  name: string;
  orgnr: string | null;
  organisation_form: string | null;
  role: string;
  verified: boolean;
  system_user_approved: boolean;
  next_deadline: ClientDeadline | null;
  overdue_deadlines_count: number;
  unbooked_incoming_count: number;
  open_receivables_count: number;
  overdue_receivables_count: number;
  open_payables_count: number;
  overdue_payables_count: number;
  last_voucher_date: string | null;
  locked_through: string | null;
  has_logo?: boolean;
  logo_version?: string | null;
}

export interface ClientOverviewSummary {
  company_count: number;
  overdue_deadlines_total: number;
  unbooked_incoming_total: number;
  unverified_companies_count: number;
  open_receivables_total: number;
  overdue_receivables_total: number;
  open_payables_total: number;
  overdue_payables_total: number;
}

export interface ClientOverview {
  today: string;
  summary: ClientOverviewSummary;
  clients: ClientOverviewRow[];
}

export const getClientOverview = (sok?: string): Promise<ClientOverview> =>
  request<ClientOverview>(`/api/v1/klienter${queryString({ sok })}`);

export interface AltinnDelegatedClient {
  orgnr: string;
  name: string;
  unit_type: string | null;
  provider_name: string | null;
  provider_orgnr: string | null;
  access_packages: string[];
  roles: string[];
  already_in_myntos: boolean;
  company_id: number | null;
}

export const listAltinnClients = (): Promise<AltinnDelegatedClient[]> =>
  request<AltinnDelegatedClient[]>('/api/v1/skatt/altinn/klienter');

// --- Landbruk ENK tax cards (jordbrukskonto, tømmerkonto, jordbruksfradrag) ---------

export interface JordbrukskontoState {
  aktiv: boolean;
  inngaaende_saldo: string;
  overfoert_fra_drift: string;
  grunnlag: string;
  lovfestet_sats: string;
  min_sats: string;
  max_sats: string;
  valgt_sats: string;
  inntektsfoering: string;
  fradragsfoering: string;
  utgaaende_saldo: string;
  skattemessig_effekt: string;
}

export interface ToemmerkontoState {
  aktiv: boolean;
  inngaaende_saldo: string;
  overfoert_fra_skogbruk: string;
  grunnlag: string;
  lovfestet_sats: string;
  min_sats: string;
  max_sats: string;
  valgt_sats: string;
  inntektsfoering: string;
  fradragsfoering: string;
  utgaaende_saldo: string;
  skattemessig_effekt: string;
}

export interface JordbruksfradragRates {
  year: number;
  bunnfradrag: string;
  tilleggssats_prosent: string;
  maksimalt_fradrag: string;
  kilde: string;
}

export interface JordbruksfradragState {
  vilkaar_oppfylt: boolean;
  grunnlag_fra_regnskap: string;
  grunnlag_overstyrt: string | null;
  grunnlag: string;
  grunnlag_kilde: string;
  satser: JordbruksfradragRates;
  satser_publisert: boolean;
  totalt_fradrag: string;
  ektefelle_andel_prosent: string;
  innehaver_andel_prosent: string;
  innehaver_fradrag: string;
  ektefelle_fradrag: string;
}

export interface FarmTaxCardState {
  company_id: number;
  year: number;
  allowed: boolean;
  refusal: string | null;
  saved: boolean;
  driftsenhet: string;
  kommunenummer: string | null;
  regnskapsresultat: string;
  jordbrukskonto: JordbrukskontoState;
  toemmerkonto: ToemmerkontoState;
  jordbruksfradrag: JordbruksfradragState;
  updated_at: string | null;
}

export interface FarmTaxCardUpdatePayload {
  aar: number;
  driftsenhet?: string | null;
  kommunenummer?: string | null;
  jordbrukskonto_aktiv: boolean;
  jordbruk_inngaaende_saldo: string;
  jordbruk_overfoert_fra_drift: string;
  jordbruk_sats?: string | null;
  toemmerkonto_aktiv: boolean;
  toemmer_inngaaende_saldo: string;
  toemmer_overfoert_fra_skogbruk: string;
  toemmer_sats?: string | null;
  jordbruksfradrag_vilkaar_oppfylt: boolean;
  jordbruksfradrag_grunnlag_overstyrt?: string | null;
  ektefelle_andel_prosent: string;
}

export const getFarmTaxCard = (companyId: number, year: number): Promise<FarmTaxCardState> =>
  request<FarmTaxCardState>(`/api/v1/companies/${companyId}/landbruk/skattekort?aar=${year}`);

export const updateFarmTaxCard = (
  companyId: number,
  payload: FarmTaxCardUpdatePayload,
): Promise<FarmTaxCardState> =>
  json<FarmTaxCardState>(`/api/v1/companies/${companyId}/landbruk/skattekort`, 'PUT', payload);

// --- Budgets and budget vs. actual (budsjett) ---------------------------------------

export interface EligibleBudgetAccount {
  account_number: string;
  description: string;
  side: 'inntekt' | 'kostnad';
  group_key: string;
  group_label: string;
  is_active: boolean;
}

export interface BudgetGroupMeta {
  key: string;
  label: string;
  side: 'inntekt' | 'kostnad';
}

export interface BudgetRow {
  account_number: string;
  description: string;
  side: 'inntekt' | 'kostnad';
  group_key: string;
  group_label: string;
  maneder: string[];
  arsbelop: string;
}

export interface VarianceFigure {
  budsjett: string;
  regnskap: string;
  avvik_kr: string;
  avvik_prosent: string | null;
  gunstig: boolean;
}

export interface VarianceTotals {
  inntekter: VarianceFigure;
  kostnader: VarianceFigure;
  resultat: VarianceFigure;
}

export interface MonthlyVariance {
  maned: number;
  label: string;
  inntekter: VarianceFigure;
  kostnader: VarianceFigure;
  resultat: VarianceFigure;
}

export interface AccountVariance {
  account_number: string;
  description: string;
  side: 'inntekt' | 'kostnad';
  group_key: string;
  hittil: VarianceFigure;
  ar: VarianceFigure;
  maneder: VarianceFigure[];
}

export interface GroupVariance {
  key: string;
  label: string;
  side: 'inntekt' | 'kostnad';
  hittil: VarianceFigure;
  ar: VarianceFigure;
  maneder: VarianceFigure[];
  kontoer: AccountVariance[];
}

export interface BudgetComparisonResponse {
  company_id: number;
  year: number;
  name: string;
  notes: string | null;
  tom_maned: number;
  hittil: VarianceTotals;
  ar: VarianceTotals;
  maneder: MonthlyVariance[];
  grupper: GroupVariance[];
  diagrammer: Chart[];
}

// --- Quotes and order confirmations (tilbud og ordrebekreftelse) ------------

export type QuoteKind = 'tilbud' | 'ordrebekreftelse';
export type QuoteStatus = 'utkast' | 'sendt' | 'akseptert' | 'avslatt' | 'utlopt' | 'fakturert';
export type QuoteStatusAction = 'sendt' | 'akseptert' | 'avslatt' | 'utlopt' | 'ordrebekreftelse';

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

export const getQuote = (companyId: number, quoteId: number): Promise<QuoteResponse> =>
  request<QuoteResponse>(`/api/v1/companies/${companyId}/tilbud/${quoteId}`);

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

// --- Travel claims, employee outlays, and ENK kjørebok (reise) ---------------------

export type TravelClaimType = 'reiseregning' | 'utlegg' | 'kjorebok';
export type TravelClaimStatus = 'utkast' | 'godkjent' | 'bokfort' | 'utbetalt' | 'reversert';
export type TravelRateScheme = 'skatteetaten_trekkfri' | 'statens_sats';
export type TravelItemKind = 'kjoring' | 'diett' | 'nattillegg' | 'utlegg';
export type TravelDiettType =
  | 'dag_6_12'
  | 'dag_over_12'
  | 'over_hotell'
  | 'over_hybel_uten_kok'
  | 'over_hybel_med_kok'
  | 'langtransport';

export interface TravelDiettRate {
  code: TravelDiettType;
  label: string;
  tax_free: string;
  statens: string;
  excess: string;
}

export interface TravelRatesResponse {
  company_id: number;
  year: number;
  provisional: boolean;
  is_enk: boolean;
  km_tax_free: string;
  km_statens: string;
  km_excess: string;
  km_passenger_supplement: string;
  km_trailer_supplement: string;
  km_off_road_supplement: string;
  enk_km_cap: string;
  nattillegg_ulegitimert: string;
  meal_deduction_breakfast: string;
  meal_deduction_lunch: string;
  meal_deduction_dinner: string;
  diett: TravelDiettRate[];
}

export interface VehicleKmStatus {
  vehicle_reg: string | null;
  booked_km: string;
  draft_km: string;
  booked_amount: string;
  cap_km: string;
  remaining_km: string;
  percent_used: string;
  approaching_cap: boolean;
  cap_reached: boolean;
}

export interface KjorebokStatusResponse {
  company_id: number;
  year: number;
  is_enk: boolean;
  km_rate: string;
  cap_km: string;
  total_booked_km: string;
  total_draft_km: string;
  total_booked_amount: string;
  vehicles: VehicleKmStatus[];
}

export interface TravelClaimItemPayload {
  item_kind: TravelItemKind;
  occurred_on: string;
  description?: string;
  from_place?: string | null;
  to_place?: string | null;
  vehicle_reg?: string | null;
  km?: string | null;
  passengers?: number;
  trailer?: boolean;
  off_road?: boolean;
  diett_type?: TravelDiettType | null;
  quantity?: number;
  breakfast_covered?: boolean;
  lunch_covered?: boolean;
  dinner_covered?: boolean;
  gross_amount?: string | null;
  tax_code?: string | null;
  account_number?: string | null;
}

export interface CreateTravelClaimPayload {
  claim_type: TravelClaimType;
  claimant_name: string;
  employee_id?: number | null;
  title: string;
  purpose?: string | null;
  departure_at?: string | null;
  return_at?: string | null;
  destination?: string | null;
  rate_scheme?: TravelRateScheme;
  items: TravelClaimItemPayload[];
}

export interface UpdateTravelClaimPayload {
  claimant_name?: string | null;
  employee_id?: number | null;
  clear_employee_id?: boolean;
  title?: string | null;
  purpose?: string | null;
  departure_at?: string | null;
  return_at?: string | null;
  destination?: string | null;
  rate_scheme?: TravelRateScheme | null;
  items?: TravelClaimItemPayload[] | null;
}

export interface TravelClaimAttachment {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
}

export interface TravelClaimItem {
  id: number;
  line_no: number;
  item_kind: TravelItemKind;
  occurred_on: string;
  description: string;
  from_place: string | null;
  to_place: string | null;
  vehicle_reg: string | null;
  km: string | null;
  passengers: number;
  trailer: boolean;
  off_road: boolean;
  diett_type: TravelDiettType | null;
  quantity: number;
  breakfast_covered: boolean;
  lunch_covered: boolean;
  dinner_covered: boolean;
  gross_amount: string;
  tax_code: string | null;
  account_number: string;
  tax_free_amount: string;
  taxable_amount: string;
}

export interface TravelClaim {
  company_id: number;
  id: number;
  claim_number: number;
  claim_type: TravelClaimType;
  status: TravelClaimStatus;
  journal: string;
  employee_id: number | null;
  payroll_run_id: number | null;
  claimant_name: string;
  title: string;
  purpose: string | null;
  departure_at: string | null;
  return_at: string | null;
  destination: string | null;
  rate_scheme: TravelRateScheme;
  total_amount: string;
  tax_free_amount: string;
  taxable_amount: string;
  transaction_id: number | null;
  voucher_no: string | null;
  payout_transaction_id: number | null;
  payout_voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  payout_reversal_transaction_id: number | null;
  payout_reversal_voucher_no: string | null;
  approved_by_id: number | null;
  approved_by_name: string | null;
  approved_at: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  items: TravelClaimItem[];
  attachments: TravelClaimAttachment[];
}

export interface TravelClaimListResponse {
  company_id: number;
  journal: string;
  is_enk: boolean;
  claims: TravelClaim[];
}

export interface TravelClaimActionResponse {
  company_id: number;
  claim: TravelClaim;
  voucher_ids: number[];
  voucher_nos: string[];
}

export const getTravelRates = (companyId: number, year?: number): Promise<TravelRatesResponse> =>
  request<TravelRatesResponse>(
    `/api/v1/companies/${companyId}/reise/satser${year !== undefined ? `?aar=${year}` : ''}`,
  );

export const getKjorebokStatus = (
  companyId: number,
  year?: number,
): Promise<KjorebokStatusResponse> =>
  request<KjorebokStatusResponse>(
    `/api/v1/companies/${companyId}/reise/kjorebok/status${year !== undefined ? `?aar=${year}` : ''}`,
  );

export const listTravelClaims = (
  companyId: number,
  filters?: { claim_type?: TravelClaimType; status?: TravelClaimStatus; year?: number },
): Promise<TravelClaimListResponse> => {
  const params = new URLSearchParams();
  if (filters?.claim_type) params.set('type', filters.claim_type);
  if (filters?.status) params.set('status', filters.status);
  if (filters?.year !== undefined) params.set('aar', String(filters.year));
  const query = params.toString();
  return request<TravelClaimListResponse>(
    `/api/v1/companies/${companyId}/reise${query ? `?${query}` : ''}`,
  );
};

export const getTravelClaim = (companyId: number, claimId: number): Promise<TravelClaim> =>
  request<TravelClaim>(`/api/v1/companies/${companyId}/reise/${claimId}`);

export const createTravelClaim = (
  companyId: number,
  payload: CreateTravelClaimPayload,
): Promise<TravelClaim> => json<TravelClaim>(`/api/v1/companies/${companyId}/reise`, 'POST', payload);

export const updateTravelClaim = (
  companyId: number,
  claimId: number,
  payload: UpdateTravelClaimPayload,
): Promise<TravelClaim> =>
  json<TravelClaim>(`/api/v1/companies/${companyId}/reise/${claimId}`, 'PATCH', payload);

export const deleteTravelClaim = (companyId: number, claimId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/reise/${claimId}`, { method: 'DELETE' });

export const approveTravelClaim = (companyId: number, claimId: number): Promise<TravelClaim> =>
  json<TravelClaim>(`/api/v1/companies/${companyId}/reise/${claimId}/godkjenn`, 'POST', {});

export const bookTravelClaim = (
  companyId: number,
  claimId: number,
  postingDate?: string | null,
): Promise<TravelClaimActionResponse> =>
  json<TravelClaimActionResponse>(`/api/v1/companies/${companyId}/reise/${claimId}/bokfor`, 'POST', {
    posting_date: postingDate ?? null,
  });

export const payoutTravelClaim = (
  companyId: number,
  claimId: number,
  payload: { paid_on?: string | null; payment_method?: 'bank' | 'kontant' } = {},
): Promise<TravelClaimActionResponse> =>
  json<TravelClaimActionResponse>(
    `/api/v1/companies/${companyId}/reise/${claimId}/utbetal`,
    'POST',
    payload,
  );

export const reverseTravelClaim = (
  companyId: number,
  claimId: number,
  explanation: string,
): Promise<TravelClaimActionResponse> =>
  json<TravelClaimActionResponse>(
    `/api/v1/companies/${companyId}/reise/${claimId}/reverser`,
    'POST',
    { explanation },
  );

export const travelClaimPdfUrl = (companyId: number, claimId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/reise/${claimId}/pdf`;

export const uploadTravelClaimReceipt = (
  companyId: number,
  claimId: number,
  file: File,
): Promise<TravelClaimAttachment> => {
  const form = new FormData();
  form.append('file', file);
  return request<TravelClaimAttachment>(`/api/v1/companies/${companyId}/reise/${claimId}/vedlegg`, {
    method: 'POST',
    body: form,
  });
};

// --- Time tracking, projects and re-invoicing (timer og prosjekter) ----------------

export interface TimeProjectSummary {
  total_hours: string;
  billable_hours: string;
  unbilled_hours: string;
  billed_hours: string;
  unbilled_hours_amount: string;
  unbilled_expenses_total: string;
  unbilled_amount: string;
  budget_hours_remaining: string | null;
  unbilled_entry_count: number;
  unbilled_expense_count: number;
}

export interface TimeProject {
  id: number;
  company_id: number;
  code: string;
  name: string;
  party_id: number | null;
  party_name: string | null;
  dimension_value_id: number | null;
  dimension_label: string | null;
  default_hourly_rate: string;
  default_tax_code: string;
  budget_hours: string | null;
  active: boolean;
  created_at: string;
  summary: TimeProjectSummary;
}

export interface CreateTimeProjectPayload {
  code?: string | null;
  name: string;
  party_id?: number | null;
  dimension_value_id?: number | null;
  default_hourly_rate?: string;
  default_tax_code?: string | null;
  budget_hours?: string | null;
  active?: boolean;
}

export interface UpdateTimeProjectPayload {
  code?: string;
  name?: string;
  party_id?: number | null;
  dimension_value_id?: number | null;
  default_hourly_rate?: string;
  default_tax_code?: string;
  budget_hours?: string | null;
  active?: boolean;
}

export interface TimeEntry {
  id: number;
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  user_id: number | null;
  user_name: string | null;
  worked_on: string;
  hours: string;
  hourly_rate: string;
  amount: string;
  billable: boolean;
  activity: string;
  description: string;
  invoiced_document_id: number | null;
  invoiced_at: string | null;
  created_at: string;
}

export interface CreateTimeEntryPayload {
  project_id: number;
  worked_on: string;
  hours: string;
  hourly_rate?: string | null;
  billable?: boolean;
  activity: string;
  description?: string;
}

export interface UpdateTimeEntryPayload {
  worked_on?: string;
  hours?: string;
  hourly_rate?: string;
  billable?: boolean;
  activity?: string;
  description?: string;
}

export interface RebillExpense {
  id: number;
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  transaction_pk: number | null;
  description: string;
  cost_amount: string;
  markup_percent: string;
  billable_amount: string;
  tax_code: string;
  invoiced_document_id: number | null;
  invoiced_at: string | null;
  created_at: string;
}

export interface CreateRebillExpensePayload {
  project_id: number;
  transaction_pk?: number | null;
  description: string;
  cost_amount: string;
  markup_percent?: string;
  tax_code?: string | null;
}

export type TimeInvoiceGroupBy = 'aktivitet' | 'linje';

export interface InvoiceProjectPayload {
  group_by?: TimeInvoiceGroupBy;
  entry_ids?: number[] | null;
  expense_ids?: number[] | null;
  include_expenses?: boolean;
  include_outlay_attachments?: boolean;
  party_id?: number | null;
  delivery_date?: string | null;
  due_date?: string | null;
  note?: string | null;
}

export interface InvoiceProjectResult {
  company_id: number;
  document_id: number;
  status: string;
  buyer_name: string;
  project_id: number;
  project_code: string;
  project_name: string;
  billed_entry_count: number;
  billed_hours: string;
  billed_expense_count: number;
  net_total: string;
  vat_total: string;
  gross_total: string;
  line_count: number;
  attached_receipt_count?: number;
}

export const listTimeProjects = (
  companyId: number,
  options?: { activeOnly?: boolean },
): Promise<TimeProject[]> => {
  const query = options?.activeOnly ? '?active_only=true' : '';
  return request<TimeProject[]>(`/api/v1/companies/${companyId}/timer/prosjekter${query}`);
};

export const getTimeProjectOverview = (
  companyId: number,
  projectId: number,
): Promise<TimeProject> =>
  request<TimeProject>(`/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/oversikt`);

export const createTimeProject = (
  companyId: number,
  payload: CreateTimeProjectPayload,
): Promise<TimeProject> =>
  json<TimeProject>(`/api/v1/companies/${companyId}/timer/prosjekter`, 'POST', payload);

export const updateTimeProject = (
  companyId: number,
  projectId: number,
  payload: UpdateTimeProjectPayload,
): Promise<TimeProject> =>
  json<TimeProject>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}`,
    'PATCH',
    payload,
  );

export const deleteTimeProject = (companyId: number, projectId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/timer/prosjekter/${projectId}`, {
    method: 'DELETE',
  });

export const billTimeProject = (
  companyId: number,
  projectId: number,
  payload: InvoiceProjectPayload = {},
): Promise<InvoiceProjectResult> =>
  json<InvoiceProjectResult>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/fakturer`,
    'POST',
    payload,
  );

export const listTimeEntries = (
  companyId: number,
  options?: { projectId?: number; unbilledOnly?: boolean; billableOnly?: boolean },
): Promise<TimeEntry[]> => {
  const params = new URLSearchParams();
  if (options?.projectId !== undefined) params.set('project_id', String(options.projectId));
  if (options?.unbilledOnly) params.set('ufakturert_only', 'true');
  if (options?.billableOnly) params.set('billable_only', 'true');
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request<TimeEntry[]>(`/api/v1/companies/${companyId}/timer/registreringer${suffix}`);
};

export const createTimeEntry = (
  companyId: number,
  payload: CreateTimeEntryPayload,
): Promise<TimeEntry> =>
  json<TimeEntry>(`/api/v1/companies/${companyId}/timer/registreringer`, 'POST', payload);

export const updateTimeEntry = (
  companyId: number,
  entryId: number,
  payload: UpdateTimeEntryPayload,
): Promise<TimeEntry> =>
  json<TimeEntry>(`/api/v1/companies/${companyId}/timer/registreringer/${entryId}`, 'PATCH', payload);

export const deleteTimeEntry = (companyId: number, entryId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/timer/registreringer/${entryId}`, {
    method: 'DELETE',
  });

export const listRebillExpenses = (
  companyId: number,
  options?: { projectId?: number; unbilledOnly?: boolean },
): Promise<RebillExpense[]> => {
  const params = new URLSearchParams();
  if (options?.projectId !== undefined) params.set('project_id', String(options.projectId));
  if (options?.unbilledOnly) params.set('ufakturert_only', 'true');
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request<RebillExpense[]>(`/api/v1/companies/${companyId}/timer/viderefakturering${suffix}`);
};

export const createRebillExpense = (
  companyId: number,
  payload: CreateRebillExpensePayload,
): Promise<RebillExpense> =>
  json<RebillExpense>(`/api/v1/companies/${companyId}/timer/viderefakturering`, 'POST', payload);

export const deleteRebillExpense = (companyId: number, expenseId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/timer/viderefakturering/${expenseId}`, {
    method: 'DELETE',
  });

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
  | 'periodelas.endret';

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
  limit = 50,
): Promise<WebhookDelivery[]> =>
  request<WebhookDelivery[]>(
    `/api/v1/companies/${companyId}/webhooks/${webhookId}/leveringer?limit=${limit}`,
  );

export const retryWebhookDelivery = (
  companyId: number,
  webhookId: number,
  deliveryId: number,
): Promise<WebhookDelivery> =>
  request<WebhookDelivery>(
    `/api/v1/companies/${companyId}/webhooks/${webhookId}/leveringer/${deliveryId}/send-pa-nytt`,
    { method: 'POST' },
  );

// --- Payroll (lønn) and A-melding (A02/A03/A07) ----------------------------------------

export interface PayrollSettings {
  company_id: number;
  underenhet_orgnr: string | null;
  aga_zone: string;
  aga_beregningsregel: string;
  aga_rate: string;
  default_feriepenger_rate: string;
  otp_rate: string;
  otp_provider_name: string | null;
  otp_provider_orgnr: string | null;
  default_payday_day: number;
  show_manual_tax_withholding?: boolean;
  skatteetaten_payment_account: string;
  pii_configured: boolean;
  skattekort_available: boolean;
  systembruker_skattekort_klar: boolean;
  updated_at: string;
}

export interface UpdatePayrollSettingsPayload {
  underenhet_orgnr?: string | null;
  aga_zone: string;
  aga_beregningsregel: string;
  default_feriepenger_rate: string;
  otp_rate: string;
  otp_provider_name?: string | null;
  otp_provider_orgnr?: string | null;
  default_payday_day: number;
  show_manual_tax_withholding?: boolean;
}

export interface Employment {
  id: number;
  employee_id: number;
  arbeidsforhold_id: string;
  employment_type: string;
  start_date: string;
  end_date: string | null;
  end_reason: string | null;
  occupation_code: string;
  fte_percent: string;
  hours_per_week: string;
  salary_type: string;
  monthly_salary: string;
  remuneration_type: string;
  working_time_scheme: string;
  is_primary: boolean;
}

export interface Employee {
  id: number;
  employee_number: string | null;
  full_name: string;
  email: string | null;
  bank_account: string | null;
  fnr_masked: string;
  birth_date: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  country_code: string;
  feriepenger_rate: string | null;
  skattekort_type: string;
  skattekort_year: number | null;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  skattekort_frikort_belop: string | null;
  skattekort_frikort_brukt: string;
  skattekort_source: string | null;
  skattekort_fetched_at: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
  is_active: boolean;
  employments: Employment[];
}

export interface CreateEmployeePayload {
  full_name: string;
  fnr: string;
  employee_number?: string | null;
  email?: string | null;
  bank_account?: string | null;
  birth_date?: string | null;
  address_line?: string | null;
  postal_code?: string | null;
  city?: string | null;
  country_code?: string;
  feriepenger_rate?: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
}

export interface UpdateEmployeePayload {
  full_name?: string | null;
  employee_number?: string | null;
  email?: string | null;
  bank_account?: string | null;
  birth_date?: string | null;
  address_line?: string | null;
  postal_code?: string | null;
  city?: string | null;
  country_code?: string | null;
  feriepenger_rate?: string | null;
  clear_feriepenger_rate?: boolean;
  extra_tax_amount?: string | null;
  clear_extra_tax_amount?: boolean;
  extra_tax_min_percent?: string | null;
  clear_extra_tax_min_percent?: boolean;
  is_active?: boolean | null;
}

export interface ManualSkattekortPayload {
  skattekort_type: string;
  year: number;
  tabellnummer?: string | null;
  prosent?: string | null;
  frikort_belop?: string | null;
  frikort_brukt?: string | null;
}

export interface FetchSkattekortResponse {
  year: number;
  updated_count: number;
  employees: Employee[];
}

export interface CreateEmploymentPayload {
  start_date: string;
  monthly_salary: string;
  arbeidsforhold_id?: string | null;
  employment_type?: string;
  end_date?: string | null;
  end_reason?: string | null;
  occupation_code?: string;
  fte_percent?: string;
  hours_per_week?: string;
  salary_type?: string;
  remuneration_type?: string;
  working_time_scheme?: string;
  is_primary?: boolean;
}

export interface UpdateEmploymentPayload {
  start_date?: string | null;
  monthly_salary?: string | null;
  fte_percent?: string | null;
  hours_per_week?: string | null;
  occupation_code?: string | null;
  end_date?: string | null;
  clear_end_date?: boolean;
  end_reason?: string | null;
  is_primary?: boolean | null;
}

export interface PayrollLineOverridePayload {
  employee_id: number;
  base_salary?: string | null;
  bonus?: string;
  other_taxable?: string;
  vacation_deduction?: string;
  holiday_pay_payout?: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
  target_forskuddstrekk?: string | null;
}

export interface PayrollDraftLineOverridePayload {
  employee_id: number;
  base_salary?: string | null;
  bonus?: string | null;
  other_taxable?: string | null;
  vacation_deduction?: string | null;
  holiday_pay_payout?: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
  clear_extra_tax_amount_override?: boolean;
  clear_extra_tax_min_percent_override?: boolean;
  target_forskuddstrekk?: string | null;
  clear_target_forskuddstrekk_override?: boolean;
}

export type PayrollVariableKind =
  | 'timelonn'
  | 'overtid'
  | 'bonus'
  | 'provisjon'
  | 'tillegg'
  | 'trekk';

export interface PayrollVariableLinePayload {
  employee_id: number;
  kind: PayrollVariableKind;
  description?: string;
  hours?: string | null;
  rate?: string | null;
  amount?: string | null;
  feriepenger_eligible?: boolean | null;
  is_net_deduction?: boolean;
}

export interface PayrollVariableLine {
  id: number | null;
  employee_id: number;
  kind: PayrollVariableKind;
  description: string;
  hours: string | null;
  rate: string | null;
  amount: string;
  feriepenger_eligible: boolean;
  is_net_deduction: boolean;
}

export interface ReadyTravelClaim {
  id: number;
  claim_number: number;
  claim_type: string;
  status: string;
  employee_id: number | null;
  matched_employee_id: number | null;
  matched_employee_name: string | null;
  claimant_name: string;
  title: string;
  total_amount: string;
  tax_free_amount: string;
  taxable_amount: string;
  km_total: string;
  taxable_km_excess: string;
  taxable_diett_excess: string;
  is_booked: boolean;
}

export interface LinkedTravelClaim {
  id: number;
  claim_number: number;
  claim_type: string;
  status: string;
  employee_id: number | null;
  claimant_name: string;
  title: string;
  total_amount: string;
  tax_free_amount: string;
  taxable_amount: string;
  is_booked: boolean;
}

export interface PayrollRunInputPayload {
  year: number;
  month: number;
  payday?: string | null;
  is_june_settlement?: boolean;
  halv_skatt?: boolean;
  overrides?: PayrollLineOverridePayload[];
  variable_lines?: PayrollVariableLinePayload[];
  travel_claim_ids?: number[];
}

export interface UpdatePayrollRunDraftPayload {
  payday?: string | null;
  is_june_settlement?: boolean;
  halv_skatt?: boolean;
  overrides?: PayrollDraftLineOverridePayload[];
  variable_lines?: PayrollVariableLinePayload[];
  travel_claim_ids?: number[];
}

export interface PlannedVoucherLine {
  account_number: string;
  description: string;
  debit: string;
  credit: string;
}

export interface PayrollRunLine {
  id: number;
  employee_id: number;
  employment_id: number | null;
  employee_name: string;
  fnr_masked: string;
  skattekort_type: string;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  base_salary: string;
  bonus: string;
  other_taxable: string;
  vacation_deduction: string;
  holiday_pay_payout: string;
  travel_tax_free: string;
  travel_taxable: string;
  net_deduction: string;
  gross_salary: string;
  forskuddstrekk: string;
  extra_forskuddstrekk?: string;
  extra_tax_override_amount?: string | null;
  extra_tax_override_min_percent?: string | null;
  target_forskuddstrekk_override?: string | null;
  net_pay: string;
  feriepenger_basis: string;
  feriepenger_rate: string;
  feriepenger_accrued: string;
  aga_basis: string;
  aga_amount: string;
  aga_feriepenger_accrued: string;
  otp_basis: string;
  otp_amount: string;
  has_payslip_pdf: boolean;
  variable_lines: PayrollVariableLine[];
}

export interface PayrollPreviewLine {
  employee_id: number;
  employment_id: number | null;
  employee_name: string;
  fnr_masked: string;
  skattekort_type: string;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  base_salary: string;
  bonus: string;
  other_taxable: string;
  vacation_deduction: string;
  holiday_pay_payout: string;
  travel_tax_free: string;
  travel_taxable: string;
  net_deduction: string;
  gross_salary: string;
  forskuddstrekk: string;
  extra_forskuddstrekk?: string;
  extra_tax_override_amount?: string | null;
  extra_tax_override_min_percent?: string | null;
  target_forskuddstrekk_override?: string | null;
  net_pay: string;
  feriepenger_basis: string;
  feriepenger_rate: string;
  feriepenger_accrued: string;
  aga_basis: string;
  aga_amount: string;
  aga_feriepenger_accrued: string;
  otp_basis: string;
  otp_amount: string;
  variable_lines: PayrollVariableLine[];
}

export interface PayrollPreview {
  year: number;
  month: number;
  period: string;
  payday: string;
  is_june_settlement: boolean;
  halv_skatt: boolean;
  aga_zone: string;
  aga_beregningsregel: string;
  aga_rate: string;
  otp_rate: string;
  forskuddstrekk_due_date: string;
  aga_due_date: string;
  skatteetaten_payment_account: string;
  total_gross: string;
  total_holiday_pay_payout: string;
  total_vacation_deduction: string;
  total_forskuddstrekk: string;
  total_net: string;
  total_aga: string;
  total_feriepenger_accrued: string;
  total_aga_feriepenger_accrued: string;
  total_otp: string;
  total_travel_tax_free: string;
  total_travel_taxable: string;
  total_net_deduction: string;
  lines: PayrollPreviewLine[];
  voucher_lines: PlannedVoucherLine[];
  travel_claims: LinkedTravelClaim[];
  warnings: string[];
}

export interface PayrollRun {
  id: number;
  year: number;
  month: number;
  period: string;
  payday: string;
  status: 'utkast' | 'bokfort' | 'reversert';
  is_june_settlement: boolean;
  halv_skatt: boolean;
  aga_zone: string;
  aga_beregningsregel: string;
  aga_rate: string;
  otp_rate: string;
  forskuddstrekk_due_date: string;
  aga_due_date: string;
  skatteetaten_payment_account: string;
  total_gross: string;
  total_holiday_pay_payout: string;
  total_vacation_deduction: string;
  total_forskuddstrekk: string;
  total_net: string;
  total_aga: string;
  total_feriepenger_accrued: string;
  total_aga_feriepenger_accrued: string;
  total_otp: string;
  total_travel_tax_free: string;
  total_travel_taxable: string;
  total_net_deduction: string;
  transaction_pk: number | null;
  reversal_transaction_pk: number | null;
  reversal_reason: string | null;
  created_at: string;
  posted_at: string | null;
  reversed_at: string | null;
  lines: PayrollRunLine[];
  travel_claims: LinkedTravelClaim[];
}

export type NavRefundKind = 'sykepenger' | 'foreldrepenger' | 'pleiepenger';
export type NavRefundStatus = 'registrert' | 'bokfort' | 'utbetalt' | 'reversert';

export interface NavRefundClaim {
  id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  kind: NavRefundKind;
  period_from: string;
  period_to: string;
  booked_date: string;
  paid_date: string | null;
  refund_amount: string;
  feriepenger_refund_amount: string;
  total_refund_amount: string;
  aga_rate: string;
  aga_refund_amount: string;
  status: NavRefundStatus;
  accrual_voucher_id: number | null;
  payout_voucher_id: number | null;
  reversed_by_voucher_id: number | null;
  payout_reversal_voucher_id: number | null;
  reference: string | null;
  note: string | null;
  created_at: string;
}

export interface NavRefundListResponse {
  outstanding_receivable: string;
  received_ytd: string;
  total_aga_reduction: string;
  claims: NavRefundClaim[];
}

export interface CreateNavRefundPayload {
  employee_id: number;
  kind: NavRefundKind;
  period_from: string;
  period_to: string;
  refund_amount: string;
  feriepenger_refund_amount?: string;
  aga_rate?: string | null;
  aga_refund_amount?: string | null;
  booked_date?: string | null;
  reference?: string | null;
  note?: string | null;
}

export const getPayrollSettings = (companyId: number): Promise<PayrollSettings> =>
  request<PayrollSettings>(`/api/v1/companies/${companyId}/lonn/innstillinger`);

export const updatePayrollSettings = (
  companyId: number,
  payload: UpdatePayrollSettingsPayload,
): Promise<PayrollSettings> =>
  json<PayrollSettings>(`/api/v1/companies/${companyId}/lonn/innstillinger`, 'PUT', payload);

export const listEmployees = (
  companyId: number,
  includeInactive = false,
): Promise<Employee[]> =>
  request<Employee[]>(
    `/api/v1/companies/${companyId}/lonn/ansatte${includeInactive ? '?include_inactive=true' : ''}`,
  );

export const createEmployee = (
  companyId: number,
  payload: CreateEmployeePayload,
): Promise<Employee> =>
  json<Employee>(`/api/v1/companies/${companyId}/lonn/ansatte`, 'POST', payload);

export const updateEmployee = (
  companyId: number,
  employeeId: number,
  payload: UpdateEmployeePayload,
): Promise<Employee> =>
  json<Employee>(`/api/v1/companies/${companyId}/lonn/ansatte/${employeeId}`, 'PATCH', payload);

export const setManualSkattekort = (
  companyId: number,
  employeeId: number,
  payload: ManualSkattekortPayload,
): Promise<Employee> =>
  json<Employee>(
    `/api/v1/companies/${companyId}/lonn/ansatte/${employeeId}/skattekort`,
    'PUT',
    payload,
  );

export const fetchSkattekort = (
  companyId: number,
  year: number,
  employeeIds?: number[],
): Promise<FetchSkattekortResponse> =>
  json<FetchSkattekortResponse>(`/api/v1/companies/${companyId}/lonn/skattekort/hent`, 'POST', {
    year,
    employee_ids: employeeIds ?? null,
  });

export const createEmployment = (
  companyId: number,
  employeeId: number,
  payload: CreateEmploymentPayload,
): Promise<Employment> =>
  json<Employment>(
    `/api/v1/companies/${companyId}/lonn/ansatte/${employeeId}/arbeidsforhold`,
    'POST',
    payload,
  );

export const updateEmployment = (
  companyId: number,
  employmentId: number,
  payload: UpdateEmploymentPayload,
): Promise<Employment> =>
  json<Employment>(
    `/api/v1/companies/${companyId}/lonn/arbeidsforhold/${employmentId}`,
    'PATCH',
    payload,
  );

export const listReadyTravelClaimsForPayroll = (companyId: number): Promise<ReadyTravelClaim[]> =>
  request<ReadyTravelClaim[]>(`/api/v1/companies/${companyId}/lonn/reiseregninger-klare`);

export const listPayrollRuns = (companyId: number, year?: number): Promise<PayrollRun[]> =>
  request<PayrollRun[]>(
    `/api/v1/companies/${companyId}/lonn/kjoringer${year !== undefined ? `?year=${year}` : ''}`,
  );

export const previewPayrollRun = (
  companyId: number,
  payload: PayrollRunInputPayload,
): Promise<PayrollPreview> =>
  json<PayrollPreview>(`/api/v1/companies/${companyId}/lonn/kjoringer/forhandsvis`, 'POST', payload);

export const createPayrollRun = (
  companyId: number,
  payload: PayrollRunInputPayload,
): Promise<PayrollRun> =>
  json<PayrollRun>(`/api/v1/companies/${companyId}/lonn/kjoringer`, 'POST', payload);

export const updatePayrollRun = (
  companyId: number,
  payrollRunId: number,
  payload: UpdatePayrollRunDraftPayload,
): Promise<PayrollRun> =>
  json<PayrollRun>(
    `/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}`,
    'PATCH',
    payload,
  );

export const deletePayrollRun = (companyId: number, payrollRunId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}`, {
    method: 'DELETE',
  });

export const postPayrollRun = (companyId: number, payrollRunId: number): Promise<PayrollRun> =>
  request<PayrollRun>(`/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}/bokfor`, {
    method: 'POST',
  });

export const reversePayrollRun = (
  companyId: number,
  payrollRunId: number,
  reason: string,
): Promise<PayrollRun> =>
  json<PayrollRun>(`/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}/reverser`, 'POST', {
    reason,
  });

export const payslipPdfUrl = (
  companyId: number,
  payrollRunId: number,
  payrollLineId: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}/lonnsslipp/${payrollLineId}/pdf`;

export const listNavRefunds = (
  companyId: number,
  year?: number,
): Promise<NavRefundListResponse> =>
  request<NavRefundListResponse>(
    `/api/v1/companies/${companyId}/lonn/nav-refusjon${year !== undefined ? `?year=${year}` : ''}`,
  );

export const createNavRefund = (
  companyId: number,
  payload: CreateNavRefundPayload,
): Promise<NavRefundClaim> =>
  json<NavRefundClaim>(`/api/v1/companies/${companyId}/lonn/nav-refusjon`, 'POST', payload);

export const markNavRefundPaid = (
  companyId: number,
  claimId: number,
  payload: { paid_date: string; payment_account_code?: string },
): Promise<NavRefundClaim> =>
  json<NavRefundClaim>(
    `/api/v1/companies/${companyId}/lonn/nav-refusjon/${claimId}/utbetalt`,
    'POST',
    payload,
  );

export const reverseNavRefund = (
  companyId: number,
  claimId: number,
  reason: string,
): Promise<NavRefundClaim> =>
  json<NavRefundClaim>(
    `/api/v1/companies/${companyId}/lonn/nav-refusjon/${claimId}/reverser`,
    'POST',
    { reason },
  );

export interface AmeldingSubmission {
  id: number;
  year: number;
  month: number;
  period: string;
  status: 'utkast' | 'sendt' | 'godkjent' | 'avvist' | 'feilet';
  idempotency_key: string;
  forsendelses_id: string | null;
  dialog_id: string | null;
  is_replacement: boolean;
  opplysningspliktig_orgnr: string;
  virksomhet_orgnr: string;
  total_gross: string;
  total_forskuddstrekk: string;
  total_aga: string;
  total_aga_basis: string;
  employee_count: number;
  a03_status_code: string | null;
  a03_messages: Array<{ kode?: string; alvorlighetsgrad?: string; beskrivelse?: string }> | null;
  betaling_kontonummer: string | null;
  forskuddstrekk_kid: string | null;
  forskuddstrekk_forfall: string | null;
  aga_kid: string | null;
  aga_forfall: string | null;
  error_message: string | null;
  created_at: string;
  submitted_at: string | null;
  confirmed_at: string | null;
}

export interface AmeldingOverview {
  company_id: number;
  amelding_available: boolean;
  systembruker_amelding_klar: boolean;
  systembruker_avstemming_klar: boolean;
  skatteetaten_payment_account: string;
  submissions: AmeldingSubmission[];
}

export interface AmeldingFinding {
  code: string;
  blocking: boolean;
  message: string;
}

export interface AmeldingPreview {
  company_id: number;
  company_name: string;
  year: number;
  month: number;
  period: string;
  opplysningspliktig_orgnr: string | null;
  virksomhet_orgnr: string | null;
  run_ids: number[];
  submittable: boolean;
  inntektsmottakere: Array<{
    employee_id: number;
    full_name: string;
    fnr_masked: string;
    arbeidsforhold: Array<{
      arbeidsforhold_id: string;
      employment_type: string;
      start_date: string;
      end_date: string | null;
      occupation_code: string;
      fte_percent: string;
      hours_per_week: string;
    }>;
    inntekter: Array<{
      beskrivelse: string;
      beloep: string;
      utloeser_arbeidsgiveravgift: boolean;
      inngaar_i_feriepengegrunnlag: boolean;
      trekkpliktig: boolean;
      fordel?: string;
      antall?: string | null;
    }>;
    forskuddstrekk: string;
    gross_total: string;
    holiday_pay_payout: string;
    otp_amount: string;
  }>;
  arbeidsgiveravgift: Array<{
    sone: string;
    beregningsregel: string;
    sats: string;
    avgiftsgrunnlag: string;
    beregnet_avgift: string;
  }>;
  nav_refund_aga_basis?: string;
  nav_refund_aga_amount?: string;
  total_gross: string;
  total_forskuddstrekk: string;
  total_aga_basis: string;
  total_aga: string;
  total_otp: string;
  expected_forskuddstrekk_due_date: string | null;
  expected_aga_due_date: string;
  payment_account: string;
  findings: AmeldingFinding[];
}

export interface AmeldingReconciliation {
  year: number;
  month_from: number;
  month_to: number;
  source: string;
  a07_reference: string | null;
  fetched_at: string | null;
  reported_gross: string;
  reported_forskuddstrekk: string;
  reported_aga: string;
  reported_aga_basis: string;
  ledger_5000: string;
  ledger_2600: string;
  ledger_2770: string;
  diff_gross: string;
  diff_forskuddstrekk: string;
  diff_aga: string;
  is_balanced: boolean;
  discrepancies: string[];
}

export interface SammenstillingEmployee {
  employee_id: number;
  employee_name: string;
  employee_number: string | null;
  fnr_masked: string;
  total_gross: string;
  total_holiday_pay_payout: string;
  total_vacation_deduction: string;
  total_forskuddstrekk: string;
  total_feriepenger_basis: string;
  total_feriepenger_accrued: string;
  total_otp: string;
  months_paid: number;
}

export interface SammenstillingList {
  company_id: number;
  year: number;
  employees: SammenstillingEmployee[];
}

export const getAmeldingOverview = (
  companyId: number,
  year?: number,
): Promise<AmeldingOverview> =>
  request<AmeldingOverview>(
    `/api/v1/companies/${companyId}/amelding${year !== undefined ? `?year=${year}` : ''}`,
  );

export const previewAmelding = (
  companyId: number,
  year: number,
  month: number,
): Promise<AmeldingPreview> =>
  request<AmeldingPreview>(
    `/api/v1/companies/${companyId}/amelding/forhandsvis?year=${year}&month=${month}`,
  );

export const ameldingPreviewXmlUrl = (companyId: number, year: number, month: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/amelding/xml?year=${year}&month=${month}`;

export const ameldingSubmissionXmlUrl = (companyId: number, ameldingId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/amelding/innsendinger/${ameldingId}/xml`;

export const submitAmelding = (
  companyId: number,
  year: number,
  month: number,
): Promise<AmeldingSubmission> =>
  json<AmeldingSubmission>(`/api/v1/companies/${companyId}/amelding/send`, 'POST', { year, month });

export const pollAmeldingA03 = (
  companyId: number,
  ameldingId: number,
): Promise<AmeldingSubmission> =>
  request<AmeldingSubmission>(
    `/api/v1/companies/${companyId}/amelding/innsendinger/${ameldingId}/oppdater`,
    { method: 'POST' },
  );

export const getAmeldingReconciliation = (
  companyId: number,
  year: number,
  monthFrom = 1,
  monthTo = 12,
): Promise<AmeldingReconciliation> =>
  request<AmeldingReconciliation>(
    `/api/v1/companies/${companyId}/amelding/avstemming?year=${year}&month_from=${monthFrom}&month_to=${monthTo}`,
  );

export const fetchA07Reconciliation = (
  companyId: number,
  year: number,
  monthFrom = 1,
  monthTo = 12,
): Promise<AmeldingReconciliation> =>
  json<AmeldingReconciliation>(`/api/v1/companies/${companyId}/amelding/avstemming/hent`, 'POST', {
    year,
    month_from: monthFrom,
    month_to: monthTo,
  });

export const listSammenstilling = (
  companyId: number,
  year: number,
): Promise<SammenstillingList> =>
  request<SammenstillingList>(`/api/v1/companies/${companyId}/amelding/sammenstilling?year=${year}`);

export const sammenstillingPdfUrl = (
  companyId: number,
  employeeId: number,
  year: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/amelding/sammenstilling/${employeeId}/pdf?year=${year}`;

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
  },
): Promise<AttesteringRequest[]> => {
  const params = new URLSearchParams();
  if (filters?.status) params.set('status', filters.status);
  if (filters?.document_kind) params.set('document_kind', filters.document_kind);
  if (filters?.mine_only) params.set('mine_only', 'true');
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

// --- Cash flow forecast (likviditetsprognose, Tier 3 #45) -------------------

export type CashForecastCategory =
  | 'kundefordring'
  | 'leverandorgjeld'
  | 'fast_faktura'
  | 'mva'
  | 'lonn'
  | 'forskuddstrekk'
  | 'aga';

export interface CashAccountBalance {
  account_number: string;
  description: string;
  balance: string;
}

export interface CashForecastEvent {
  event_date: string;
  category: CashForecastCategory;
  category_label: string;
  description: string;
  counterparty: string | null;
  reference: string | null;
  amount: string;
  is_projected: boolean;
  is_overdue: boolean;
  source_route: string;
  source_id: number | null;
  currency_note: string | null;
}

export interface CashForecastPoint {
  period: string;
  label: string;
  start_date: string;
  end_date: string;
  opening_balance: string;
  inflows: string;
  outflows: string;
  net_change: string;
  closing_balance: string;
  event_count: number;
}

export interface CashForecast {
  company_id: number;
  as_of: string;
  horizon_days: number;
  horizon_end: string;
  include_recurring: boolean;
  include_payroll: boolean;
  include_mva: boolean;
  opening_balance: string;
  ending_balance: string;
  lowest_balance: string;
  lowest_balance_date: string;
  goes_negative: boolean;
  total_inflows: string;
  total_outflows: string;
  net_change: string;
  overdue_receivables_total: string;
  overdue_payables_total: string;
  cash_accounts: CashAccountBalance[];
  weekly_points: CashForecastPoint[];
  monthly_points: CashForecastPoint[];
  events: CashForecastEvent[];
  overdue_items: CashForecastEvent[];
  warnings: string[];
}

export interface CashForecastOptions {
  dager?: number;
  inkluder_faste?: boolean;
  inkluder_lonn?: boolean;
  inkluder_mva?: boolean;
}

const cashForecastQuery = (options?: CashForecastOptions): string =>
  queryString({
    dager: options?.dager !== undefined ? String(options.dager) : undefined,
    inkluder_faste: options?.inkluder_faste,
    inkluder_lonn: options?.inkluder_lonn,
    inkluder_mva: options?.inkluder_mva,
  });

/** Live deterministic cash flow forecast (likviditetsprognose). */
export const getCashForecast = (
  companyId: number,
  options?: CashForecastOptions,
): Promise<CashForecast> =>
  request<CashForecast>(
    `/api/v1/companies/${companyId}/likviditet${cashForecastQuery(options)}`,
  );

/** Download URL for the Norwegian Excel CSV cash flow forecast. */
export const cashForecastCsvUrl = (companyId: number, options?: CashForecastOptions): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/likviditet/csv${cashForecastQuery(options)}`;

// --- Loans, amortization schedules, and AS dividends (laan og utbytte) -------

export type LoanType = 'banklan' | 'aksjonaerlan' | 'annet';
export type RepaymentType = 'annuitet' | 'serie' | 'avdragsfritt';
export type LoanStatus = 'aktiv' | 'nedbetalt' | 'avsluttet';
export type LoanEventType = 'utbetaling' | 'termin' | 'ekstra_avdrag';
export type DividendKind = 'ordinaert' | 'tilleggsutbytte' | 'ekstraordinaert';
export type DividendStatus = 'utkast' | 'avsatt' | 'delvis_utbetalt' | 'utbetalt' | 'reversert';

export interface NextInstalmentSuggestion {
  period_no: number;
  due_date: string;
  opening_balance: string;
  principal: string;
  interest: string;
  fee: string;
  total_payment: string;
  closing_balance: string;
}

export interface LoanScheduleRow {
  period_no: number;
  due_date: string;
  opening_balance: string;
  principal: string;
  interest: string;
  fee: string;
  total_payment: string;
  closing_balance: string;
}

export interface LoanEvent {
  id: number;
  loan_id: number;
  event_type: LoanEventType;
  event_date: string;
  principal_amount: string;
  interest_amount: string;
  fee_amount: string;
  total_amount: string;
  transaction_id: number | null;
  voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  reversed: boolean;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface CompanyLoan {
  company_id: number;
  id: number;
  journal: string;
  name: string;
  lender_name: string;
  party_id: number | null;
  party_name: string | null;
  loan_type: LoanType;
  liability_account_number: string;
  principal_amount: string;
  annual_interest_rate: string;
  term_months: number;
  repayment_type: RepaymentType;
  start_date: string;
  first_payment_date: string;
  monthly_fee: string;
  status: LoanStatus;
  notes: string | null;
  drawdown_transaction_id: number | null;
  drawdown_voucher_no: string | null;
  drawdown_booked: boolean;
  principal_repaid: string;
  interest_paid: string;
  fees_paid: string;
  remaining_principal: string;
  posted_termin_count: number;
  next_instalment: NextInstalmentSuggestion | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  events: LoanEvent[];
}

export interface LoanListResponse {
  company_id: number;
  journal: string;
  loans: CompanyLoan[];
}

export interface LoanScheduleResponse {
  company_id: number;
  loan_id: number;
  loan_name: string;
  repayment_type: RepaymentType;
  principal_amount: string;
  annual_interest_rate: string;
  term_months: number;
  monthly_fee: string;
  total_principal: string;
  total_interest: string;
  total_fees: string;
  total_payments: string;
  remaining_principal: string;
  next_instalment: NextInstalmentSuggestion | null;
  rows: LoanScheduleRow[];
}

export interface LoanActionResponse {
  company_id: number;
  loan: CompanyLoan;
  event: LoanEvent;
  voucher_id: number;
  voucher_no: string;
}

export interface CreateLoanPayload {
  name: string;
  lender_name: string;
  loan_type: LoanType;
  liability_account_number?: string | null;
  party_id?: number | null;
  principal_amount: string;
  annual_interest_rate: string;
  term_months: number;
  repayment_type: RepaymentType;
  start_date: string;
  first_payment_date: string;
  monthly_fee?: string;
  notes?: string | null;
}

export interface BookDrawdownPayload {
  event_date?: string | null;
  payment_account?: string;
  description?: string | null;
}

export interface BookInstalmentPayload {
  event_date?: string | null;
  principal_amount: string;
  interest_amount: string;
  fee_amount?: string;
  event_type?: 'termin' | 'ekstra_avdrag';
  payment_account?: string;
  description?: string | null;
}

export interface DividendPayout {
  id: number;
  decision_id: number;
  paid_on: string;
  amount: string;
  payment_account: string;
  transaction_id: number | null;
  voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  reversed: boolean;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface DividendDecision {
  company_id: number;
  id: number;
  journal: string;
  fiscal_year: number;
  decision_date: string;
  kind: DividendKind;
  total_amount: string;
  paid_amount: string;
  remaining_amount: string;
  status: DividendStatus;
  provision_transaction_id: number | null;
  provision_voucher_no: string | null;
  provision_reversal_id: number | null;
  provision_reversal_voucher_no: string | null;
  notes: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  payouts: DividendPayout[];
}

export interface DividendListResponse {
  company_id: number;
  journal: string;
  is_enk: boolean;
  dividends: DividendDecision[];
}

export interface DividendActionResponse {
  company_id: number;
  dividend: DividendDecision;
  voucher_id: number;
  voucher_no: string;
}

export interface CreateDividendPayload {
  fiscal_year: number;
  decision_date: string;
  kind: DividendKind;
  total_amount: string;
  notes?: string | null;
}

export const listLoans = (companyId: number): Promise<LoanListResponse> =>
  request<LoanListResponse>(`/api/v1/companies/${companyId}/laan`);

export const getLoan = (companyId: number, loanId: number): Promise<CompanyLoan> =>
  request<CompanyLoan>(`/api/v1/companies/${companyId}/laan/${loanId}`);

export const createLoan = (companyId: number, payload: CreateLoanPayload): Promise<CompanyLoan> =>
  json<CompanyLoan>(`/api/v1/companies/${companyId}/laan`, 'POST', payload);

export const deleteLoan = (companyId: number, loanId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/laan/${loanId}`, { method: 'DELETE' });

export const getLoanSchedule = (
  companyId: number,
  loanId: number,
): Promise<LoanScheduleResponse> =>
  request<LoanScheduleResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/plan`);

export const bookLoanDrawdown = (
  companyId: number,
  loanId: number,
  payload: BookDrawdownPayload = {},
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/utbetaling`, 'POST', payload);

export const bookLoanInstalment = (
  companyId: number,
  loanId: number,
  payload: BookInstalmentPayload,
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/termin`, 'POST', payload);

export const reverseLoanEvent = (
  companyId: number,
  loanId: number,
  loanEventId: number,
  explanation: string,
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(
    `/api/v1/companies/${companyId}/laan/${loanId}/hendelser/${loanEventId}/reverser`,
    'POST',
    { explanation },
  );

export const listDividends = (companyId: number): Promise<DividendListResponse> =>
  request<DividendListResponse>(`/api/v1/companies/${companyId}/utbytte`);

export const getDividend = (companyId: number, dividendId: number): Promise<DividendDecision> =>
  request<DividendDecision>(`/api/v1/companies/${companyId}/utbytte/${dividendId}`);

export const createDividend = (
  companyId: number,
  payload: CreateDividendPayload,
): Promise<DividendDecision> =>
  json<DividendDecision>(`/api/v1/companies/${companyId}/utbytte`, 'POST', payload);

export const deleteDividend = (companyId: number, dividendId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/utbytte/${dividendId}`, { method: 'DELETE' });

export const bookDividendProvision = (
  companyId: number,
  dividendId: number,
  postingDate?: string | null,
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/avsett`,
    'POST',
    postingDate ? { posting_date: postingDate } : {},
  );

export const bookDividendPayout = (
  companyId: number,
  dividendId: number,
  payload: { paid_on?: string | null; amount: string; payment_account?: string },
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/utbetal`,
    'POST',
    payload,
  );

export const reverseDividendProvision = (
  companyId: number,
  dividendId: number,
  explanation: string,
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/reverser`,
    'POST',
    { explanation },
  );

export const reverseDividendPayout = (
  companyId: number,
  dividendId: number,
  dividendPayoutId: number,
  explanation: string,
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/utbetalinger/${dividendPayoutId}/reverser`,
    'POST',
    { explanation },
  );

// --- Payment-service settlements and daily cash Z-reports (oppgjør) ----------------

export interface OppgjorVoucherLine {
  account_number: string;
  account_description: string;
  description: string;
  debit: string;
  credit: string;
  tax_code: string | null;
  tax_rate: string | null;
  tax_base: string | null;
  debit_tax_amount: string | null;
  credit_tax_amount: string | null;
}

export interface BookedOppgjorVoucher {
  company_id: number;
  voucher_id: number;
  voucher_no: string;
  journal_id: string;
  voucher_type: string;
  settlement_date: string;
  description: string;
  source_document_id: string | null;
  total_debit: string;
  total_credit: string;
  lines: OppgjorVoucherLine[];
}

export type ZReportPaymentMethod = 'kontant' | 'bankkort' | 'vipps' | 'gavekort' | 'annet';

export interface ZReportSaleLineInput {
  tax_code: string;
  gross_amount: string;
  income_account?: string | null;
  description?: string | null;
}

export interface ZReportPaymentLineInput {
  method: ZReportPaymentMethod;
  amount: string;
  account_number?: string | null;
  description?: string | null;
}

export interface ZReportRequest {
  settlement_date: string;
  z_number?: string | null;
  description?: string;
  sales_lines: ZReportSaleLineInput[];
  payment_lines: ZReportPaymentLineInput[];
  allow_variance?: boolean;
  variance_tolerance?: string;
  variance_reason?: string | null;
}

export interface ZReportPreview {
  company_id: number;
  settlement_date: string;
  z_number: string | null;
  description: string;
  total_sales_gross: string;
  total_sales_net: string;
  total_vat: string;
  total_payments: string;
  variance: string;
  variance_account: string | null;
  total_debit: string;
  total_credit: string;
  is_balanced: boolean;
  lines: OppgjorVoucherLine[];
  warnings: string[];
  will_create_accounts: string[];
}

export type SettlementRowKind = 'sale' | 'refund' | 'fee' | 'payout' | 'adjustment';

export interface SettlementRow {
  row_number: number;
  row_date: string | null;
  kind: SettlementRowKind;
  raw_type: string;
  reference: string;
  description: string;
  gross_amount: string;
  fee_amount: string;
  net_amount: string;
  currency: string;
}

export const previewZReport = (
  companyId: number,
  payload: ZReportRequest,
): Promise<ZReportPreview> =>
  json<ZReportPreview>(
    `/api/v1/companies/${companyId}/oppgjor/dagsoppgjor/forhandsvis`,
    'POST',
    payload,
  );

export const bookZReport = (
  companyId: number,
  payload: ZReportRequest,
): Promise<BookedOppgjorVoucher> =>
  json<BookedOppgjorVoucher>(`/api/v1/companies/${companyId}/oppgjor/dagsoppgjor`, 'POST', payload);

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

// --- Reconciliation center, auditor ZIP, and guided tax bookings (Tier 3 #41/#43) -

export type ReconciliationCheckStatus =
  | 'avstemt'
  | 'avvik'
  | 'mangler_grunnlag'
  | 'ikke_relevant';

export interface ReconciliationDetailMetric {
  label: string;
  value: string;
  amount: string | null;
}

export interface ReconciliationCheck {
  code: string;
  title: string;
  status: ReconciliationCheckStatus;
  accounts: string[];
  gl_balance: string | null;
  reference_balance: string | null;
  difference: string | null;
  summary: string;
  drilldown_href: string;
  drilldown_label: string;
  metrics: ReconciliationDetailMetric[];
  issues: string[];
}

export interface ReconciliationSummary {
  avstemt_antall: number;
  avvik_antall: number;
  mangler_grunnlag_antall: number;
  ikke_relevant_antall: number;
}

export interface ReconciliationTaxBalances {
  as_of: string;
  account_2500_provision: string;
  account_2540_advance_tax: string;
  net_payable: string;
}

export interface ReconciliationSkatteetatenSummary {
  tilgjengelig: boolean;
  status: string;
  status_melding: string | null;
  sum_utestaaende: string;
  sum_forfalt: string;
  sum_tilgode: string;
  netto_saldo: string;
  krav_antall: number;
}

export interface ReconciliationReport {
  company_id: number;
  year: number;
  as_of: string;
  organisation_form: string | null;
  summary: ReconciliationSummary;
  checks: ReconciliationCheck[];
  tax_balances: ReconciliationTaxBalances;
  skatteetaten: ReconciliationSkatteetatenSummary | null;
}

export type SettlementDirection = 'restskatt' | 'tilgode' | 'oppgjort';

export interface PlannedTaxLine {
  account_number: string;
  account_description: string;
  description: string;
  debit: string;
  credit: string;
}

export interface ForskuddsskattPayload {
  income_year: number;
  payment_date: string;
  amount: string;
  term?: number | null;
  description?: string | null;
  preview_only?: boolean;
}

export interface ForskuddsskattResult {
  company_id: number;
  preview_only: boolean;
  voucher_id: number | null;
  voucher_no: string | null;
  journal_id: string;
  voucher_type: string;
  income_year: number;
  payment_date: string;
  amount: string;
  term: number | null;
  organisation_form: string | null;
  is_enk: boolean;
  description: string;
  explanation: string;
  lines: PlannedTaxLine[];
  total_debit: string;
  total_credit: string;
  postable: boolean;
  blocking_reason: string | null;
  notes: string[];
}

export interface SkatteoppgjorPayload {
  income_year: number;
  settlement_date: string;
  assessed_tax: string;
  advance_tax_paid?: string | null;
  provision_booked?: string | null;
  interest_amount?: string;
  settlement_direction?: SettlementDirection | null;
  book_bank_settlement?: boolean;
  description?: string | null;
  preview_only?: boolean;
}

export interface SkatteoppgjorResult {
  company_id: number;
  preview_only: boolean;
  voucher_id: number | null;
  voucher_no: string | null;
  journal_id: string;
  voucher_type: string;
  income_year: number;
  settlement_date: string;
  organisation_form: string | null;
  is_enk: boolean;
  assessed_tax: string;
  advance_tax_paid: string;
  provision_booked: string;
  tax_correction: string;
  interest_amount: string;
  net_payable: string;
  settlement_direction: SettlementDirection;
  book_bank_settlement: boolean;
  description: string;
  lines: PlannedTaxLine[];
  total_debit: string;
  total_credit: string;
  postable: boolean;
  blocking_reason: string | null;
  notes: string[];
}

function reconciliationQuery(params?: {
  aar?: number;
  dato?: string;
  fra_skatteetaten?: boolean;
}): string {
  const query = new URLSearchParams();
  if (params?.aar !== undefined) query.set('aar', String(params.aar));
  if (params?.dato !== undefined && params.dato.trim() !== '') query.set('dato', params.dato.trim());
  if (params?.fra_skatteetaten === true) query.set('fra_skatteetaten', 'true');
  const encoded = query.toString();
  return encoded === '' ? '' : `?${encoded}`;
}

export const getReconciliation = (
  companyId: number,
  params?: { aar?: number; dato?: string; fra_skatteetaten?: boolean },
): Promise<ReconciliationReport> =>
  request<ReconciliationReport>(
    `/api/v1/companies/${companyId}/avstemming${reconciliationQuery(params)}`,
  );

export const reconciliationZipUrl = (
  companyId: number,
  params?: { aar?: number; dato?: string; fra_skatteetaten?: boolean },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/avstemming/dokumentasjon.zip${reconciliationQuery(params)}`;

export const bookForskuddsskatt = (
  companyId: number,
  payload: ForskuddsskattPayload,
): Promise<ForskuddsskattResult> =>
  json<ForskuddsskattResult>(
    `/api/v1/companies/${companyId}/avstemming/forskuddsskatt`,
    'POST',
    payload,
  );

export const previewSkatteoppgjor = (
  companyId: number,
  payload: Omit<SkatteoppgjorPayload, 'preview_only'>,
): Promise<SkatteoppgjorResult> =>
  json<SkatteoppgjorResult>(
    `/api/v1/companies/${companyId}/avstemming/skatteoppgjor/forhandsvis`,
    'POST',
    payload,
  );

export const bookSkatteoppgjor = (
  companyId: number,
  payload: SkatteoppgjorPayload,
): Promise<SkatteoppgjorResult> =>
  json<SkatteoppgjorResult>(
    `/api/v1/companies/${companyId}/avstemming/skatteoppgjor`,
    'POST',
    payload,
  );

// --- Verdipapirer og formuesverdier ----------------------------------------------

export type SecurityType =
  | 'aksje_norsk'
  | 'aksje_utenlandsk'
  | 'aksjefond'
  | 'rentefond'
  | 'obligasjon'
  | 'annet';

export interface OwnedSecurity {
  id: number;
  company_id: number;
  security_type: SecurityType;
  name: string;
  orgnr: string | null;
  isin: string | null;
  country_code: string;
  quantity: string;
  acquisition_cost: string;
  account_code: string;
  fritaksmetoden_eligible: boolean;
  acquired_on: string | null;
  disposed_on: string | null;
  realized_gain_loss: string;
  dividends_received: string;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface OwnedSecurityCreate {
  security_type: SecurityType;
  name: string;
  orgnr?: string | null;
  isin?: string | null;
  country_code?: string;
  quantity?: string;
  acquisition_cost?: string;
  account_code?: string;
  fritaksmetoden_eligible?: boolean;
  acquired_on?: string | null;
  disposed_on?: string | null;
  realized_gain_loss?: string;
  dividends_received?: string;
  note?: string | null;
}

export type OwnedSecurityPatch = Partial<OwnedSecurityCreate>;

export interface SecuritiesList {
  company_id: number;
  securities: OwnedSecurity[];
  total_acquisition_cost: string;
  total_dividends_received: string;
  total_realized_gain_loss: string;
}

export type FormueAssetKind = 'eiendom' | 'verdipapir' | 'annet';

export interface FormueValuation {
  id: number;
  company_id: number;
  tax_year: number;
  asset_kind: FormueAssetKind;
  security_id: number | null;
  fixed_asset_id: number | null;
  label: string;
  kommune_nr: string | null;
  gnr_bnr: string | null;
  book_value: string;
  formue_value: string;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface FormueValuationCreate {
  tax_year: number;
  asset_kind: FormueAssetKind;
  security_id?: number | null;
  fixed_asset_id?: number | null;
  label: string;
  kommune_nr?: string | null;
  gnr_bnr?: string | null;
  book_value?: string;
  formue_value: string;
  note?: string | null;
}

export type FormueValuationPatch = Partial<FormueValuationCreate>;

export interface FormueValuationList {
  company_id: number;
  tax_year: number | null;
  valuations: FormueValuation[];
  total_book_value: string;
  total_formue_value: string;
}

export const listSecurities = (companyId: number): Promise<SecuritiesList> =>
  request<SecuritiesList>(`/api/v1/companies/${companyId}/verdipapirer`);

export const createSecurity = (
  companyId: number,
  payload: OwnedSecurityCreate,
): Promise<OwnedSecurity> =>
  json<OwnedSecurity>(`/api/v1/companies/${companyId}/verdipapirer`, 'POST', payload);

export const updateSecurity = (
  companyId: number,
  securityId: number,
  payload: OwnedSecurityPatch,
): Promise<OwnedSecurity> =>
  json<OwnedSecurity>(
    `/api/v1/companies/${companyId}/verdipapirer/${securityId}`,
    'PATCH',
    payload,
  );

export const deleteSecurity = (companyId: number, securityId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/verdipapirer/${securityId}`, { method: 'DELETE' });

export const listFormueValuations = (
  companyId: number,
  taxYear?: number,
): Promise<FormueValuationList> =>
  request<FormueValuationList>(
    `/api/v1/companies/${companyId}/verdipapirer/formue${taxYear === undefined ? '' : `?tax_year=${taxYear}`}`,
  );

export const createFormueValuation = (
  companyId: number,
  payload: FormueValuationCreate,
): Promise<FormueValuation> =>
  json<FormueValuation>(`/api/v1/companies/${companyId}/verdipapirer/formue`, 'POST', payload);

export const updateFormueValuation = (
  companyId: number,
  valuationId: number,
  payload: FormueValuationPatch,
): Promise<FormueValuation> =>
  json<FormueValuation>(
    `/api/v1/companies/${companyId}/verdipapirer/formue/${valuationId}`,
    'PATCH',
    payload,
  );

export const deleteFormueValuation = (companyId: number, valuationId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/verdipapirer/formue/${valuationId}`, {
    method: 'DELETE',
  });

import { type AppLanguage, currentLanguage, isEnglish, registerAccountLanguageSync } from '../i18n';
import { API_BASE_URL, json, request } from './core';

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
  email_released?: boolean;
  has_password: boolean;
  providers: string[];
  totp_enabled?: boolean;
  preferred_language?: AppLanguage;
  hide_agent_invite_warning?: boolean;
  hide_psd2_payment_fee_confirm?: boolean;
  mottak_direct_account?: boolean;
  favorite_nav_paths?: string[];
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
  /** ``'email'`` for default emailed 6-digit login code; ``'totp'`` for authenticator app. */
  method?: 'totp' | 'email';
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
 * Release an unconfirmed email address claimed by a BankID signup.
 *
 * Replaces the address on that account with a placeholder so the real owner of
 * the address can register. Signs nobody in and grants no access. A 400
 * `invalid_email_token` is every unusable link (unknown, used, expired, or
 * already confirmed).
 */
export const releaseUnconfirmedEmail = (token: string): Promise<void> =>
  json<void>('/api/v1/auth/email/release', 'POST', { token });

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
  `&lang=${currentLanguage()}`;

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

export interface AccountPreferencesPayload {
  preferred_language?: AppLanguage;
  hide_agent_invite_warning?: boolean;
  hide_psd2_payment_fee_confirm?: boolean;
  mottak_direct_account?: boolean;
  favorite_nav_paths?: string[];
}

export interface AccountPreferencesResponse {
  preferred_language: AppLanguage;
  hide_agent_invite_warning: boolean;
  hide_psd2_payment_fee_confirm: boolean;
  mottak_direct_account: boolean;
  favorite_nav_paths: string[];
}

export const updateAccountPreferences = (
  payload: AccountPreferencesPayload,
): Promise<AccountPreferencesResponse> =>
  json<AccountPreferencesResponse>('/api/v1/account/preferences', 'PATCH', payload);

/**
 * Set or correct an unconfirmed email address on the signed-in BankID account.
 *
 * Returns the updated `User` and mails a fresh confirmation link when email
 * delivery is configured.
 */
export const updateAccountEmail = (email: string): Promise<User> =>
  json<User>('/api/v1/account/email', 'PUT', { email });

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
  requires_totp?: boolean;
  recent_login_until: string | null;
}

export const getErasurePlan = (): Promise<ErasurePlan> =>
  request<ErasurePlan>('/api/v1/account/erasure');

/**
 * Delete the account. `password` is required when the account has one, and
 * `totpCode` is required when two-factor authentication (TOTP) is enabled.
 */
export const eraseAccount = (
  password: string | null,
  totpCode?: string | null,
): Promise<void> =>
  json<void>('/api/v1/account/erasure', 'POST', {
    password,
    totp_code: totpCode ?? null,
  });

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

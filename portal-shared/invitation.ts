/**
 * Shared portal invitation acceptance & signup controller for
 * `ansatt.myntos.no` and `timelister.myntos.no`.
 *
 * Handles token extraction (scrubbing URL query/hash via `replaceState`),
 * session check, live `LANG_EVENT` re-rendering, and safe register -> accept
 * transitions so a transient `acceptInvitation` failure after `register` never
 * traps the user in a 409 Conflict retry loop.
 */

import { CALLBACK_ERRORS } from './login';
import type { PortalLogoutResult } from './logout';

export interface InvitationLookupLike {
  company_name: string;
  email: string;
  role: string;
  expires_at: string;
  inviter_name: string | null;
  full_name: string | null;
}

export interface InvitationProviderInfo {
  code: string;
  label: string;
}

export interface InvitationSessionLike {
  user: {
    email: string;
    preferred_language?: string;
  };
}

export interface PortalInvitationApi {
  lookupInvitation: (token: string) => Promise<InvitationLookupLike>;
  me: () => Promise<InvitationSessionLike>;
  providers: () => Promise<{
    providers: InvitationProviderInfo[];
    password_min_length?: number;
  }>;
  providerStartUrl: (providerCode: string, redirectTo: string, mode?: 'login' | 'signup') => string;
  register: (payload: {
    email: string;
    full_name: string;
    password: string;
    organization_name: string;
    invitation_token: string;
  }) => Promise<unknown>;
  acceptInvitation: (token: string) => Promise<unknown>;
}

export interface PortalInvitationDeps {
  api: PortalInvitationApi;
  isApiError: (error: unknown) => error is { status: number; message: string };
  fmtDateNo: (iso: string | null | undefined) => string;
  roleLabel: (role: string) => string;
  langEvent: string;
  syncLanguageFromSession: (preferredLanguage: string | null | undefined) => void;
  t: (nb: string, en: string) => string;
  performPortalLogout: () => Promise<PortalLogoutResult>;
  clearPortalSessionState: (opts?: { keepPendingInvite?: boolean }) => void;
  /** When true, only show `#inv-privacy-note` for `ansatt` invitations (Timelister also invites managers). */
  employeeOnlyPrivacyNote?: boolean;
}

const INVITE_STORAGE_KEY = 'myntos.pending-invite';

export async function initPortalInvitation(deps: PortalInvitationDeps): Promise<void> {
  const {
    api,
    isApiError,
    fmtDateNo,
    roleLabel,
    langEvent,
    syncLanguageFromSession,
    t,
    performPortalLogout,
    clearPortalSessionState,
    employeeOnlyPrivacyNote = false,
  } = deps;

  const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
  const params = new URLSearchParams(window.location.search);
  const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  const rawToken = (hashParams.get('token') || params.get('token') || '').trim();
  let token = rawToken;
  if (token) {
    try {
      window.sessionStorage.setItem(INVITE_STORAGE_KEY, token);
    } catch {
      // Ignore storage failures.
    }
    if (window.location.search.includes('token=') || window.location.hash.includes('token=')) {
      try {
        window.history.replaceState(null, '', window.location.pathname);
      } catch {
        // Token is already read into memory.
      }
    }
  } else {
    try {
      token = (window.sessionStorage.getItem(INVITE_STORAGE_KEY) || '').trim();
    } catch {
      token = '';
    }
  }

  let lookup: InvitationLookupLike | null = null;
  let signedInEmail: string | null = null;
  let oauthProviders: InvitationProviderInfo[] = [];
  let oauthReturnUrl = '';
  let passwordMinLength: number | null = null;
  let activeCallbackError: string | null = null;
  let signedInHandlersWired = false;

  function showFatal(msg: string) {
    $('inv-loading').hidden = true;
    $('inv-error-msg').textContent = msg;
    $('inv-error').hidden = false;
  }

  function showActionErr(msg: string) {
    const el = $('inv-action-err');
    el.textContent = msg;
    el.hidden = false;
  }

  function renderCallbackError() {
    if (!activeCallbackError) return;
    const pair = Object.hasOwn(CALLBACK_ERRORS, activeCallbackError)
      ? CALLBACK_ERRORS[activeCallbackError]
      : undefined;
    showActionErr(
      pair
        ? t(pair[0], pair[1])
        : t(
            'Innloggingen hos leverandøren ble avbrutt eller feilet. Prøv igjen.',
            'Sign-in with the provider was cancelled or failed. Please try again.',
          ),
    );
  }

  async function acceptAndGo() {
    await api.acceptInvitation(token);
    try {
      window.sessionStorage.removeItem(INVITE_STORAGE_KEY);
    } catch {
      // Ignore storage failures.
    }
    window.location.replace('/');
  }

  function renderInvitationDetails() {
    if (!lookup) return;
    $('inv-title').textContent = t(
      `Bli med i ${lookup.company_name}`,
      `Join ${lookup.company_name}`,
    );
    $('inv-intro').textContent = lookup.inviter_name
      ? t(
          `${lookup.inviter_name} har invitert deg til ${lookup.company_name}.`,
          `${lookup.inviter_name} has invited you to ${lookup.company_name}.`,
        )
      : t(
          `Du er invitert til ${lookup.company_name}.`,
          `You have been invited to ${lookup.company_name}.`,
        );
    $('inv-company').textContent = lookup.company_name;
    $('inv-role').textContent = roleLabel(lookup.role);
    $('inv-email').textContent = lookup.email;
    $('inv-expires').textContent = fmtDateNo(lookup.expires_at);

    if (signedInEmail !== null) {
      const sameEmail = signedInEmail.toLowerCase() === lookup.email.toLowerCase();
      const acceptBtn = $<HTMLButtonElement>('btn-accept-now');
      const switchBtn = $<HTMLButtonElement>('btn-switch-account');
      if (sameEmail) {
        $('inv-signed-in-msg').textContent = t(
          `Du er innlogget som ${signedInEmail}. Klikk under for å godta invitasjonen.`,
          `You are signed in as ${signedInEmail}. Click below to accept the invitation.`,
        );
        acceptBtn.hidden = false;
        switchBtn.hidden = true;
      } else {
        $('inv-signed-in-msg').textContent = t(
          `Du er innlogget som ${signedInEmail}, men invitasjonen er sendt til ${lookup.email}. Logg ut for å godta med riktig konto.`,
          `You are signed in as ${signedInEmail}, but this invitation was sent to ${lookup.email}. Sign out to accept with the invited account.`,
        );
        acceptBtn.hidden = true;
        switchBtn.hidden = false;
      }
    }

    const box = $('inv-oauth');
    if (oauthProviders.length > 0 && oauthReturnUrl) {
      box.replaceChildren();
      for (const p of oauthProviders) {
        const a = document.createElement('a');
        a.className = 'btn btn-ghost';
        a.href = api.providerStartUrl(p.code, oauthReturnUrl, 'signup');
        a.textContent = t(`Fortsett med ${p.label}`, `Continue with ${p.label}`);
        box.appendChild(a);
      }
    }
    if (passwordMinLength !== null) {
      $('su-password-label').textContent = t(
        `Velg passord (minst ${passwordMinLength} tegn)`,
        `Choose a password (at least ${passwordMinLength} characters)`,
      );
    }
    if (activeCallbackError !== null && !$('inv-action-err').hidden) {
      renderCallbackError();
    }
  }

  function wireSignedInControls() {
    if (signedInHandlersWired) return;
    signedInHandlersWired = true;
    const switchBtn = $<HTMLButtonElement>('btn-switch-account');
    switchBtn.onclick = async () => {
      if (switchBtn.disabled) return;
      switchBtn.disabled = true;
      activeCallbackError = null;
      $('inv-action-err').hidden = true;
      const res = await performPortalLogout();
      if (!res.ok) {
        showActionErr(res.message);
        switchBtn.disabled = false;
        return;
      }
      clearPortalSessionState({ keepPendingInvite: true });
      window.location.reload();
    };
    const acceptBtn = $<HTMLButtonElement>('btn-accept-now');
    acceptBtn.onclick = async () => {
      if (acceptBtn.disabled) return;
      acceptBtn.disabled = true;
      acceptBtn.textContent = t('Godtar …', 'Accepting …');
      activeCallbackError = null;
      $('inv-action-err').hidden = true;
      try {
        await acceptAndGo();
      } catch (err) {
        showActionErr(
          err instanceof Error
            ? err.message
            : t('Kunne ikke godta invitasjonen.', 'Could not accept the invitation.'),
        );
        acceptBtn.disabled = false;
        acceptBtn.textContent = t('Godta invitasjonen', 'Accept invitation');
      }
    };
  }

  document.addEventListener(langEvent, renderInvitationDetails);

  if (!token) {
    showFatal(
      t(
        'Invitasjonslenken mangler en kode. Be den som inviterte deg sende en ny lenke.',
        'The invitation link is missing a token. Ask the person who invited you to send a new link.',
      ),
    );
    return;
  }

  try {
    lookup = await api.lookupInvitation(token);
  } catch (err) {
    if (isApiError(err) && (err.status === 400 || err.status === 404)) {
      try {
        window.sessionStorage.removeItem(INVITE_STORAGE_KEY);
      } catch {
        // Ignore storage failures.
      }
    }
    showFatal(
      err instanceof Error
        ? err.message
        : t(
            'Invitasjonen er utløpt, allerede brukt eller ugyldig.',
            'The invitation has expired, has already been used, or is invalid.',
          ),
    );
    return;
  }

  $('inv-loading').hidden = true;
  $('inv-card').hidden = false;
  if (lookup.full_name) $<HTMLInputElement>('su-name').value = lookup.full_name;
  if (employeeOnlyPrivacyNote) {
    $('inv-privacy-note').hidden = lookup.role !== 'ansatt';
  }

  const backHere = '/invitasjon/';
  $<HTMLAnchorElement>('inv-existing-login').href =
    `/logg-inn/?neste=${encodeURIComponent(backHere)}`;

  const callbackError = params.get('error');
  if (callbackError) {
    activeCallbackError = callbackError;
    renderCallbackError();
  }

  try {
    const session = await api.me();
    document.documentElement.dataset.auth = 'inn';
    syncLanguageFromSession(session.user.preferred_language);
    signedInEmail = session.user.email;
    $('inv-signed-in').hidden = false;
    renderInvitationDetails();
    wireSignedInControls();
  } catch {
    $('inv-auth-box').hidden = false;
    oauthReturnUrl = `${window.location.origin}${backHere}`;
    try {
      const prov = await api.providers();
      oauthProviders = prov.providers;
      if (typeof prov.password_min_length === 'number' && prov.password_min_length > 0) {
        passwordMinLength = prov.password_min_length;
        $<HTMLInputElement>('su-password').minLength = passwordMinLength;
      }
    } catch {
      // Optional OAuth buttons
    }
    renderInvitationDetails();

    $('inv-signup-form').onsubmit = async (ev) => {
      ev.preventDefault();
      if (!lookup) return;
      const submitBtn = $<HTMLButtonElement>('btn-signup-submit');
      if (submitBtn.disabled) return;
      submitBtn.disabled = true;
      submitBtn.textContent = t('Oppretter konto …', 'Creating account …');
      activeCallbackError = null;
      $('inv-action-err').hidden = true;
      const fullName = $<HTMLInputElement>('su-name').value.trim();
      const password = $<HTMLInputElement>('su-password').value;
      try {
        await api.register({
          email: lookup.email,
          full_name: fullName,
          password,
          organization_name: fullName,
          invitation_token: token,
        });
      } catch (err) {
        showActionErr(
          err instanceof Error
            ? err.message
            : t('Kunne ikke opprette konto.', 'Could not create account.'),
        );
        submitBtn.disabled = false;
        submitBtn.textContent = t('Opprett konto og bli med', 'Create account and join');
        return;
      }

      // Account registration succeeded and the session cookie is live. Clear the
      // plaintext password field and switch to the signed-in accept view BEFORE
      // calling acceptInvitation so any transient failure lets the user retry
      // Accept without hitting 409 on a second register() call.
      $<HTMLInputElement>('su-password').value = '';
      document.documentElement.dataset.auth = 'inn';
      signedInEmail = lookup.email;
      $('inv-auth-box').hidden = true;
      $('inv-signed-in').hidden = false;
      wireSignedInControls();
      renderInvitationDetails();
      submitBtn.disabled = false;
      submitBtn.textContent = t('Opprett konto og bli med', 'Create account and join');

      const acceptBtn = $<HTMLButtonElement>('btn-accept-now');
      acceptBtn.disabled = true;
      acceptBtn.textContent = t('Godtar …', 'Accepting …');
      try {
        await acceptAndGo();
      } catch (err) {
        showActionErr(
          err instanceof Error
            ? err.message
            : t('Kunne ikke godta invitasjonen.', 'Could not accept the invitation.'),
        );
        acceptBtn.disabled = false;
        acceptBtn.textContent = t('Godta invitasjonen', 'Accept invitation');
      }
    };
  }
}

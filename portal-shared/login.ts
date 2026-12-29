/**
 * Shared portal login page controller for `ansatt.myntos.no` and
 * `timelister.myntos.no`: OIDC callback error banners, OAuth provider buttons
 * (re-rendered on language toggle), existing-session prompt, password sign-in,
 * and step-2 TOTP / email OTP verification.
 */

import type { PortalLogoutResult } from './logout';

export interface LoginAuthProviderInfo {
  code: string;
  label: string;
}

export interface LoginTotpChallengeLike {
  totp_required: true;
  challenge_token: string;
  expires_at: string;
  method?: 'totp' | 'email';
}

export interface LoginSessionLike {
  user: {
    email: string;
    full_name: string;
    preferred_language?: string;
  };
}

export interface PortalLoginApi {
  providers: () => Promise<{ providers: LoginAuthProviderInfo[] }>;
  providerStartUrl: (providerCode: string, redirectTo: string) => string;
  me: () => Promise<LoginSessionLike>;
  login: (email: string, password: string) => Promise<LoginSessionLike | LoginTotpChallengeLike>;
  loginTotp: (challengeToken: string, code: string) => Promise<LoginSessionLike>;
}

export interface PortalLoginDeps {
  api: PortalLoginApi;
  isApiError: (error: unknown) => error is { code?: string | null; message: string };
  myntosBaseUrl: string;
  langEvent: string;
  syncLanguageFromSession: (preferredLanguage: string | null | undefined) => void;
  t: (nb: string, en: string) => string;
  withLangParam: (rawUrl: string) => string;
  performPortalLogout: () => Promise<PortalLogoutResult>;
  clearPortalSessionState: () => void;
  safeLoginContinuePath: (raw: string | null | undefined) => string;
}

export const CALLBACK_ERRORS: Record<string, [string, string]> = {
  innlogging_avbrutt: ['Innloggingen ble avbrutt.', 'Sign-in was cancelled.'],
  innlogging_ikke_mulig: [
    'Innloggingen kunne ikke starte. Prøv igjen senere.',
    'Sign-in could not be started. Please try again later.',
  ],
  innlogging_utlopt: [
    'Innloggingen tok for lang tid. Prøv en gang til.',
    'Sign-in took too long. Please try again.',
  ],
  innlogging_annen_nettleser: [
    'Innloggingen ble startet i en annen nettleser. Prøv igjen herfra.',
    'Sign-in was started in another browser. Please try again from here.',
  ],
  innlogging_feilet: [
    'Vi fikk ikke bekreftet kontoen din hos leverandøren. Prøv en gang til.',
    'We could not verify your account with the provider. Please try again.',
  ],
  unverified_provider_email: [
    'Leverandøren har ikke bekreftet e-postadressen din. Logg inn med e-post og passord i stedet.',
    'The provider has not verified your email address. Sign in with email and password instead.',
  ],
  account_disabled: ['Kontoen er deaktivert.', 'This account is disabled.'],
  no_linked_account: [
    'Ingen Myntos-konto er koblet til denne BankID-en ennå. Logg inn på vanlig måte eller åpne invitasjonslenken på nytt.',
    'No Myntos account is linked to this BankID yet. Sign in normally or reopen the invitation link.',
  ],
  bankid_account: [
    'Kontoen logger inn med BankID, og bare med BankID.',
    'This account signs in with BankID, and only with BankID.',
  ],
  email_belongs_to_bankid_account: [
    'Kontoen logger inn med BankID. Velg BankID i stedet.',
    'This account signs in with BankID. Choose BankID instead.',
  ],
};

function isTotpChallenge(res: unknown): res is LoginTotpChallengeLike {
  return (
    typeof res === 'object' &&
    res !== null &&
    (res as { totp_required?: boolean }).totp_required === true
  );
}

export function initPortalLogin(deps: PortalLoginDeps): void {
  const {
    api,
    isApiError,
    myntosBaseUrl,
    langEvent,
    syncLanguageFromSession,
    t,
    withLangParam,
    performPortalLogout,
    clearPortalSessionState,
    safeLoginContinuePath,
  } = deps;

  const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
  const params = new URLSearchParams(window.location.search);
  const continueHref = safeLoginContinuePath(params.get('neste'));

  // OIDC sign-in onto a TOTP-protected account hands off a short-lived step-2
  // challenge in the URL fragment so it never touches server logs (SEC-19).
  const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  const oauthTotpChallenge = hashParams.get('totp_challenge')?.trim() ?? '';
  const hasTotpChallenge = oauthTotpChallenge !== '';
  let pendingChallenge = '';
  let activeTotpMethod: 'totp' | 'email' = 'totp';
  let activeCallbackError: string | null = null;
  if (hasTotpChallenge) {
    pendingChallenge = oauthTotpChallenge;
    try {
      window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`);
    } catch {
      // Challenge is already read into memory.
    }
    $('login-step').hidden = true;
    $('totp-form').hidden = false;
    $<HTMLButtonElement>('btn-totp').disabled = false;
    $<HTMLInputElement>('totp-code').focus();
  }

  let enabledProviders: LoginAuthProviderInfo[] = [];

  function showErr(msg: string) {
    const el = $('login-err');
    el.textContent = msg;
    el.hidden = false;
  }

  function renderTotpCopy() {
    const isEmailOtp = activeTotpMethod === 'email';
    $('totp-intro').textContent = isEmailOtp
      ? t(
          'Vi har sendt en 6-sifret engangskode til e-postadressen din. Koden er gyldig i 10 minutter (sjekk søppelpost hvis den ikke dukker opp).',
          'We have sent a 6-digit one-time code to your email address. The code is valid for 10 minutes (check your spam folder if it does not arrive).',
        )
      : t(
          'Skriv inn engangskoden fra autentiseringsappen din, eller en av gjenopprettingskodene.',
          'Enter the one-time code from your authenticator app, or one of your recovery codes.',
        );
    $('totp-label').textContent = isEmailOtp
      ? t('Engangskode fra e-post', 'One-time code from email')
      : t('Engangskode eller gjenopprettingskode', 'One-time code or recovery code');
    $<HTMLInputElement>('totp-code').inputMode = isEmailOtp ? 'numeric' : 'text';
  }

  function renderCallbackError() {
    if (!activeCallbackError) return;
    const pair = Object.hasOwn(CALLBACK_ERRORS, activeCallbackError)
      ? CALLBACK_ERRORS[activeCallbackError]
      : undefined;
    showErr(
      pair
        ? t(pair[0], pair[1])
        : t('Innloggingen feilet. Prøv en gang til.', 'Sign-in failed. Please try again.'),
    );
  }

  function syncForgotLink() {
    $<HTMLAnchorElement>('link-forgot').href = withLangParam(`${myntosBaseUrl}/glemt-passord/`);
  }
  syncForgotLink();

  const callbackError = params.get('error');
  if (callbackError) {
    activeCallbackError = callbackError;
    renderCallbackError();
  }

  function renderProviders() {
    if (enabledProviders.length === 0) return;
    const box = $('oauth-providers');
    const returnUrl = `${window.location.origin}${continueHref}`;
    box.replaceChildren();
    for (const p of enabledProviders) {
      const a = document.createElement('a');
      a.className = 'btn btn-ghost btn-block';
      a.href = api.providerStartUrl(p.code, returnUrl);
      a.textContent = t(`Fortsett med ${p.label}`, `Continue with ${p.label}`);
      box.appendChild(a);
    }
    box.hidden = false;
  }

  async function loadProviders() {
    try {
      const res = await api.providers();
      enabledProviders = res.providers;
      renderProviders();
    } catch {
      const warn = $('provider-warn');
      warn.textContent = t(
        'Vi fikk ikke hentet innloggingsmetodene. Passord virker fortsatt.',
        'Could not load external sign-in methods. Password sign-in still works.',
      );
      warn.hidden = false;
    }
  }

  document.addEventListener(langEvent, () => {
    renderProviders();
    syncForgotLink();
    if (!$('totp-form').hidden) renderTotpCopy();
    if (activeCallbackError !== null && !$('login-err').hidden) renderCallbackError();
  });

  $('btn-totp-back').onclick = () => {
    pendingChallenge = '';
    activeTotpMethod = 'totp';
    activeCallbackError = null;
    $('login-err').hidden = true;
    const codeInput = $<HTMLInputElement>('totp-code');
    codeInput.value = '';
    codeInput.inputMode = 'text';
    $('totp-form').hidden = true;
    $('login-step').hidden = false;
    $<HTMLInputElement>('email').focus();
  };

  $('btn-already-logout').onclick = async () => {
    const btn = $<HTMLButtonElement>('btn-already-logout');
    if (btn.disabled) return;
    btn.disabled = true;
    btn.textContent = t('Logger ut …', 'Signing out …');
    activeCallbackError = null;
    $('login-err').hidden = true;
    try {
      const res = await performPortalLogout();
      if (!res.ok) {
        showErr(res.message);
        return;
      }
      clearPortalSessionState();
      $('already-signed-in').hidden = true;
      $('login-step').hidden = false;
      $<HTMLInputElement>('email').focus();
    } finally {
      btn.disabled = false;
      btn.textContent = t('Logg ut', 'Sign out');
    }
  };

  async function checkExistingSession() {
    if (callbackError || hasTotpChallenge) return;
    try {
      const session = await api.me();
      if (
        !$('totp-form').hidden ||
        pendingChallenge !== '' ||
        $<HTMLButtonElement>('btn-login').disabled
      ) {
        return;
      }
      syncLanguageFromSession(session.user.preferred_language);
      $('already-signed-in-user').textContent = session.user.full_name || session.user.email;
      $<HTMLAnchorElement>('btn-already-continue').href = continueHref;
      $('already-signed-in').hidden = false;
      $('login-step').hidden = true;
    } catch {
      // Unauthenticated (401) or unreachable: keep the login form visible.
    }
  }

  $('login-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const btn = $<HTMLButtonElement>('btn-login');
    if (btn.disabled) return;
    activeCallbackError = null;
    $('login-err').hidden = true;
    const email = $<HTMLInputElement>('email').value.trim();
    const password = $<HTMLInputElement>('password').value;
    if (!email || !password) {
      showErr(t('Fyll ut både e-postadresse og passord.', 'Enter both email address and password.'));
      return;
    }
    btn.disabled = true;
    btn.textContent = t('Logger inn …', 'Signing in …');
    try {
      const res = await api.login(email, password);
      $<HTMLInputElement>('password').value = '';
      if (isTotpChallenge(res)) {
        pendingChallenge = res.challenge_token;
        activeTotpMethod = res.method === 'email' ? 'email' : 'totp';
        renderTotpCopy();
        $('login-step').hidden = true;
        $('totp-form').hidden = false;
        $<HTMLInputElement>('totp-code').focus();
      } else {
        window.location.replace(continueHref);
      }
    } catch (err) {
      showErr(err instanceof Error ? err.message : t('Innlogging feilet.', 'Sign-in failed.'));
    } finally {
      btn.disabled = false;
      btn.textContent = t('Logg inn', 'Sign in');
    }
  };

  $('totp-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const submitBtn = $<HTMLButtonElement>('btn-totp');
    if (submitBtn.disabled) return;
    activeCallbackError = null;
    $('login-err').hidden = true;
    if (!pendingChallenge) {
      $('totp-form').hidden = true;
      $('login-step').hidden = false;
      $<HTMLInputElement>('email').focus();
      return;
    }
    const codeInput = $<HTMLInputElement>('totp-code');
    const code = codeInput.value.trim();
    if (!code) {
      showErr(t('Skriv inn engangskoden.', 'Enter the one-time code.'));
      codeInput.focus();
      return;
    }
    submitBtn.disabled = true;
    submitBtn.textContent = t('Bekrefter …', 'Verifying …');
    try {
      await api.loginTotp(pendingChallenge, code);
      pendingChallenge = '';
      codeInput.value = '';
      window.location.replace(continueHref);
    } catch (err) {
      showErr(err instanceof Error ? err.message : t('Ugyldig kode.', 'Invalid code.'));
      codeInput.value = '';
      if (
        isApiError(err) &&
        (err.code === 'invalid_totp_challenge' || err.code === 'bankid_account')
      ) {
        pendingChallenge = '';
        activeTotpMethod = 'totp';
        codeInput.inputMode = 'text';
        $('totp-form').hidden = true;
        $('login-step').hidden = false;
        $<HTMLInputElement>('email').focus();
      } else {
        codeInput.focus();
      }
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = t('Bekreft kode', 'Verify code');
    }
  };

  void checkExistingSession();
  void loadProviders();
}

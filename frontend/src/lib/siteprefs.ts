/**
 * Google Ads measurement for public marketing and onboarding pages using
 * Google Consent Mode v2 (Advanced mode).
 *
 * Myntos keeps accounting pages completely free of third-party tracking
 * scripts. The Google tag (`gtag/js?id=AW-…`) is only ever loaded when ALL of
 * the following hold:
 *
 * 1. `PUBLIC_GOOGLE_ADS_ID` is configured at build time (unset in local dev
 *    and self-hosted builds, so those make zero requests to Google and render
 *    no consent banner).
 * 2. The current URL carries no tokens or personal query parameters (such as
 *    `/registrer/?epost=…&neste=/invitasjon/?token=…` or `#token=…`), because
 *    Google's tag reads `window.location.href`.
 * 3. The page is a public marketing/onboarding page (excluding
 *    `/tilbakemelding/`, which is anonymous by construction) for a signed-out
 *    visitor, OR the dedicated zero-accounting `/registrert/` hand-off page
 *    for OAuth/BankID account sign-up conversions (`sign_up`).
 *
 * Consent Mode v2 (Advanced mode, Norwegian ekomloven § 3-15 + GDPR):
 * - Consent defaults to all `denied` with `ads_data_redaction: true` before
 *   `gtag('js', ...)` and `gtag('config', ...)`.
 * - Until the visitor actively clicks «Godta» on `#samtykke-banner`, Google
 *   sets zero advertising cookies and sends only cookieless, redacted pings
 *   (`gcs=G100`) so Google Ads detects the tag and can model conversions.
 * - Clicking «Godta» calls `gtag('consent', 'update', CONSENT_GRANTED_STATE)`
 *   to allow first-party attribution cookies (`_gcl_*`).
 * - Clicking «Avvis» or revoking later calls `gtag('consent', 'update',
 *   CONSENT_DENIED_STATE)` and expires any Google tracking cookies without
 *   touching `myntos_session`.
 *
 * Never send personal data (email, name, orgnr, company name, amounts) in any
 * event parameter.
 *
 * File naming and dynamic imports: this module was originally named
 * `adstracking.ts` and statically imported by `BaseLayout.astro` and the
 * onboarding pages. Ad blockers matched `/_astro/adstracking.<hash>.js` with
 * `ERR_BLOCKED_BY_CLIENT`, which aborted the entire ES module graph of the
 * layout script and left the header navigation, company switcher, search
 * palette and help drawer dead. Keep the filename neutral (no ad/track/consent
 * substrings) AND import it dynamically with `.catch(() => undefined)` from
 * every client `<script>` so a blocked chunk can never break app chrome or
 * signup flows.
 */

import { isIndexable } from './indexing';
import { forgetFragment } from './links';
import { SESSION_EVENT, signedInHint } from './session';

/** Local-storage key holding the visitor's active consent choice (`granted` | `denied`). */
export const ADS_CONSENT_KEY = 'myntos.ads-consent';
/** Short-lived sessionStorage key bridging BankID signup completion to `/registrert/`. */
export const PENDING_SIGNUP_KEY = 'myntos.pending-signup';
/**
 * Dedicated zero-accounting hand-off page for OAuth (Google / Microsoft) and
 * BankID sign-up conversions. Runs without `BaseLayout`, makes zero API calls,
 * and redirects straight to `/` so `gtm.js` never touches signed-in accounting
 * pages or dashboard DOM (SEC-31).
 */
export const SIGNUP_HANDOFF_PATH = '/registrert/';
/** Marker attribute on the injected `<script>` tag to guarantee single load. */
export const GOOGLE_TAG_SCRIPT_ATTR = 'data-myntos-google-tag';
/** Marker attribute on the inline `<head>` bootstrap `<script>` tag (stripped at edge for signed-in users). */
export const GOOGLE_TAG_INIT_ATTR = 'data-myntos-google-tag-init';
/** Official Google tag loader endpoint (`gtag/js?id=AW-…`). */
export const GOOGLE_TAG_SCRIPT_BASE = 'https://www.googletagmanager.com/gtag/js?id=';

export type AdsConsent = 'granted' | 'denied';
export type SignupMethod = 'email' | 'bankid' | 'google' | 'microsoft' | 'apple';

export interface GoogleAdsEnv {
  readonly PUBLIC_GOOGLE_ADS_ID?: string;
  readonly PUBLIC_GOOGLE_ADS_SIGNUP_LABEL?: string;
  readonly PUBLIC_GOOGLE_ADS_COMPANY_LABEL?: string;
}

export interface GoogleAdsConfig {
  readonly tagId: string | null;
  readonly signupLabel: string | null;
  readonly companyLabel: string | null;
}

/**
 * Consent Mode v2 signal payloads (Advanced mode).
 *
 * `consent default` is always pushed as all `denied` alongside
 * `ads_data_redaction: true` before `gtag('js', new Date())` and
 * `gtag('config', tagId)`. When the visitor has previously pressed «Godta»,
 * `consent update` (all `granted`) is pushed immediately before `gtag('js')`;
 * otherwise Google sets zero cookies and sends only cookieless, redacted pings
 * (`gcs=G100`) until consent is actively granted.
 */
export const CONSENT_DENIED_STATE = {
  ad_storage: 'denied',
  ad_user_data: 'denied',
  ad_personalization: 'denied',
  analytics_storage: 'denied',
} as const;

export const CONSENT_GRANTED_STATE = {
  ad_storage: 'granted',
  ad_user_data: 'granted',
  ad_personalization: 'granted',
  analytics_storage: 'granted',
} as const;

const TAG_ID_PATTERN = /^(?:AW|G|GT|DC|GTM)-[A-Z0-9]+$/i;
const CONVERSION_LABEL_PATTERN = /^[A-Za-z0-9_-]{4,64}$/;

/**
 * Public pages that must still never load third-party scripts.
 *
 * `/tilbakemelding/` is anonymous by construction (docs/feedback.md): loading
 * a third-party tag there would hand Google the visitor's IP alongside the
 * timestamp of an anonymous report.
 */
const EXCLUDED_PUBLIC_PATHS: readonly string[] = ['/tilbakemelding/'];

/** Query parameter names that may carry PII, tokens or invitation links. */
const SENSITIVE_QUERY_KEYS: readonly string[] = [
  'token',
  'epost',
  'navn',
  'email',
  'code',
  'state',
];

/** Fragment parameter names that carry secrets (reset/verify/BankID/TOTP/feedback). */
const SENSITIVE_HASH_KEYS: readonly string[] = ['token', 'ref', 'totp_challenge'];

/** First-party cookies Google Ads / gtag may set once consent is granted. */
const GOOGLE_COOKIE_EXACT: readonly string[] = [
  '_gcl_aw',
  '_gcl_dc',
  '_gcl_gb',
  '_gcl_gs',
  '_gcl_au',
  '_ga',
  '_gid',
  '_gat',
];

const GOOGLE_COOKIE_PREFIXES: readonly string[] = ['_gcl_', '_ga_', '_gat_'];

const OAUTH_SIGNUP_METHODS: readonly ('google' | 'microsoft' | 'apple')[] = [
  'google',
  'microsoft',
  'apple',
];
const ALL_SIGNUP_METHODS: readonly SignupMethod[] = [
  'email',
  'bankid',
  'google',
  'microsoft',
  'apple',
];

/** Default value and currency matching the Google Ads «Registrering» event snippet. */
export const SIGNUP_CONVERSION_VALUE = 1.0;
export const SIGNUP_CONVERSION_CURRENCY = 'NOK';

/**
 * Wait at most this long for Google's `event_callback` before continuing a
 * navigation (e.g. after form registration). Keeps ad blockers or offline
 * networks from stalling account creation.
 */
const CONVERSION_CALLBACK_TIMEOUT_MS = 400;
/**
 * Upper bound on `/registrert/` where `gtm.js` is freshly injected after an
 * external OAuth redirect. Resolves immediately once `event_callback` runs or
 * if an ad blocker rejects the `<script>` (`onerror`), and only hits the cap
 * on very slow networks.
 */
const HANDOFF_CALLBACK_TIMEOUT_MS = 1200;

declare global {
  interface Window {
    dataLayer?: unknown[];
    gtag?: (...args: unknown[]) => void;
  }
}

function cleanValue(raw: string | undefined, pattern: RegExp): string | null {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  return pattern.test(trimmed) ? trimmed : null;
}

/** Read and validate the build-time Google Ads configuration. */
export function googleAdsConfig(env: GoogleAdsEnv = import.meta.env): GoogleAdsConfig {
  return {
    tagId: cleanValue(env.PUBLIC_GOOGLE_ADS_ID, TAG_ID_PATTERN),
    signupLabel: cleanValue(env.PUBLIC_GOOGLE_ADS_SIGNUP_LABEL, CONVERSION_LABEL_PATTERN),
    companyLabel: cleanValue(env.PUBLIC_GOOGLE_ADS_COMPANY_LABEL, CONVERSION_LABEL_PATTERN),
  };
}

/** True when this build has a valid `PUBLIC_GOOGLE_ADS_ID`. */
export function isGoogleAdsConfigured(env: GoogleAdsEnv = import.meta.env): boolean {
  return googleAdsConfig(env).tagId !== null;
}

/** Normalise a pathname to `/path/` without query or fragment. */
export function normalizeAdsPath(pathname: string): string {
  const bare = pathname.split(/[?#]/, 1)[0] ?? '/';
  if (bare === '' || bare === '/') return '/';
  return bare.endsWith('/') ? bare : `${bare}/`;
}

/**
 * Whether `pathname` is a public marketing or sign-up page eligible for the
 * Google tag and consent banner (when the visitor is signed out).
 *
 * Signed-in accounting pages are never in `PUBLIC_PAGES` and always return
 * `false`. `/tilbakemelding/` is excluded explicitly to preserve anonymity.
 */
export function isPublicAdsPath(pathname: string): boolean {
  const path = normalizeAdsPath(pathname);
  if (EXCLUDED_PUBLIC_PATHS.includes(path)) return false;
  return isIndexable(path);
}

/**
 * Public paths that can carry secrets in URL fragments (`#totp_challenge=…`),
 * which HTTP requests do not send to the Cloudflare edge worker. Those routes
 * must never ship a static `<head>` Google tag and instead fall back to the
 * runtime `siteprefs.ts` check after inspecting `window.location.hash`.
 */
const EXCLUDED_STATIC_HEAD_PATHS: readonly string[] = ['/logg-inn/'];

/**
 * Whether `pathname` may emit the static `<head>` Google tag snippet at build
 * time (stripped at the Cloudflare edge whenever `myntos_session` or sensitive
 * query parameters are present).
 */
export function isStaticHeadAdsPath(pathname: string): boolean {
  const path = normalizeAdsPath(pathname);
  if (EXCLUDED_STATIC_HEAD_PATHS.includes(path)) return false;
  return isPublicAdsPath(path);
}

/**
 * Build the inline `<head>` Google Consent Mode v2 bootstrap snippet for a
 * validated `tagId`. Always sets `consent default` to all `denied` and
 * `ads_data_redaction: true` before `gtag('js')` and `gtag('config', tagId)`,
 * upgrading synchronously to `granted` only if the visitor previously clicked
 * «Godta» (`localStorage['myntos.ads-consent'] === 'granted'`).
 *
 * Returns `null` for invalid or empty tag IDs.
 */
export function buildGoogleTagHeadInitScript(tagId: string | null | undefined): string | null {
  const clean = cleanValue(tagId ?? undefined, TAG_ID_PATTERN);
  if (clean === null) return null;
  return (
    `window.dataLayer=window.dataLayer||[];` +
    `function gtag(){(window.dataLayer=window.dataLayer||[]).push(arguments);}` +
    `gtag('consent','default',{ad_storage:'denied',ad_user_data:'denied',ad_personalization:'denied',analytics_storage:'denied'});` +
    `gtag('set','ads_data_redaction',true);` +
    `try{if(window.localStorage.getItem('${ADS_CONSENT_KEY}')==='granted'){` +
    `gtag('consent','update',{ad_storage:'granted',ad_user_data:'granted',ad_personalization:'granted',analytics_storage:'granted'});` +
    `}}catch(e){}` +
    `gtag('js',new Date());` +
    `gtag('config','${clean}');`
  );
}

/**
 * True when the URL carries credentials, tokens, or personal data (such as an
 * invitation link prefilling `/registrer/?epost=…&navn=…&neste=/invitasjon/?token=…`
 * or a BankID hold `#token=…`).
 *
 * Because `gtm.js` reads `window.location.href`, we refuse to load Google's
 * script whenever any sensitive parameter is present.
 */
export function hasSensitiveUrlData(search: string, hash: string): boolean {
  const query = search.startsWith('?') ? search.slice(1) : search;
  if (query !== '') {
    const params = new URLSearchParams(query);
    for (const key of SENSITIVE_QUERY_KEYS) {
      const val = params.get(key);
      if (val !== null && val.trim() !== '') return true;
    }
    const next = params.get('neste');
    if (next !== null) {
      const lowered = next.toLowerCase();
      if (
        lowered.includes('token=') ||
        lowered.includes('/invitasjon') ||
        lowered.includes('#ref=')
      ) {
        return true;
      }
    }
  }

  const fragment = hash.startsWith('#') ? hash.slice(1) : hash;
  if (fragment !== '') {
    const hashParams = new URLSearchParams(fragment);
    for (const key of SENSITIVE_HASH_KEYS) {
      const val = hashParams.get(key);
      if (val !== null && val.trim() !== '') return true;
    }
  }

  return false;
}

/**
 * Parse `#ny-konto=google` or `#ny-konto=microsoft` placed by the backend's
 * OAuth callback when a brand-new account is created on `/`.
 */
export function pendingSignupMethodFromHash(hash: string): 'google' | 'microsoft' | 'apple' | null {
  const fragment = hash.startsWith('#') ? hash.slice(1) : hash;
  if (fragment === '') return null;
  const raw = new URLSearchParams(fragment).get('ny-konto');
  if (raw === null) return null;
  const lowered = raw.trim().toLowerCase();
  return OAUTH_SIGNUP_METHODS.includes(lowered as 'google' | 'microsoft' | 'apple')
    ? (lowered as 'google' | 'microsoft' | 'apple')
    : null;
}

export interface AdsGateContext {
  readonly pathname: string;
  readonly search: string;
  readonly hash: string;
  readonly signedIn: boolean;
  readonly consent: AdsConsent | null;
  readonly configured: boolean;
  readonly minimalChrome?: boolean;
}

/**
 * Whether `gtag/js` should be loaded automatically on page open (in Advanced
 * Consent Mode v2: cookieless `denied` until the visitor presses «Godta»,
 * full measurement when `granted`).
 *
 * Never loads on signed-in pages, non-public accounting routes,
 * `/tilbakemelding/`, URLs carrying tokens/PII, or unconfigured builds.
 */
export function shouldAutoLoadAdsTag(ctx: AdsGateContext): boolean {
  return (
    ctx.configured &&
    !ctx.signedIn &&
    isPublicAdsPath(ctx.pathname) &&
    !hasSensitiveUrlData(ctx.search, ctx.hash)
  );
}

/** Whether the consent banner should appear on page open. */
export function shouldShowConsentBanner(ctx: AdsGateContext): boolean {
  return (
    ctx.configured &&
    ctx.minimalChrome !== true &&
    ctx.consent === null &&
    !ctx.signedIn &&
    isPublicAdsPath(ctx.pathname) &&
    !hasSensitiveUrlData(ctx.search, ctx.hash)
  );
}

/** Whether a cookie name belongs to Google Ads / gtag and may be cleared on withdrawal. */
export function isGoogleTrackingCookieName(name: string): boolean {
  const trimmed = name.trim();
  if (trimmed === '' || trimmed === 'myntos_session') return false;
  if (GOOGLE_COOKIE_EXACT.includes(trimmed)) return true;
  return GOOGLE_COOKIE_PREFIXES.some((prefix) => trimmed.startsWith(prefix));
}

// --- Storage helpers --------------------------------------------------------

function localStore(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function sessionStore(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/** Read the visitor's stored consent choice, or `null` when undecided. */
export function readAdsConsent(): AdsConsent | null {
  const value = localStore()?.getItem(ADS_CONSENT_KEY);
  if (value === 'granted' || value === 'denied') return value;
  return null;
}

/** Persist the visitor's active consent choice. */
export function writeAdsConsent(choice: AdsConsent): void {
  try {
    localStore()?.setItem(ADS_CONSENT_KEY, choice);
  } catch {
    // Locked-down storage: honour the choice for this page load without throwing.
  }
}

/**
 * Remember a just-completed BankID signup across the redirect to `/registrert/`
 * so the Google tag is never loaded while `#token=…` is on
 * `/fullfor-registrering/`.
 *
 * Writes nothing (and returns `false`) when ads measurement is unconfigured
 * (local dev / self-hosted builds). Under Advanced Consent Mode v2, both
 * consented and cookieless sign-up conversions are routed via `/registrert/`.
 */
export function queuePendingSignup(
  method: SignupMethod,
  env: GoogleAdsEnv = import.meta.env,
): boolean {
  if (!isGoogleAdsConfigured(env)) return false;
  try {
    const store = sessionStore();
    if (store === null) return false;
    store.setItem(PENDING_SIGNUP_KEY, method);
    return true;
  } catch {
    // Session storage unavailable; nothing to queue.
    return false;
  }
}

/** Read and remove any queued post-signup conversion method. */
export function consumePendingSignup(): SignupMethod | null {
  const store = sessionStore();
  if (store === null) return null;
  const raw = store.getItem(PENDING_SIGNUP_KEY);
  if (raw === null) return null;
  try {
    store.removeItem(PENDING_SIGNUP_KEY);
  } catch {
    // Ignore storage removal errors.
  }
  return ALL_SIGNUP_METHODS.includes(raw as SignupMethod) ? (raw as SignupMethod) : null;
}

// --- Google tag loader & Advanced Consent Mode v2 ---------------------------

/**
 * Install the standard `window.dataLayer` + `window.gtag` bridge.
 *
 * Uses `arguments` rather than rest parameters on purpose: Google's `gtag.js`
 * inspects the pushed object's `Arguments` tag and silently ignores plain
 * arrays pushed into `dataLayer`.
 */
function ensureGtagStub(): (...args: unknown[]) => void {
  window.dataLayer = window.dataLayer || [];
  if (typeof window.gtag !== 'function') {
    window.gtag = function gtag() {
      // eslint-disable-next-line prefer-rest-params
      window.dataLayer?.push(arguments);
    };
  }
  return window.gtag;
}

/**
 * Inject the Google tag script (`gtag/js?id=AW-…`) once per page load, with
 * Advanced Consent Mode v2 initialised before `gtag('js', new Date())` and
 * `gtag('config', tagId)`.
 *
 * Always starts with `consent default` (all `denied`) + `ads_data_redaction:
 * true`. Only pushes `consent update` (all `granted`) when `consent` is
 * `'granted'`; otherwise Google sets zero cookies and sends only cookieless,
 * redacted pings (`gcs=G100`).
 */
export function loadGoogleTag(
  tagId: string,
  consent: AdsConsent | null = 'denied',
  onError?: () => void,
): boolean {
  if (!TAG_ID_PATTERN.test(tagId)) return false;
  if (typeof document === 'undefined' || document.head === null) return false;
  if (document.querySelector(`script[${GOOGLE_TAG_SCRIPT_ATTR}]`) !== null) {
    return true;
  }

  const gtag = ensureGtagStub();
  gtag('consent', 'default', CONSENT_DENIED_STATE);
  gtag('set', 'ads_data_redaction', true);
  if (consent === 'granted') {
    gtag('consent', 'update', CONSENT_GRANTED_STATE);
  }
  gtag('js', new Date());
  gtag('config', tagId);

  const script = document.createElement('script');
  script.async = true;
  script.src = `${GOOGLE_TAG_SCRIPT_BASE}${encodeURIComponent(tagId)}`;
  script.setAttribute(GOOGLE_TAG_SCRIPT_ATTR, tagId);
  if (onError !== undefined) {
    script.onerror = () => onError();
  }
  // Placed at the top of <head>, matching Google's manual installation guidance.
  document.head.prepend(script);
  return true;
}

/**
 * Upgrade an already-loaded Google tag to granted consent, or load it directly
 * in granted mode if it was not yet injected on this page.
 */
export function grantGoogleTagConsent(tagId: string): boolean {
  if (!TAG_ID_PATTERN.test(tagId)) return false;
  if (
    typeof document !== 'undefined' &&
    document.querySelector(`script[${GOOGLE_TAG_SCRIPT_ATTR}]`) !== null
  ) {
    if (typeof window !== 'undefined' && typeof window.gtag === 'function') {
      window.gtag('consent', 'update', CONSENT_GRANTED_STATE);
    }
    return true;
  }
  return loadGoogleTag(tagId, 'granted');
}

/** Expire any first-party Google Ads / gtag cookies on this host and apex domain. */
export function clearGoogleTrackingCookies(): void {
  if (typeof document === 'undefined' || typeof window === 'undefined') return;
  const raw = document.cookie ?? '';
  if (raw === '') return;

  const names = new Set<string>();
  for (const part of raw.split(';')) {
    const eq = part.indexOf('=');
    const name = (eq === -1 ? part : part.slice(0, eq)).trim();
    if (isGoogleTrackingCookieName(name)) names.add(name);
  }
  if (names.size === 0) return;

  const host = window.location.hostname;
  const domains: (string | null)[] = [null];
  if (host && host !== 'localhost' && !/^\d+(?:\.\d+){3}$/.test(host)) {
    domains.push(host, `.${host}`);
    const labels = host.split('.');
    if (labels.length >= 2) {
      const apex = labels.slice(-2).join('.');
      if (apex !== host) domains.push(`.${apex}`);
    }
  }

  const expired = 'expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/; SameSite=Lax';
  for (const name of names) {
    for (const domain of domains) {
      const suffix = domain === null ? '' : `; domain=${domain}`;
      document.cookie = `${name}=; ${expired}${suffix}`;
    }
  }
}

/** Push a Consent Mode v2 denial update (if loaded) and expire Google cookies. */
export function revokeGoogleTagConsent(): void {
  if (typeof window !== 'undefined' && typeof window.gtag === 'function') {
    window.gtag('consent', 'update', CONSENT_DENIED_STATE);
  }
  clearGoogleTrackingCookies();
}

// --- Conversion events ------------------------------------------------------

interface PendingConversion {
  readonly promise: Promise<void>;
  readonly finishEarly: () => void;
}

function fireEventWithCallback(
  eventName: string,
  params: Record<string, unknown>,
  sendTo: string | null,
  conversionParams: Record<string, unknown> = {},
  timeoutMs: number = CONVERSION_CALLBACK_TIMEOUT_MS,
): PendingConversion {
  const gtag = ensureGtagStub();
  const totalCallbacks = sendTo !== null ? 2 : 1;
  let finishEarly: () => void = () => undefined;

  const promise = new Promise<void>((resolve) => {
    let remaining = totalCallbacks;
    let settled = false;

    const finish = (): void => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timer);
      resolve();
    };
    finishEarly = finish;

    const oneDone = (): void => {
      remaining -= 1;
      if (remaining <= 0) finish();
    };

    const timer = window.setTimeout(finish, timeoutMs);

    gtag('event', eventName, {
      ...params,
      transport_type: 'beacon',
      event_callback: oneDone,
      event_timeout: timeoutMs,
    });

    if (sendTo !== null) {
      gtag('event', 'conversion', {
        send_to: sendTo,
        ...conversionParams,
        transport_type: 'beacon',
        event_callback: oneDone,
        event_timeout: timeoutMs,
      });
    }
  });

  return { promise, finishEarly };
}

/**
 * Record an account sign-up conversion in Advanced Consent Mode v2.
 *
 * Sends only the sign-up method (`email`, `bankid`, `google`, or `microsoft`),
 * never an e-mail address, name, or user id. When consent is `granted`,
 * Google attributes using first-party ad cookies (`gcs=G111`); when undecided
 * or `denied`, Google sends a cookieless, redacted ping (`gcs=G100`) for
 * aggregate conversion modeling. Resolves immediately with zero network
 * activity when unconfigured, signed in, on a non-public page, or on a
 * sensitive URL.
 */
export async function trackSignUp(
  method: SignupMethod,
  env: GoogleAdsEnv = import.meta.env,
): Promise<void> {
  const config = googleAdsConfig(env);
  if (config.tagId === null) return;
  // Never inject third-party Google Ads scripts on signed-in or non-public pages (SEC-31).
  if (isCurrentlySignedIn()) return;
  if (!isPublicAdsPath(window.location.pathname)) return;
  if (hasSensitiveUrlData(window.location.search, window.location.hash)) return;

  if (!loadGoogleTag(config.tagId, readAdsConsent() ?? 'denied')) return;
  const sendTo = config.signupLabel !== null ? `${config.tagId}/${config.signupLabel}` : null;
  await fireEventWithCallback('sign_up', { method }, sendTo, {
    value: SIGNUP_CONVERSION_VALUE,
    currency: SIGNUP_CONVERSION_CURRENCY,
  }).promise;
}

/**
 * Flush a just-completed OAuth (`#ny-konto=google|microsoft`) or BankID
 * (`myntos.pending-signup`) sign-up conversion on the dedicated `/registrert/`
 * hand-off page.
 *
 * `/registrert/` renders without `BaseLayout`, calls zero API endpoints, and
 * holds zero accounting or user DOM (SEC-31). Always strips `#ny-konto=…` and
 * consumes the one-shot BankID flag even on unconfigured builds so a refresh
 * never replays a conversion. Under Advanced Consent Mode v2, respects the
 * stored consent choice (`granted` vs cookieless `denied` with
 * `ads_data_redaction: true`). Returns `true` only when a conversion event
 * was actually queued for delivery.
 */
export async function completeSignUpHandoff(
  env: GoogleAdsEnv = import.meta.env,
): Promise<boolean> {
  const oauthSignup = pendingSignupMethodFromHash(window.location.hash);
  if (oauthSignup !== null) {
    forgetFragment();
  }
  const queuedSignup = consumePendingSignup();
  const pendingSignup: SignupMethod | null = oauthSignup ?? queuedSignup;

  if (normalizeAdsPath(window.location.pathname) !== SIGNUP_HANDOFF_PATH) return false;
  if (pendingSignup === null) return false;

  const config = googleAdsConfig(env);
  if (config.tagId === null) return false;
  if (hasSensitiveUrlData(window.location.search, window.location.hash)) return false;

  let scriptFailed = false;
  let abortWait: () => void = () => undefined;
  const loaded = loadGoogleTag(config.tagId, readAdsConsent() ?? 'denied', () => {
    scriptFailed = true;
    abortWait();
  });
  if (!loaded) return false;

  const sendTo = config.signupLabel !== null ? `${config.tagId}/${config.signupLabel}` : null;
  const pending = fireEventWithCallback(
    'sign_up',
    { method: pendingSignup },
    sendTo,
    {
      value: SIGNUP_CONVERSION_VALUE,
      currency: SIGNUP_CONVERSION_CURRENCY,
    },
    HANDOFF_CALLBACK_TIMEOUT_MS,
  );
  abortWait = pending.finishEarly;
  if (scriptFailed) pending.finishEarly();

  await pending.promise;
  return true;
}

/**
 * Signed-in company setup (`/nytt-selskap/`) never injects third-party Google
 * Ads scripts into an authenticated accounting session (SEC-31).
 */
export function trackFirstCompanyCreated(
  _orgnr: string | null,
  _env: GoogleAdsEnv = import.meta.env,
): void {
  // Intentionally a no-op: signed-in pages stay completely free of gtm.js.
}

// --- Banner & /personvern/ consent UI wiring --------------------------------

function consentStatusCopy(choice: AdsConsent | null): string {
  if (choice === 'granted') {
    return 'Du har godtatt informasjonskapsler for annonsemåling på offentlige sider og ved opprettelse av konto.';
  }
  if (choice === 'denied') {
    return 'Du har avvist annonsekapsler. Myntos setter ingen annonsekapsler, og på offentlige sider sendes bare anonyme, kapselløse signaler i Google Consent Mode v2 (Advanced-modus).';
  }
  return 'Du har ikke tatt stilling til annonsekapsler ennå. Ingen annonsekapsler settes før du eventuelt trykker «Godta»; inntil da sendes bare anonyme, kapselløse signaler på offentlige sider.';
}

function syncConsentPanels(choice: AdsConsent | null): void {
  for (const statusEl of document.querySelectorAll<HTMLElement>('[data-ads-consent-status]')) {
    statusEl.textContent = consentStatusCopy(choice);
  }
  for (const panel of document.querySelectorAll<HTMLElement>('[data-ads-consent-panel]')) {
    panel.hidden = false;
    panel.dataset.consentState = choice ?? 'unset';
  }
  for (const acceptBtn of document.querySelectorAll<HTMLButtonElement>(
    '[data-ads-consent-panel] [data-ads-consent-accept]',
  )) {
    acceptBtn.setAttribute('aria-pressed', String(choice === 'granted'));
  }
  for (const rejectBtn of document.querySelectorAll<HTMLButtonElement>(
    '[data-ads-consent-panel] [data-ads-consent-reject]',
  )) {
    rejectBtn.setAttribute('aria-pressed', String(choice === 'denied'));
  }
}

function isCurrentlySignedIn(): boolean {
  return (
    (typeof document !== 'undefined' && document.documentElement?.dataset?.auth === 'inn') ||
    signedInHint()
  );
}

/**
 * Initialise the consent banner, `/personvern/` controls, Google tag loading,
 * and pending OAuth/BankID signup conversion flush.
 *
 * Called once per page load from `BaseLayout.astro`.
 */
export function initAdsConsent(env: GoogleAdsEnv = import.meta.env): void {
  // Always clean `#ny-konto=…` off the address bar, even on self-hosted builds
  // or when the visitor rejected consent, so refreshing `/` never replays it.
  const oauthSignup = pendingSignupMethodFromHash(window.location.hash);
  if (oauthSignup !== null) {
    forgetFragment();
  }
  const queuedSignup = consumePendingSignup();
  const pendingSignup: SignupMethod | null = oauthSignup ?? queuedSignup;

  const config = googleAdsConfig(env);
  if (config.tagId === null) return;

  const banner = document.getElementById('samtykke-banner');
  const minimalChrome = document.querySelector('.site-header-minimal') !== null;

  const applyChoice = (choice: AdsConsent): void => {
    writeAdsConsent(choice);
    if (banner !== null) banner.hidden = true;
    syncConsentPanels(choice);

    if (choice === 'granted') {
      const ctx: AdsGateContext = {
        pathname: window.location.pathname,
        search: window.location.search,
        hash: window.location.hash,
        signedIn: isCurrentlySignedIn(),
        consent: 'granted',
        configured: true,
        minimalChrome,
      };
      if (shouldAutoLoadAdsTag(ctx)) {
        grantGoogleTagConsent(config.tagId!);
      }
    } else {
      revokeGoogleTagConsent();
    }
  };

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-ads-consent-accept]')) {
    btn.addEventListener('click', () => applyChoice('granted'));
  }
  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-ads-consent-reject]')) {
    btn.addEventListener('click', () => applyChoice('denied'));
  }

  for (const opener of document.querySelectorAll<HTMLButtonElement>('[data-ads-consent-open]')) {
    opener.addEventListener('click', () => {
      if (banner === null) return;
      banner.hidden = false;
      banner.dataset.openedManually = 'true';
      banner.querySelector<HTMLButtonElement>('[data-ads-consent-reject]')?.focus();
    });
  }

  if (banner !== null) {
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || banner.hidden) return;
      // Only dismiss on Escape when the visitor re-opened the banner from the
      // footer after an existing decision; a first-time undecided banner stays
      // clear until an explicit choice is made.
      if (banner.dataset.openedManually === 'true' && readAdsConsent() !== null) {
        banner.hidden = true;
        delete banner.dataset.openedManually;
      }
    });
  }

  const initialConsent = readAdsConsent();
  syncConsentPanels(initialConsent);

  // Never load gtm.js synchronously before `/auth/me` settles (`SESSION_EVENT`).
  // Otherwise a signed-in user opening `/` with cleared localStorage or coming
  // from ansatt/timelister (shared `.myntos.no` cookie) would receive gtm.js
  // inside their authenticated accounting dashboard DOM (SEC-31).
  void pendingSignup;

  const maybeRevealBanner = (signedIn: boolean): void => {
    const currentConsent = readAdsConsent();
    const ctx: AdsGateContext = {
      pathname: window.location.pathname,
      search: window.location.search,
      hash: window.location.hash,
      signedIn,
      consent: currentConsent,
      configured: true,
      minimalChrome,
    };
    if (banner !== null && shouldShowConsentBanner(ctx)) {
      banner.hidden = false;
    }
    if (shouldAutoLoadAdsTag(ctx)) {
      loadGoogleTag(config.tagId!, currentConsent ?? 'denied');
    }
  };

  if (document.documentElement.dataset.sessionReady === 'true') {
    maybeRevealBanner(document.documentElement.dataset.auth === 'inn');
  } else {
    document.addEventListener(
      SESSION_EVENT,
      (event) => {
        const session = (event as CustomEvent<unknown>).detail;
        maybeRevealBanner(session !== null);
      },
      { once: true },
    );
  }
}

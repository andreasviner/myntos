/**
 * Guardrails for Google Ads measurement and Advanced Consent Mode v2.
 *
 * These tests hold the privacy boundary in lib/siteprefs.ts:
 * - Zero requests when unconfigured (local dev and self-hosted builds).
 * - Accounting pages and /tilbakemelding/ are never eligible for tracking.
 * - URLs carrying tokens or personal parameters never load gtag/js.
 * - `window.dataLayer` receives genuine `Arguments` objects (not plain arrays),
 *   starting with Consent Mode v2 default `denied` + `ads_data_redaction: true`
 *   before `gtag('js', new Date())` and `gtag('config', tagId)`, and only
 *   updating to `granted` when consent is actively granted.
 * - Revoking consent updates Consent Mode v2 to `denied` and expires Google
 *   cookies without touching `myntos_session`.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ADS_CONSENT_KEY,
  buildGoogleTagHeadInitScript,
  clearGoogleTrackingCookies,
  completeSignUpHandoff,
  CONSENT_DENIED_STATE,
  CONSENT_GRANTED_STATE,
  consumePendingSignup,
  GOOGLE_TAG_INIT_ATTR,
  GOOGLE_TAG_SCRIPT_ATTR,
  GOOGLE_TAG_SCRIPT_BASE,
  googleAdsConfig,
  grantGoogleTagConsent,
  hasSensitiveUrlData,
  isGoogleAdsConfigured,
  isGoogleTrackingCookieName,
  isPublicAdsPath,
  isStaticHeadAdsPath,
  loadGoogleTag,
  normalizeAdsPath,
  PENDING_SIGNUP_KEY,
  pendingSignupMethodFromHash,
  queuePendingSignup,
  readAdsConsent,
  revokeGoogleTagConsent,
  shouldAutoLoadAdsTag,
  shouldShowConsentBanner,
  SIGNUP_CONVERSION_CURRENCY,
  SIGNUP_CONVERSION_VALUE,
  SIGNUP_HANDOFF_PATH,
  trackFirstCompanyCreated,
  trackSignUp,
  writeAdsConsent,
} from './siteprefs';

function makeStorage(): Storage {
  const map = new Map<string, string>();
  return {
    get length() {
      return map.size;
    },
    clear: () => map.clear(),
    getItem: (key: string) => map.get(key) ?? null,
    key: (index: number) => [...map.keys()][index] ?? null,
    removeItem: (key: string) => {
      map.delete(key);
    },
    setItem: (key: string, value: string) => {
      map.set(key, String(value));
    },
  };
}

interface FakeScript {
  async: boolean;
  src: string;
  attrs: Record<string, string>;
  onerror?: (() => void) | null;
  setAttribute: (name: string, value: string) => void;
}

function stubBrowser(
  options: { pathname?: string; search?: string; hash?: string; hostname?: string; cookie?: string } = {},
) {
  const localStorage = makeStorage();
  const sessionStorage = makeStorage();
  const scripts: FakeScript[] = [];
  const writtenCookies: string[] = [];

  const documentStub = {
    head: {
      prepend: (node: FakeScript) => {
        scripts.unshift(node);
      },
    },
    querySelector: (selector: string) => {
      if (selector === `script[${GOOGLE_TAG_SCRIPT_ATTR}]`) {
        return scripts.find((s) => GOOGLE_TAG_SCRIPT_ATTR in s.attrs) ?? null;
      }
      return null;
    },
    createElement: (_tag: string): FakeScript => {
      const el: FakeScript = {
        async: false,
        src: '',
        attrs: {},
        onerror: null,
        setAttribute(name: string, value: string) {
          this.attrs[name] = value;
        },
      };
      return el;
    },
    get cookie() {
      return options.cookie ?? '';
    },
    set cookie(value: string) {
      writtenCookies.push(value);
    },
  };

  const locationStub = {
    hostname: options.hostname ?? 'myntos.no',
    pathname: options.pathname ?? '/registrer/',
    search: options.search ?? '',
    hash: options.hash ?? '',
  };

  const windowStub = {
    localStorage,
    sessionStorage,
    location: locationStub,
    history: {
      replaceState: (_state: unknown, _title: string, url?: string | URL | null) => {
        if (typeof url === 'string' && !url.includes('#')) {
          locationStub.hash = '';
        }
      },
    },
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
  } as unknown as Window & typeof globalThis;

  vi.stubGlobal('window', windowStub);
  vi.stubGlobal('document', documentStub);

  return { windowStub, documentStub, localStorage, sessionStorage, scripts, writtenCookies };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('googleAdsConfig', () => {
  it('returns nulls when unconfigured (self-hosted and local dev default)', () => {
    expect(googleAdsConfig({})).toEqual({
      tagId: null,
      signupLabel: null,
      companyLabel: null,
    });
    expect(isGoogleAdsConfigured({})).toBe(false);
  });

  it('accepts valid Google tag IDs and optional conversion labels', () => {
    expect(
      googleAdsConfig({
        PUBLIC_GOOGLE_ADS_ID: ' AW-847451431 ',
        PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'AbCdEf_1234',
        PUBLIC_GOOGLE_ADS_COMPANY_LABEL: 'ZyXwVu-9876',
      }),
    ).toEqual({
      tagId: 'AW-847451431',
      signupLabel: 'AbCdEf_1234',
      companyLabel: 'ZyXwVu-9876',
    });
    expect(isGoogleAdsConfigured({ PUBLIC_GOOGLE_ADS_ID: 'AW-847451431' })).toBe(true);
  });

  it('rejects malformed tag IDs so untrusted values never build a script URL', () => {
    expect(googleAdsConfig({ PUBLIC_GOOGLE_ADS_ID: 'AW-123&evil=1' }).tagId).toBeNull();
    expect(googleAdsConfig({ PUBLIC_GOOGLE_ADS_ID: 'javascript:alert(1)' }).tagId).toBeNull();
    expect(googleAdsConfig({ PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'bad label!' }).signupLabel).toBeNull();
  });
});

describe('page eligibility and URL privacy guards', () => {
  it('allows public marketing and signup pages', () => {
    for (const path of [
      '/',
      '/priser/',
      '/priser',
      '/funksjoner/',
      '/sammenlign/fiken/',
      '/kom-i-gang/tripletex/',
      '/registrer/',
      '/logg-inn/',
      '/personvern/',
    ]) {
      expect(isPublicAdsPath(path)).toBe(true);
    }
  });

  it('never allows accounting pages, token pages, or anonymous /tilbakemelding/', () => {
    for (const path of [
      '/kontantstrom/',
      '/faktura/',
      '/lonn/',
      '/mva/',
      '/skattemelding/',
      '/analyse/',
      '/ki/',
      '/bilag/',
      '/bank/',
      '/organisasjon/',
      '/konto/',
      '/drift/',
      '/invitasjon/',
      '/bekreft-epost/',
      '/frigjor-epost/',
      '/nytt-passord/',
      '/fullfor-registrering/',
      '/nytt-selskap/',
      '/tilbakemelding/',
      '/tilbakemelding',
    ]) {
      expect(isPublicAdsPath(path)).toBe(false);
    }
  });

  it('blocks URLs carrying tokens, invitation links, or personal query params', () => {
    expect(hasSensitiveUrlData('?gclid=EAIaIQobChMI', '')).toBe(false);
    expect(hasSensitiveUrlData('?utm_source=google&utm_medium=cpc', '')).toBe(false);
    expect(hasSensitiveUrlData('', '#ny-konto=google')).toBe(false);

    expect(hasSensitiveUrlData('?epost=kari@example.no', '')).toBe(true);
    expect(hasSensitiveUrlData('?navn=Kari%20Nordmann', '')).toBe(true);
    expect(hasSensitiveUrlData('?token=secret123', '')).toBe(true);
    expect(hasSensitiveUrlData('?neste=/invitasjon/?token=secret', '')).toBe(true);
    expect(hasSensitiveUrlData('', '#token=bankid-hold-token')).toBe(true);
    expect(hasSensitiveUrlData('', '#ref=feedback-secret-ref')).toBe(true);
  });

  it('parses only valid OAuth signup markers from the fragment', () => {
    expect(pendingSignupMethodFromHash('#ny-konto=google')).toBe('google');
    expect(pendingSignupMethodFromHash('#ny-konto=microsoft')).toBe('microsoft');
    expect(pendingSignupMethodFromHash('#ny-konto=GOOGLE')).toBe('google');
    expect(pendingSignupMethodFromHash('#ny-konto=email')).toBeNull();
    expect(pendingSignupMethodFromHash('#token=abc')).toBeNull();
    expect(pendingSignupMethodFromHash('')).toBeNull();
  });

  it('normalises paths cleanly', () => {
    expect(normalizeAdsPath('/')).toBe('/');
    expect(normalizeAdsPath('/priser')).toBe('/priser/');
    expect(normalizeAdsPath('/priser/?gclid=1#top')).toBe('/priser/');
  });
});

describe('auto-load and consent banner gates', () => {
  const base = {
    pathname: '/priser/',
    search: '?gclid=test123',
    hash: '',
    signedIn: false,
    consent: null as 'granted' | 'denied' | null,
    configured: true,
    minimalChrome: false,
  };

  it('shows the banner and loads tag in cookieless denied mode when undecided on a public page', () => {
    expect(shouldShowConsentBanner(base)).toBe(true);
    expect(shouldAutoLoadAdsTag(base)).toBe(true);
  });

  it('never shows the banner or loads the tag when unconfigured', () => {
    expect(shouldShowConsentBanner({ ...base, configured: false })).toBe(false);
    expect(shouldAutoLoadAdsTag({ ...base, configured: false, consent: 'granted' })).toBe(false);
    expect(shouldAutoLoadAdsTag({ ...base, configured: false, consent: null })).toBe(false);
  });

  it('hides the banner when rejected while still allowing cookieless denied-mode load on public pages', () => {
    expect(shouldShowConsentBanner({ ...base, consent: 'denied' })).toBe(false);
    expect(shouldAutoLoadAdsTag({ ...base, consent: 'denied' })).toBe(true);
  });

  it('auto-loads only on signed-out public pages without sensitive URL data', () => {
    expect(shouldAutoLoadAdsTag({ ...base, consent: 'granted' })).toBe(true);
    expect(shouldShowConsentBanner({ ...base, consent: 'granted' })).toBe(false);

    // Never on signed-in dashboard/pages (regardless of consent)
    expect(shouldAutoLoadAdsTag({ ...base, consent: 'granted', signedIn: true })).toBe(false);
    expect(shouldAutoLoadAdsTag({ ...base, consent: null, signedIn: true })).toBe(false);
    expect(shouldShowConsentBanner({ ...base, signedIn: true })).toBe(false);

    // Never on accounting pages (regardless of consent)
    expect(
      shouldAutoLoadAdsTag({ ...base, pathname: '/kontantstrom/', consent: 'granted' }),
    ).toBe(false);
    expect(
      shouldAutoLoadAdsTag({ ...base, pathname: '/kontantstrom/', consent: null }),
    ).toBe(false);
    expect(shouldShowConsentBanner({ ...base, pathname: '/kontantstrom/' })).toBe(false);

    // Never on invitation-prefilled /registrer/ (regardless of consent)
    expect(
      shouldAutoLoadAdsTag({
        ...base,
        pathname: '/registrer/',
        search: '?epost=kari@example.no&neste=/invitasjon/?token=xyz',
        consent: 'granted',
      }),
    ).toBe(false);
    expect(
      shouldAutoLoadAdsTag({
        ...base,
        pathname: '/registrer/',
        search: '?epost=kari@example.no&neste=/invitasjon/?token=xyz',
        consent: null,
      }),
    ).toBe(false);
  });
});

describe('Google tag loading, consent revocation, and conversions', () => {
  it('loads gtag/js once in denied cookieless mode by default with ads_data_redaction and config', () => {
    const { windowStub, scripts } = stubBrowser();

    expect(loadGoogleTag('AW-847451431')).toBe(true);
    expect(loadGoogleTag('AW-847451431')).toBe(true); // idempotent
    expect(scripts).toHaveLength(1);
    expect(scripts[0]!.async).toBe(true);
    expect(scripts[0]!.src).toBe(`${GOOGLE_TAG_SCRIPT_BASE}AW-847451431`);
    expect(scripts[0]!.src).toBe('https://www.googletagmanager.com/gtag/js?id=AW-847451431');

    const layer = windowStub.dataLayer ?? [];
    expect(layer).toHaveLength(4);
    // Google's gtag.js checks for real Arguments objects, not plain Arrays.
    for (const entry of layer) {
      expect(Object.prototype.toString.call(entry)).toBe('[object Arguments]');
    }
    expect(Array.from(layer[0] as ArrayLike<unknown>)).toEqual([
      'consent',
      'default',
      CONSENT_DENIED_STATE,
    ]);
    expect(Array.from(layer[1] as ArrayLike<unknown>)).toEqual([
      'set',
      'ads_data_redaction',
      true,
    ]);
    const jsCmd = Array.from(layer[2] as ArrayLike<unknown>);
    expect(jsCmd[0]).toBe('js');
    expect(jsCmd[1]).toBeInstanceOf(Date);
    expect(Array.from(layer[3] as ArrayLike<unknown>)).toEqual(['config', 'AW-847451431']);

    // Pressing «Godta» later updates consent in place without injecting a second script.
    expect(grantGoogleTagConsent('AW-847451431')).toBe(true);
    expect(scripts).toHaveLength(1);
    expect(Array.from(layer[4] as ArrayLike<unknown>)).toEqual([
      'consent',
      'update',
      CONSENT_GRANTED_STATE,
    ]);
  });

  it('pushes default denied -> ads_data_redaction -> update granted -> js -> config when already consented', () => {
    const { windowStub, scripts } = stubBrowser();

    expect(loadGoogleTag('AW-847451431', 'granted')).toBe(true);
    expect(scripts).toHaveLength(1);

    const layer = windowStub.dataLayer ?? [];
    expect(layer).toHaveLength(5);
    expect(Array.from(layer[0] as ArrayLike<unknown>)).toEqual([
      'consent',
      'default',
      CONSENT_DENIED_STATE,
    ]);
    expect(Array.from(layer[1] as ArrayLike<unknown>)).toEqual([
      'set',
      'ads_data_redaction',
      true,
    ]);
    expect(Array.from(layer[2] as ArrayLike<unknown>)).toEqual([
      'consent',
      'update',
      CONSENT_GRANTED_STATE,
    ]);
    expect(Array.from(layer[3] as ArrayLike<unknown>)[0]).toBe('js');
    expect(Array.from(layer[4] as ArrayLike<unknown>)).toEqual(['config', 'AW-847451431']);
  });

  it('persists consent choice and queues pending BankID signup whenever configured', () => {
    const { localStorage, sessionStorage } = stubBrowser();
    const env = { PUBLIC_GOOGLE_ADS_ID: 'AW-847451431' };

    expect(readAdsConsent()).toBeNull();
    // Unconfigured (self-hosted): never queues.
    expect(queuePendingSignup('bankid', {})).toBe(false);
    expect(sessionStorage.getItem(PENDING_SIGNUP_KEY)).toBeNull();

    // Configured (even before consent, for cookieless Advanced Consent Mode v2): queues once.
    expect(queuePendingSignup('bankid', env)).toBe(true);
    expect(consumePendingSignup()).toBe('bankid');
    // Single-use: second consume returns null.
    expect(consumePendingSignup()).toBeNull();

    writeAdsConsent('granted');
    expect(localStorage.getItem(ADS_CONSENT_KEY)).toBe('granted');
    expect(readAdsConsent()).toBe('granted');
  });

  it('fires sign_up in cookieless denied mode when undecided and granted mode when accepted', async () => {
    const env = {
      PUBLIC_GOOGLE_ADS_ID: 'AW-847451431',
      PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'SignUpLbl123',
    };

    // Unconfigured (self-hosted): zero scripts, zero events, resolves immediately.
    const unconfigured = stubBrowser();
    await trackSignUp('email', {});
    expect(unconfigured.scripts).toHaveLength(0);
    expect(unconfigured.windowStub.dataLayer).toBeUndefined();

    // Undecided: loads tag in denied cookieless mode (no consent update granted) and fires events.
    const undecided = stubBrowser();
    vi.useFakeTimers();
    const undecidedPending = trackSignUp('email', env);
    await vi.advanceTimersByTimeAsync(500);
    await undecidedPending;
    vi.useRealTimers();

    expect(undecided.scripts).toHaveLength(1);
    const undecidedCmds = (undecided.windowStub.dataLayer ?? []).map((entry) =>
      Array.from(entry as ArrayLike<unknown>),
    );
    expect(undecidedCmds.some((c) => c[0] === 'consent' && c[1] === 'update')).toBe(false);
    expect(undecidedCmds.some((c) => c[0] === 'set' && c[1] === 'ads_data_redaction' && c[2] === true)).toBe(true);
    expect(undecidedCmds.filter((c) => c[0] === 'event')).toHaveLength(2);

    // Granted: loads tag with consent update granted and pushes sign_up + conversion label.
    const granted = stubBrowser();
    writeAdsConsent('granted');
    vi.useFakeTimers();
    const pending = trackSignUp('email', env);
    await vi.advanceTimersByTimeAsync(500);
    await pending;
    vi.useRealTimers();

    expect(granted.scripts).toHaveLength(1);
    const grantedCmds = (granted.windowStub.dataLayer ?? []).map((entry) =>
      Array.from(entry as ArrayLike<unknown>),
    );
    expect(
      grantedCmds.some(
        (c) => c[0] === 'consent' && c[1] === 'update' && c[2] === CONSENT_GRANTED_STATE,
      ),
    ).toBe(true);
    const events = grantedCmds.filter((args) => args[0] === 'event');
    expect(events).toHaveLength(2);
    expect(events[0]![1]).toBe('sign_up');
    expect((events[0]![2] as Record<string, unknown>).method).toBe('email');
    expect(events[1]![1]).toBe('conversion');
    const conversionPayload = events[1]![2] as Record<string, unknown>;
    expect(conversionPayload.send_to).toBe('AW-847451431/SignUpLbl123');
    expect(conversionPayload.value).toBe(SIGNUP_CONVERSION_VALUE);
    expect(conversionPayload.currency).toBe(SIGNUP_CONVERSION_CURRENCY);
  });

  it('refuses to fire sign_up when URL still carries a token or email', async () => {
    const { scripts } = stubBrowser({ search: '?epost=kari@example.no' });
    writeAdsConsent('granted');
    await trackSignUp('email', { PUBLIC_GOOGLE_ADS_ID: 'AW-847451431' });
    expect(scripts).toHaveLength(0);
  });

  it('never injects gtag/js from signed-in company creation (/nytt-selskap/) or signed-in trackSignUp (SEC-31)', async () => {
    const { windowStub, documentStub, scripts } = stubBrowser();
    const env = { PUBLIC_GOOGLE_ADS_ID: 'AW-847451431' };
    writeAdsConsent('granted');

    // Company creation is always a signed-in flow and must never inject gtag/js.
    trackFirstCompanyCreated('999123456', env);
    trackFirstCompanyCreated('923456789', env);
    expect(scripts).toHaveLength(0);
    expect(windowStub.dataLayer).toBeUndefined();

    // Signed-in state blocks trackSignUp from injecting gtag/js too.
    (documentStub as unknown as { documentElement: { dataset: Record<string, string> } }).documentElement = {
      dataset: { auth: 'inn' },
    };
    await trackSignUp('email', env);
    expect(scripts).toHaveLength(0);
  });

  it('revokes consent and clears only Google tracking cookies, never myntos_session', () => {
    const { windowStub, writtenCookies } = stubBrowser({
      cookie: 'myntos_session=keepme; _gcl_aw=GCL.123; _ga=GA1.1.123; _ga_XYZ=GS1.1',
    });
    expect(isGoogleTrackingCookieName('myntos_session')).toBe(false);
    expect(isGoogleTrackingCookieName('_gcl_aw')).toBe(true);
    expect(isGoogleTrackingCookieName('_ga_XYZ')).toBe(true);

    loadGoogleTag('AW-847451431', 'granted');
    revokeGoogleTagConsent();

    const lastCmd = Array.from(
      (windowStub.dataLayer ?? []).at(-1) as ArrayLike<unknown>,
    );
    expect(lastCmd).toEqual(['consent', 'update', CONSENT_DENIED_STATE]);

    expect(writtenCookies.some((c) => c.startsWith('_gcl_aw='))).toBe(true);
    expect(writtenCookies.some((c) => c.startsWith('_ga='))).toBe(true);
    expect(writtenCookies.some((c) => c.startsWith('_ga_XYZ='))).toBe(true);
    expect(writtenCookies.some((c) => c.startsWith('myntos_session='))).toBe(false);

    // Direct cookie helper smoke check on clean cookie jar.
    clearGoogleTrackingCookies();
  });

  it('flushes Google/Microsoft OAuth conversions on /registrert/ and strips #ny-konto= first', async () => {
    const { windowStub, scripts } = stubBrowser({
      pathname: SIGNUP_HANDOFF_PATH,
      hash: '#ny-konto=google',
    });
    const env = {
      PUBLIC_GOOGLE_ADS_ID: 'AW-847451431',
      PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'SignUpLbl123',
    };
    writeAdsConsent('granted');

    vi.useFakeTimers();
    const pending = completeSignUpHandoff(env);
    await vi.advanceTimersByTimeAsync(1300);
    const fired = await pending;
    vi.useRealTimers();

    expect(fired).toBe(true);
    expect(windowStub.location.hash).toBe('');
    expect(scripts).toHaveLength(1);
    const events = (windowStub.dataLayer ?? [])
      .map((entry) => Array.from(entry as ArrayLike<unknown>))
      .filter((args) => args[0] === 'event');
    expect(events).toHaveLength(2);
    expect(events[0]![1]).toBe('sign_up');
    expect((events[0]![2] as Record<string, unknown>).method).toBe('google');
    expect(events[1]![1]).toBe('conversion');
    const payload = events[1]![2] as Record<string, unknown>;
    expect(payload.send_to).toBe('AW-847451431/SignUpLbl123');
    expect(payload.value).toBe(SIGNUP_CONVERSION_VALUE);
    expect(payload.currency).toBe(SIGNUP_CONVERSION_CURRENCY);
  });

  it('flushes unconsented OAuth signup on /registrert/ in cookieless denied mode (Advanced Consent Mode v2)', async () => {
    const { windowStub, scripts } = stubBrowser({
      pathname: SIGNUP_HANDOFF_PATH,
      hash: '#ny-konto=microsoft',
    });
    const env = {
      PUBLIC_GOOGLE_ADS_ID: 'AW-847451431',
      PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'SignUpLbl123',
    };

    vi.useFakeTimers();
    const pending = completeSignUpHandoff(env);
    await vi.advanceTimersByTimeAsync(1300);
    const fired = await pending;
    vi.useRealTimers();

    expect(fired).toBe(true);
    expect(windowStub.location.hash).toBe('');
    expect(scripts).toHaveLength(1);
    const cmds = (windowStub.dataLayer ?? []).map((entry) =>
      Array.from(entry as ArrayLike<unknown>),
    );
    expect(cmds.some((c) => c[0] === 'consent' && c[1] === 'update')).toBe(false);
    expect(cmds.some((c) => c[0] === 'set' && c[1] === 'ads_data_redaction' && c[2] === true)).toBe(true);
    expect(cmds.filter((c) => c[0] === 'event')).toHaveLength(2);
  });

  it('flushes queued BankID signup on /registrert/ once and resolves immediately on script error', async () => {
    const { windowStub, scripts } = stubBrowser({ pathname: SIGNUP_HANDOFF_PATH });
    const env = {
      PUBLIC_GOOGLE_ADS_ID: 'AW-847451431',
      PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'SignUpLbl123',
    };
    writeAdsConsent('granted');
    expect(queuePendingSignup('bankid', env)).toBe(true);

    // Simulate ad-blocker rejecting gtag/js: resolves immediately without waiting 1200ms.
    const pending = completeSignUpHandoff(env);
    expect(scripts).toHaveLength(1);
    scripts[0]!.onerror?.();
    expect(await pending).toBe(true);
    expect(consumePendingSignup()).toBeNull();
    const events = (windowStub.dataLayer ?? [])
      .map((entry) => Array.from(entry as ArrayLike<unknown>))
      .filter((args) => args[0] === 'event');
    expect((events[0]![2] as Record<string, unknown>).method).toBe('bankid');
  });

  it('never loads gtag/js on /registrert/ when unconfigured, without a marker, or on other routes', async () => {
    const env = {
      PUBLIC_GOOGLE_ADS_ID: 'AW-847451431',
      PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'SignUpLbl123',
    };

    // Unconfigured (self-hosted): strips fragment and makes zero requests.
    const unconfigured = stubBrowser({ pathname: SIGNUP_HANDOFF_PATH, hash: '#ny-konto=microsoft' });
    expect(await completeSignUpHandoff({})).toBe(false);
    expect(unconfigured.windowStub.location.hash).toBe('');
    expect(unconfigured.scripts).toHaveLength(0);

    // Direct visit to /registrert/ without a signup marker.
    const direct = stubBrowser({ pathname: SIGNUP_HANDOFF_PATH });
    writeAdsConsent('granted');
    expect(await completeSignUpHandoff(env)).toBe(false);
    expect(direct.scripts).toHaveLength(0);

    // Wrong path (`/`): SEC-31 keeps signed-in dashboard free of gtag/js.
    const home = stubBrowser({ pathname: '/', hash: '#ny-konto=google' });
    writeAdsConsent('granted');
    expect(await completeSignUpHandoff(env)).toBe(false);
    expect(home.windowStub.location.hash).toBe('');
    expect(home.scripts).toHaveLength(0);
  });
});

const astroSources = import.meta.glob<string>('../{layouts,pages,components}/**/*.astro', {
  query: '?raw',
  import: 'default',
  eager: true,
});

function extractScriptBodies(source: string): string[] {
  const bodies: string[] = [];
  const lower = source.toLowerCase();
  let cursor = 0;
  while (cursor < source.length) {
    const start = lower.indexOf('<script', cursor);
    if (start === -1) break;
    const afterOpen = lower[start + 7] ?? '';
    if (afterOpen !== '>' && !/\s/.test(afterOpen) && afterOpen !== '/') {
      cursor = start + 7;
      continue;
    }
    const openEnd = source.indexOf('>', start + 7);
    if (openEnd === -1) break;
    let closePos = openEnd + 1;
    let closeStart = -1;
    let closeEnd = -1;
    while (closePos < lower.length) {
      const idx = lower.indexOf('</script', closePos);
      if (idx === -1) break;
      const afterClose = lower[idx + 8] ?? '';
      if (afterClose === '>' || /\s/.test(afterClose) || afterClose === '/') {
        closeStart = idx;
        closeEnd = source.indexOf('>', idx + 8);
        break;
      }
      closePos = idx + 8;
    }
    if (closeStart === -1 || closeEnd === -1) break;
    bodies.push(source.slice(openEnd + 1, closeStart));
    cursor = closeEnd + 1;
  }
  return bodies;
}

describe('client script isolation (ad-blocker resilience)', () => {
  it('never statically imports lib/siteprefs from any client <script> block', () => {
    const entries = Object.entries(astroSources);
    expect(entries.length).toBeGreaterThan(10);

    const staticImport = /\bimport\s+(?!type\b)(?!\()[^;]*?from\s+['"][^'"]*siteprefs['"]/;
    const sideEffectImport = /\bimport\s+['"][^'"]*siteprefs['"]/;
    const offenders: string[] = [];
    const dynamicCallers: string[] = [];

    for (const [file, source] of entries) {
      for (const body of extractScriptBodies(source)) {
        if (staticImport.test(body) || sideEffectImport.test(body)) {
          offenders.push(file);
        }
        if (/import\(\s*['"][^'"]*siteprefs['"]\s*\)/.test(body)) {
          dynamicCallers.push(file);
        }
      }
    }

    expect(offenders).toEqual([]);
    expect(dynamicCallers).toContain('../layouts/BaseLayout.astro');
    expect(dynamicCallers).toContain('../pages/registrer.astro');
    expect(dynamicCallers).toContain('../pages/registrert.astro');
    expect(dynamicCallers).toContain('../pages/fullfor-registrering.astro');
    expect(dynamicCallers).toContain('../pages/nytt-selskap.astro');
  });

  it('keeps /registrert/ completely free of BaseLayout and API imports (SEC-31)', () => {
    const handoffSource = (astroSources['../pages/registrert.astro'] ?? '')
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/\/\/.*$/gm, '');
    expect(handoffSource).not.toContain('BaseLayout');
    expect(handoffSource).not.toContain('../lib/api');
    expect(handoffSource).not.toContain('../lib/company');
  });

  it('calls trackSignUp before rememberAuth on /registrer/ so email signups are not blocked by signedInHint()', () => {
    const registrerSource = (astroSources['../pages/registrer.astro'] ?? '').replace(
      /\/\/.*$/gm,
      '',
    );
    const trackIdx = registrerSource.indexOf("trackSignUp('email')");
    const rememberIdx = registrerSource.indexOf("rememberAuth('inn')");
    expect(trackIdx).toBeGreaterThan(-1);
    expect(rememberIdx).toBeGreaterThan(-1);
    expect(trackIdx).toBeLessThan(rememberIdx);
  });

  it('treats #totp_challenge in URL fragments as sensitive and keeps /logg-inn/ off static head tags', () => {
    expect(hasSensitiveUrlData('', '#totp_challenge=secret-challenge')).toBe(true);
    expect(hasSensitiveUrlData('?totp_challenge=abc', '')).toBe(false);
    expect(isStaticHeadAdsPath('/')).toBe(true);
    expect(isStaticHeadAdsPath('/priser/')).toBe(true);
    expect(isStaticHeadAdsPath('/registrer/')).toBe(true);
    expect(isStaticHeadAdsPath('/logg-inn/')).toBe(false);
    expect(isStaticHeadAdsPath('/tilbakemelding/')).toBe(false);
    expect(isStaticHeadAdsPath('/kontantstrom/')).toBe(false);
  });

  it('builds a valid inline head bootstrap script with default denied, ads_data_redaction, and config', () => {
    expect(buildGoogleTagHeadInitScript(null)).toBeNull();
    expect(buildGoogleTagHeadInitScript('AW-123&evil=1')).toBeNull();
    const snippet = buildGoogleTagHeadInitScript('AW-847451431');
    expect(snippet).not.toBeNull();
    expect(snippet).toContain(`(window.dataLayer=window.dataLayer||[]).push(arguments)`);
    expect(snippet).toContain(`gtag('consent','default',{ad_storage:'denied'`);
    expect(snippet).toContain(`gtag('set','ads_data_redaction',true)`);
    expect(snippet).toContain(`localStorage.getItem('${ADS_CONSENT_KEY}')==='granted'`);
    expect(snippet).toContain(`gtag('js',new Date())`);
    expect(snippet).toContain(`gtag('config','AW-847451431')`);
    expect(GOOGLE_TAG_INIT_ATTR).toBe('data-myntos-google-tag-init');
  });
});

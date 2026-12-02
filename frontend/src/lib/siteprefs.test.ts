/**
 * Guardrails for opt-in Google Ads tracking and Basic Consent Mode v2.
 *
 * These tests hold the privacy boundary in lib/siteprefs.ts:
 * - Zero requests before explicit consent or when unconfigured (self-hosted).
 * - Accounting pages and /tilbakemelding/ are never eligible for tracking.
 * - URLs carrying tokens or personal parameters never load gtm.js.
 * - `window.dataLayer` receives genuine `Arguments` objects (not plain arrays),
 *   with Consent Mode v2 default -> update before `gtag('js', new Date())`.
 * - Revoking consent updates Consent Mode v2 to `denied` and expires Google
 *   cookies without touching `myntos_session`.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ADS_CONSENT_KEY,
  clearGoogleTrackingCookies,
  CONSENT_DENIED_STATE,
  CONSENT_GRANTED_STATE,
  consumePendingSignup,
  GOOGLE_TAG_SCRIPT_ATTR,
  GOOGLE_TAG_SCRIPT_BASE,
  googleAdsConfig,
  hasSensitiveUrlData,
  isGoogleAdsConfigured,
  isGoogleTrackingCookieName,
  isPublicAdsPath,
  loadGoogleTag,
  normalizeAdsPath,
  PENDING_SIGNUP_KEY,
  pendingSignupMethodFromHash,
  queuePendingSignup,
  readAdsConsent,
  revokeGoogleTagConsent,
  shouldAutoLoadAdsTag,
  shouldShowConsentBanner,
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
  setAttribute: (name: string, value: string) => void;
}

function stubBrowser(options: { search?: string; hash?: string; hostname?: string; cookie?: string } = {}) {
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

  const windowStub = {
    localStorage,
    sessionStorage,
    location: {
      hostname: options.hostname ?? 'myntos.no',
      pathname: '/registrer/',
      search: options.search ?? '',
      hash: options.hash ?? '',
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

  it('shows the banner and loads nothing when undecided on a public page', () => {
    expect(shouldShowConsentBanner(base)).toBe(true);
    expect(shouldAutoLoadAdsTag(base)).toBe(false);
  });

  it('never shows the banner or loads the tag when unconfigured', () => {
    expect(shouldShowConsentBanner({ ...base, configured: false })).toBe(false);
    expect(shouldAutoLoadAdsTag({ ...base, configured: false, consent: 'granted' })).toBe(false);
  });

  it('never shows the banner or loads the tag when rejected', () => {
    expect(shouldShowConsentBanner({ ...base, consent: 'denied' })).toBe(false);
    expect(shouldAutoLoadAdsTag({ ...base, consent: 'denied' })).toBe(false);
  });

  it('auto-loads only when granted on a signed-out public page without sensitive URL data', () => {
    expect(shouldAutoLoadAdsTag({ ...base, consent: 'granted' })).toBe(true);
    expect(shouldShowConsentBanner({ ...base, consent: 'granted' })).toBe(false);

    // Never on signed-in dashboard/pages
    expect(shouldAutoLoadAdsTag({ ...base, consent: 'granted', signedIn: true })).toBe(false);
    expect(shouldShowConsentBanner({ ...base, signedIn: true })).toBe(false);

    // Never on accounting pages
    expect(
      shouldAutoLoadAdsTag({ ...base, pathname: '/kontantstrom/', consent: 'granted' }),
    ).toBe(false);
    expect(shouldShowConsentBanner({ ...base, pathname: '/kontantstrom/' })).toBe(false);

    // Never on invitation-prefilled /registrer/
    expect(
      shouldAutoLoadAdsTag({
        ...base,
        pathname: '/registrer/',
        search: '?epost=kari@example.no&neste=/invitasjon/?token=xyz',
        consent: 'granted',
      }),
    ).toBe(false);
  });
});

describe('Google tag loading, consent revocation, and conversions', () => {
  it('loads gtm.js once with Basic Consent Mode v2 default -> update and real Arguments', () => {
    const { windowStub, scripts } = stubBrowser();

    expect(loadGoogleTag('AW-847451431')).toBe(true);
    expect(loadGoogleTag('AW-847451431')).toBe(true); // idempotent
    expect(scripts).toHaveLength(1);
    expect(scripts[0]!.async).toBe(true);
    expect(scripts[0]!.src).toBe(`${GOOGLE_TAG_SCRIPT_BASE}AW-847451431`);

    const layer = windowStub.dataLayer ?? [];
    expect(layer).toHaveLength(3);
    // Google's gtm.js checks for real Arguments objects, not plain Arrays.
    for (const entry of layer) {
      expect(Object.prototype.toString.call(entry)).toBe('[object Arguments]');
    }
    expect(Array.from(layer[0] as ArrayLike<unknown>)).toEqual([
      'consent',
      'default',
      CONSENT_DENIED_STATE,
    ]);
    expect(Array.from(layer[1] as ArrayLike<unknown>)).toEqual([
      'consent',
      'update',
      CONSENT_GRANTED_STATE,
    ]);
    const jsCmd = Array.from(layer[2] as ArrayLike<unknown>);
    expect(jsCmd[0]).toBe('js');
    expect(jsCmd[1]).toBeInstanceOf(Date);
  });

  it('persists consent choice and queues pending BankID signup only when granted', () => {
    const { localStorage, sessionStorage } = stubBrowser();
    const env = { PUBLIC_GOOGLE_ADS_ID: 'AW-847451431' };

    expect(readAdsConsent()).toBeNull();
    queuePendingSignup('bankid', env);
    expect(sessionStorage.getItem(PENDING_SIGNUP_KEY)).toBeNull();

    writeAdsConsent('granted');
    expect(localStorage.getItem(ADS_CONSENT_KEY)).toBe('granted');
    expect(readAdsConsent()).toBe('granted');

    queuePendingSignup('bankid', env);
    expect(consumePendingSignup()).toBe('bankid');
    // Single-use: second consume returns null.
    expect(consumePendingSignup()).toBeNull();
  });

  it('fires sign_up only when configured, granted, and URL is clean', async () => {
    const { windowStub, scripts } = stubBrowser();
    const env = {
      PUBLIC_GOOGLE_ADS_ID: 'AW-847451431',
      PUBLIC_GOOGLE_ADS_SIGNUP_LABEL: 'SignUpLbl123',
    };

    // Undecided: zero scripts, zero events, resolves immediately.
    await trackSignUp('email', env);
    expect(scripts).toHaveLength(0);
    expect(windowStub.dataLayer).toBeUndefined();

    // Granted: loads tag and pushes sign_up + optional conversion label.
    writeAdsConsent('granted');
    vi.useFakeTimers();
    const pending = trackSignUp('email', env);
    await vi.advanceTimersByTimeAsync(500);
    await pending;
    vi.useRealTimers();

    expect(scripts).toHaveLength(1);
    const events = (windowStub.dataLayer ?? [])
      .map((entry) => Array.from(entry as ArrayLike<unknown>))
      .filter((args) => args[0] === 'event');
    expect(events).toHaveLength(2);
    expect(events[0]![1]).toBe('sign_up');
    expect((events[0]![2] as Record<string, unknown>).method).toBe('email');
    expect(events[1]![1]).toBe('conversion');
    expect((events[1]![2] as Record<string, unknown>).send_to).toBe('AW-847451431/SignUpLbl123');
  });

  it('refuses to fire sign_up when URL still carries a token or email', async () => {
    const { scripts } = stubBrowser({ search: '?epost=kari@example.no' });
    writeAdsConsent('granted');
    await trackSignUp('email', { PUBLIC_GOOGLE_ADS_ID: 'AW-847451431' });
    expect(scripts).toHaveLength(0);
  });

  it('never injects gtm.js from signed-in company creation (/nytt-selskap/) or signed-in trackSignUp (SEC-31)', async () => {
    const { windowStub, documentStub, scripts } = stubBrowser();
    const env = { PUBLIC_GOOGLE_ADS_ID: 'AW-847451431' };
    writeAdsConsent('granted');

    // Company creation is always a signed-in flow and must never inject gtm.js.
    trackFirstCompanyCreated('999123456', env);
    trackFirstCompanyCreated('923456789', env);
    expect(scripts).toHaveLength(0);
    expect(windowStub.dataLayer).toBeUndefined();

    // Signed-in state blocks trackSignUp from injecting gtm.js too.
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

    loadGoogleTag('AW-847451431');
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
});

const astroSources = import.meta.glob<string>('../{layouts,pages,components}/**/*.astro', {
  query: '?raw',
  import: 'default',
  eager: true,
});

describe('client script isolation (ad-blocker resilience)', () => {
  it('never statically imports lib/siteprefs from any client <script> block', () => {
    const entries = Object.entries(astroSources);
    expect(entries.length).toBeGreaterThan(10);

    const staticImport = /\bimport\s+(?!type\b)(?!\()[^;]*?from\s+['"][^'"]*siteprefs['"]/;
    const sideEffectImport = /\bimport\s+['"][^'"]*siteprefs['"]/;
    const offenders: string[] = [];
    const dynamicCallers: string[] = [];

    for (const [file, source] of entries) {
      const scripts = [...source.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)];
      for (const match of scripts) {
        const body = match[1] ?? '';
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
    expect(dynamicCallers).toContain('../pages/fullfor-registrering.astro');
    expect(dynamicCallers).toContain('../pages/nytt-selskap.astro');
  });

  it('treats #totp_challenge in URL fragments as sensitive', () => {
    expect(hasSensitiveUrlData('', '#totp_challenge=secret-challenge')).toBe(true);
    expect(hasSensitiveUrlData('?totp_challenge=abc', '')).toBe(false);
  });
});

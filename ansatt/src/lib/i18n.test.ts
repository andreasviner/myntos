import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  ABSENCE_KIND_LABELS,
  ABSENCE_STATUS_LABELS,
  CLAIM_STATUS_LABELS,
  ROLE_LABELS,
  SHIFT_STATUS_LABELS,
  SWAP_STATUS_LABELS,
  fmtDateNo,
  fmtDays,
  fmtHours,
  fmtNok,
} from './format';
import {
  EN_EXACT,
  LANG_STORAGE_KEY,
  applyLanguageHeader,
  currentLanguage,
  initI18n,
  isEnglish,
  normalizeLanguage,
  storedLanguage,
  syncCrossPortalLinks,
  t,
  translateText,
  withLangParam,
} from './i18n';

function makeStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => {
      store.delete(k);
    },
    setItem: (k: string, v: string) => {
      store.set(k, v);
    },
  };
}

function stubEnglish(lang: 'nb' | 'en' | null): Storage {
  const storage = makeStorage();
  if (lang !== null) storage.setItem(LANG_STORAGE_KEY, lang);
  vi.stubGlobal('window', { localStorage: storage });
  vi.stubGlobal('document', {
    documentElement: {
      dataset: lang !== null ? { lang } : {},
      lang: lang ?? 'nb',
    },
  });
  return storage;
}

describe('ansattportal i18n runtime', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('defaults cleanly to nb in Node without window or document', () => {
    expect(currentLanguage()).toBe('nb');
    expect(isEnglish()).toBe(false);
    expect(storedLanguage()).toBeNull();
    expect(t('Oversikt', 'Overview')).toBe('Oversikt');
  });

  it('normalizes language codes safely', () => {
    expect(normalizeLanguage('en')).toBe('en');
    expect(normalizeLanguage('en-GB')).toBe('en');
    expect(normalizeLanguage('EN_US')).toBe('en');
    expect(normalizeLanguage('nb')).toBe('nb');
    expect(normalizeLanguage('nb-NO')).toBe('nb');
    expect(normalizeLanguage('nn')).toBe('nb');
    expect(normalizeLanguage(null)).toBe('nb');
    expect(normalizeLanguage(undefined)).toBe('nb');
  });

  it('detects active English language from document dataset and localStorage', () => {
    stubEnglish('en');
    expect(currentLanguage()).toBe('en');
    expect(isEnglish()).toBe(true);
    expect(storedLanguage()).toBe('en');
    expect(t('Min lønn', 'My pay')).toBe('My pay');
  });

  it('applies Accept-Language matching the active UI language (nb or en)', () => {
    expect(applyLanguageHeader(undefined)).toEqual({ 'Accept-Language': 'nb' });
    expect(applyLanguageHeader({ 'Content-Type': 'application/json' })).toEqual({
      'Content-Type': 'application/json',
      'Accept-Language': 'nb',
    });
    expect(applyLanguageHeader({ 'accept-language': 'en' })).toEqual({ 'accept-language': 'en' });

    stubEnglish('en');
    expect(applyLanguageHeader(undefined)).toEqual({ 'Accept-Language': 'en' });
    expect(applyLanguageHeader({ 'Content-Type': 'application/json' })).toEqual({
      'Content-Type': 'application/json',
      'Accept-Language': 'en',
    });
    expect(applyLanguageHeader({ 'accept-language': 'nb' })).toEqual({ 'accept-language': 'nb' });

    const hdrs = applyLanguageHeader(new Headers({ 'X-Test': '1' })) as Headers;
    expect(hdrs.get('Accept-Language')).toBe('en');
    expect(hdrs.get('X-Test')).toBe('1');

    const tuples = applyLanguageHeader([['X-Test', '1']]);
    expect(tuples).toEqual([
      ['X-Test', '1'],
      ['Accept-Language', 'en'],
    ]);
  });

  it('syncs ?lang=en on cross-portal URLs without losing existing params or hashes', () => {
    expect(withLangParam('https://timelister.myntos.no/', 'en')).toBe(
      'https://timelister.myntos.no/?lang=en',
    );
    expect(withLangParam('https://timelister.myntos.no/?lang=en', 'nb')).toBe(
      'https://timelister.myntos.no/',
    );
    expect(withLangParam('https://myntos.no/konto/?tab=2#security', 'en')).toBe(
      'https://myntos.no/konto/?tab=2&lang=en#security',
    );
    expect(withLangParam('/relative/path', 'en')).toBe('/relative/path');
  });

  it('translates static copy across layout, feedback widget, and all 10 pages', () => {
    // Layout & FeedbackWidget
    expect(translateText('Hopp til innhold')).toBe('Skip to content');
    expect(translateText('Timelister ↗')).toBe('Timesheets ↗');
    expect(translateText('Regnskap ↗')).toBe('Accounting ↗');
    expect(translateText('Logg ut')).toBe('Sign out');
    expect(translateText('Hva kan vi gjøre bedre?')).toBe('How can we improve?');
    expect(translateText('Send tilbakemelding')).toBe('Send feedback');
    expect(translateText('  Ferie & fravær  ')).toBe('  Vacation & absence  ');

    // All 10 page titles & representative copy
    expect(translateText('Oversikt | Myntos Ansattportal')).toBe(
      'Overview | Myntos Employee Portal',
    );
    expect(translateText('Timer denne uken')).toBe('Hours this week');

    expect(translateText('Min lønn | Myntos Ansattportal')).toBe(
      'My pay | Myntos Employee Portal',
    );
    expect(translateText('Årlig sammenstillingsoppgave (PDF)')).toBe(
      'Annual income summary (PDF)',
    );

    expect(translateText('Vakter | Myntos Ansattportal')).toBe(
      'Shifts | Myntos Employee Portal',
    );
    expect(translateText('Ledige vakter du kan ta')).toBe('Open shifts you can claim');

    expect(translateText('Ferie & fravær | Myntos Ansattportal')).toBe(
      'Vacation & absence | Myntos Employee Portal',
    );
    expect(translateText('Søk ferie eller meld fravær')).toBe(
      'Request vacation or report absence',
    );

    expect(translateText('Utlegg & reise | Myntos Ansattportal')).toBe(
      'Expenses & travel | Myntos Employee Portal',
    );
    expect(translateText('Les kvittering med KI (bilde/PDF)')).toBe(
      'Scan receipt with AI (image/PDF)',
    );

    expect(translateText('KI-assistent | Myntos Ansattportal')).toBe(
      'AI assistant | Myntos Employee Portal',
    );
    expect(translateText('Privat ansatt-KI (null regnskapsinnsyn):')).toBe(
      'Private employee AI (zero accounting access):',
    );
    expect(translateText('Hvor mange feriedager har jeg igjen i år?')).toBe(
      'How many vacation days do I have left this year?',
    );
    expect(translateText('Lite')).toBe('Lite');
    expect(translateText('Gratis')).toBe('Free');

    expect(translateText('Konto & tilgang | Myntos Ansattportal')).toBe(
      'Account & access | Myntos Employee Portal',
    );
    expect(translateText('Språk')).toBe('Language');
    expect(translateText('Mine KI-agent- og MCP-nøkler')).toBe('My AI agent & MCP keys');

    expect(translateText('Logg inn | Myntos Ansattportal')).toBe(
      'Sign in | Myntos Employee Portal',
    );
    expect(translateText('Logg inn på Ansattportal')).toBe('Sign in to Employee Portal');

    expect(translateText('Invitasjon | Myntos Ansattportal')).toBe(
      'Invitation | Myntos Employee Portal',
    );
    expect(translateText('Godta invitasjonen')).toBe('Accept invitation');

    expect(translateText('Fant ikke siden | Myntos Ansattportal')).toBe(
      'Page not found | Myntos Employee Portal',
    );
    expect(translateText('404: Fant ikke siden')).toBe('404: Page not found');
    expect(translateText('Tilbake til oversikten')).toBe('Back to overview');
  });

  it('covers 100% of format.ts label maps in EN_EXACT', () => {
    const allMaps = [
      ROLE_LABELS,
      ABSENCE_KIND_LABELS,
      ABSENCE_STATUS_LABELS,
      CLAIM_STATUS_LABELS,
      SHIFT_STATUS_LABELS,
      SWAP_STATUS_LABELS,
    ];
    for (const map of allMaps) {
      for (const label of Object.values(map)) {
        expect(EN_EXACT[label], `Missing EN_EXACT entry for "${label}"`).toBeDefined();
      }
    }
  });

  it('translates dynamic pattern strings across all pages', () => {
    expect(translateText('Hei, Kari Nordmann!')).toBe('Hi, Kari Nordmann!');
    expect(translateText('Fjord AS · din personlige ansattportal')).toBe(
      'Fjord AS · your personal employee portal',
    );
    expect(translateText('37,50 t')).toBe('37.50 h');
    expect(translateText('Butikkmedarbeider (7,50 t)')).toBe('Butikkmedarbeider (7.50 h)');
    expect(translateText('12,5 dager')).toBe('12.5 days');
    expect(translateText('1 dager')).toBe('1 day');
    expect(translateText('2 vakter / 1 utlegg')).toBe('2 shifts / 1 expense');
    expect(
      translateText(
        'Ingen egne kommende vakter, men det ligger 3 ledige vakter du kan ta.',
      ),
    ).toBe('No upcoming shifts of your own, but there are 3 open shifts you can claim.');
    expect(translateText('Skattekort (2026)')).toBe('Tax card (2026)');
    expect(translateText('Tabell 7100')).toBe('Table 7100');
    expect(translateText('Prosentkort 34%')).toBe('Percentage card 34%');
    expect(translateText('Frikort (12 500,00 kr brukt)')).toBe(
      'Tax-free card (NOK 12,500.00 used)',
    );
    expect(translateText('Last ned 2026 (PDF)')).toBe('Download 2026 (PDF)');
    expect(translateText('Avslått: Travel uke')).toBe('Rejected: Travel uke');
    expect(translateText('2 linje(r) · 1 vedlegg')).toBe('2 lines · 1 attachment');
    expect(translateText('1 linje(r)')).toBe('1 line');
    expect(translateText('1 linje · 1 vedlegg')).toBe('1 line · 1 attachment');
    expect(translateText('3 linjer · 2 vedlegg')).toBe('3 lines · 2 attachments');
    expect(translateText('Lest kvittering: kvittering.pdf')).toBe(
      'Scanned receipt: kvittering.pdf',
    );
    expect(translateText('KI-assistenten krever skrivetilgang')).toBe(
      'AI assistant requires write access',
    );
    expect(translateText('Reversert')).toBe('Reversed');
    expect(translateText('Avlyst')).toBe('Cancelled');
    expect(translateText('Km-sats 2026: 3,50 kr/km')).toBe('Mileage rate 2026: NOK 3.50/km');
    expect(translateText('Dagsreise 6 til 12 timer (200.00 kr)')).toBe(
      'Day trip 6 to 12 hours (NOK 200.00)',
    );
    expect(translateText('Velg passord')).toBe('Choose a password');
    expect(translateText('Velg passord (minst 10 tegn)')).toBe(
      'Choose a password (at least 10 characters)',
    );
    expect(translateText('Fortsett med BankID')).toBe('Continue with BankID');
    expect(translateText('Bli med i Fjord AS')).toBe('Join Fjord AS');
    expect(translateText('Ola har invitert deg til Fjord AS.')).toBe(
      'Ola has invited you to Fjord AS.',
    );
    expect(translateText('Du er invitert til Fjord AS.')).toBe(
      'You have been invited to Fjord AS.',
    );
    expect(translateText('Du er innlogget som kari@example.no.')).toBe(
      'You are signed in as kari@example.no.',
    );
    expect(translateText('Forespørselen feilet (403).')).toBe('Request failed (403).');
    expect(translateText('30.11.2026')).toBe('30 Nov 2026');
    expect(translateText('01.07.2026 – 14.07.2026')).toBe('01 Jul 2026 – 14 Jul 2026');
    expect(translateText('1 250,50 kr')).toBe('NOK 1,250.50');
    expect(translateText('inkl. ekstra 2 500,00 kr')).toBe('incl. extra NOK 2,500.00');
    expect(translateText('Ekstra trekk: +1 500 kr/mnd · Min. 40 %')).toBe(
      'Extra withholding: +1 500 kr/mo · Min. 40%',
    );
  });

  it('formats dates, hours, days, and NOK in English when active and preserves nb default', () => {
    // nb default
    expect(fmtDateNo('2026-03-14')).toBe('14.03.2026');
    expect(fmtHours('7.5')).toBe('7,50');
    expect(fmtDays('12.5')).toBe('12,5');
    expect(fmtNok('1234.56')).toContain('kr');

    // English active
    stubEnglish('en');
    expect(fmtDateNo('2026-03-14')).toBe('14 Mar 2026');
    expect(fmtHours('7.5')).toBe('7.50');
    expect(fmtDays('12.5')).toBe('12.5');
    expect(fmtDays('25')).toBe('25');
    expect(fmtNok('1234.56')).toBe('NOK 1,234.56');
    expect(fmtNok('-50.5')).toBe('-NOK 50.50');
    expect(fmtNok('not-a-number')).toBe('NOK 0.00');
  });

  it('appends &lang=nb|en to OIDC start URL and Accept-Language: en to API requests in English', async () => {
    const apiMod = await import('./api');

    expect(apiMod.api.providerStartUrl('google', 'https://ansatt.myntos.no/')).toContain(
      '&lang=nb',
    );

    stubEnglish('en');
    expect(apiMod.api.providerStartUrl('google', 'https://ansatt.myntos.no/')).toContain(
      '&lang=en',
    );

    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ preferred_language: 'en' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const res = await apiMod.api.updateAccountPreferences('en');
    expect(res).toEqual({ preferred_language: 'en' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain('/api/v1/account/preferences');
    expect(init.method).toBe('PATCH');
    expect(init.headers).toMatchObject({
      'Content-Type': 'application/json',
      'Accept-Language': 'en',
    });
    expect((init.headers as Record<string, string>)['Idempotency-Key']).toMatch(/^[!-~]{1,128}$/);
    expect(init.body).toBe(JSON.stringify({ preferred_language: 'en' }));
  });

  it('ignores Object.prototype keys in translateText and returns plain text for non-ISO dates (zero innerHTML)', () => {
    for (const protoKey of ['constructor', 'toString', '__proto__', 'valueOf:']) {
      expect(translateText(protoKey)).toBe(protoKey);
    }
    expect(fmtDateNo('A & B')).toBe('A & B');
    expect(withLangParam('javascript:alert(1)', 'en')).toBe('javascript:alert(1)');
  });

  it('translates Kildeskatt tax cards and shift-swap dialog copy', () => {
    expect(translateText('Kildeskatt 25 %')).toBe('PAYE 25%');
    expect(translateText('Be om vaktbytte')).toBe('Request shift swap');
    expect(translateText('Begrunnelse (valgfri)')).toBe('Reason (optional)');
    expect(translateText('Avbryt')).toBe('Cancel');
  });

  it('syncs OIDC start links with explicit lang=nb|en while preserving cross-portal and feedback link rules', () => {
    const makeLink = (href: string, fb = false) => ({
      id: '',
      href,
      hasAttribute: (attr: string) => fb && attr === 'data-fb-link',
    });
    const oauthLink = makeLink('https://api.myntos.no/api/v1/auth/google/start?redirect_to=%2F&lang=en');
    const portalLink = makeLink('https://timelister.myntos.no/?lang=en');
    const fbLink = makeLink('https://myntos.no/tilbakemelding/#ref=secret', true);
    const hostileLink = makeLink('https://evil-myntos.no/?next=1');
    vi.stubGlobal('window', { location: { origin: 'https://ansatt.myntos.no' } });
    vi.stubGlobal('document', {
      querySelectorAll: () => [oauthLink, portalLink, fbLink, hostileLink],
    });

    syncCrossPortalLinks('nb');
    expect(oauthLink.href).toBe('https://api.myntos.no/api/v1/auth/google/start?redirect_to=%2F&lang=nb');
    expect(portalLink.href).toBe('https://timelister.myntos.no/');
    expect(fbLink.href).toBe('https://myntos.no/tilbakemelding/#ref=secret');
    expect(hostileLink.href).toBe('https://evil-myntos.no/?next=1');

    syncCrossPortalLinks('en');
    expect(oauthLink.href).toBe('https://api.myntos.no/api/v1/auth/google/start?redirect_to=%2F&lang=en');
    expect(portalLink.href).toBe('https://timelister.myntos.no/?lang=en');
    expect(fbLink.href).toBe('https://myntos.no/tilbakemelding/#ref=secret');
    expect(hostileLink.href).toBe('https://evil-myntos.no/?next=1');
  });

  it('translates absence and agent key validation messages', () => {
    expect(translateText('Velg både fra-dato og til-dato.')).toBe(
      'Choose both a start date and an end date.',
    );
    expect(translateText('Til-dato kan ikke være før fra-dato.')).toBe(
      'End date cannot be before start date.',
    );
    expect(translateText('Oppgi et navn på nøkkelen.')).toBe('Enter a name for the key.');
    expect(translateText('Tabell 7100 / 35 %')).toBe('Table 7100 / 35%');
    expect(translateText('Tabell 7100 / 35,5 %')).toBe('Table 7100 / 35.5%');
  });

  it('preserves ?lang=en in initI18n and PortalShell pre-paint bootstrap even when localStorage throws', () => {
    const throwingWindow = {
      location: { origin: 'https://ansatt.myntos.no', search: '?lang=en' },
      get localStorage(): Storage {
        throw new DOMException('Blocked', 'SecurityError');
      },
    };
    const docEl = { dataset: {} as Record<string, string>, lang: 'nb' };
    vi.stubGlobal('window', throwingWindow);
    vi.stubGlobal('document', {
      documentElement: docEl,
      title: 'Oversikt | Myntos Ansattportal',
      body: null,
      querySelectorAll: () => [],
    });

    initI18n();
    expect(docEl.dataset.lang).toBe('en');
    expect(docEl.lang).toBe('en');
    expect(docEl.dataset.i18nReady).toBe('true');

    // Verify shared PortalShell parses ?lang= before touching localStorage inside an inner try/catch.
    const shellPath = resolve(
      dirname(fileURLToPath(import.meta.url)),
      '../../../portal-shared/layouts/PortalShell.astro',
    );
    const shellSrc = readFileSync(shellPath, 'utf8');
    const urlLangIdx = shellSrc.indexOf("new URLSearchParams(window.location.search).get('lang')");
    const localStorageIdx = shellSrc.indexOf('window.localStorage');
    expect(urlLangIdx).toBeGreaterThan(-1);
    expect(localStorageIdx).toBeGreaterThan(urlLangIdx);
  });
});

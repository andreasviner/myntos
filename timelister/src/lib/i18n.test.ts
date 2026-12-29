import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, request, streamEmployeeChat } from './api';
import {
  entryKindLabel,
  fmtDateNo,
  fmtHours,
  fmtHoursUnit,
  fmtShortDateNo,
  fmtSignedHours,
  fmtSignedHoursUnit,
  periodStatusLabel,
  roleLabel,
  weekdayShort,
} from './format';
import {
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

function makeStorage(initial: Record<string, string> = {}): Storage {
  const store = new Map<string, string>(Object.entries(initial));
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

function stubLanguage(lang: 'nb' | 'en' | null): void {
  const storage = makeStorage(lang ? { [LANG_STORAGE_KEY]: lang } : {});
  vi.stubGlobal('window', { localStorage: storage });
  vi.stubGlobal('document', {
    documentElement: {
      dataset: lang ? { lang } : {},
      lang: lang ?? 'nb',
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('timelister i18n language detection & headers', () => {
  it('defaults safely to Norwegian Bokmål in Node without DOM globals', () => {
    expect(currentLanguage()).toBe('nb');
    expect(isEnglish()).toBe(false);
    expect(storedLanguage()).toBeNull();
    expect(t('Min uke', 'My week')).toBe('Min uke');
  });

  it('normalizes BCP-47 language codes', () => {
    expect(normalizeLanguage('en')).toBe('en');
    expect(normalizeLanguage('en-GB')).toBe('en');
    expect(normalizeLanguage('en_US')).toBe('en');
    expect(normalizeLanguage('nb')).toBe('nb');
    expect(normalizeLanguage('nn-NO')).toBe('nb');
    expect(normalizeLanguage(null)).toBe('nb');
    expect(normalizeLanguage(undefined)).toBe('nb');
  });

  it('reads active language from documentElement dataset and localStorage', () => {
    stubLanguage('en');
    expect(currentLanguage()).toBe('en');
    expect(isEnglish()).toBe(true);
    expect(storedLanguage()).toBe('en');
    expect(t('Min uke', 'My week')).toBe('My week');

    stubLanguage('nb');
    expect(currentLanguage()).toBe('nb');
    expect(isEnglish()).toBe(false);
  });

  it('applies Accept-Language matching the active UI language (nb or en)', () => {
    stubLanguage('nb');
    expect(applyLanguageHeader(undefined)).toEqual({ 'Accept-Language': 'nb' });
    expect(applyLanguageHeader({ 'Content-Type': 'application/json' })).toEqual({
      'Content-Type': 'application/json',
      'Accept-Language': 'nb',
    });
    expect(applyLanguageHeader({ 'accept-language': 'en' })).toEqual({ 'accept-language': 'en' });

    stubLanguage('en');
    expect(applyLanguageHeader(undefined)).toEqual({ 'Accept-Language': 'en' });
    expect(applyLanguageHeader({ 'Content-Type': 'application/json' })).toEqual({
      'Content-Type': 'application/json',
      'Accept-Language': 'en',
    });
    expect(applyLanguageHeader({ 'accept-language': 'nb' })).toEqual({ 'accept-language': 'nb' });
    expect(applyLanguageHeader([['X-Test', '1']])).toEqual([
      ['X-Test', '1'],
      ['Accept-Language', 'en'],
    ]);
    const h = applyLanguageHeader(new Headers({ 'X-Test': '1' })) as Headers;
    expect(h.get('Accept-Language')).toBe('en');
    expect(h.get('X-Test')).toBe('1');
  });

  it('syncs cross-portal URLs with ?lang=en only in English', () => {
    expect(withLangParam('https://ansatt.myntos.no/', 'en')).toBe('https://ansatt.myntos.no/?lang=en');
    expect(withLangParam('https://myntos.no/konto/?tab=1', 'en')).toBe(
      'https://myntos.no/konto/?tab=1&lang=en',
    );
    expect(withLangParam('https://myntos.no/konto/?tab=1&lang=en', 'nb')).toBe(
      'https://myntos.no/konto/?tab=1',
    );
  });

  it('attaches Accept-Language, localized errors, OIDC &lang=nb|en, and preferences PATCH in api.ts', async () => {
    stubLanguage('nb');
    expect(api.providerStartUrl('google', 'https://timelister.myntos.no/')).toContain('&lang=nb');

    stubLanguage('en');
    expect(api.providerStartUrl('google', 'https://timelister.myntos.no/')).toContain('&lang=en');

    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ preferred_language: 'en' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await api.updateAccountPreferences('en');
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(/\/api\/v1\/account\/preferences$/),
      expect.objectContaining({
        method: 'PATCH',
        headers: expect.objectContaining({
          'Content-Type': 'application/json',
          'Accept-Language': 'en',
        }),
        body: JSON.stringify({ preferred_language: 'en' }),
      }),
    );

    fetchMock.mockResolvedValueOnce(new Response('', { status: 500 }));
    await expect(request('/api/v1/auth/me')).rejects.toThrow(
      'Something went wrong on our end. Please try again in a moment.',
    );

    fetchMock.mockResolvedValueOnce(
      new Response('event: ferdig\ndata: {"thread":{"id":2}}\n\n', {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      }),
    );
    await streamEmployeeChat(1, 2, { content: 'hi', level: 'free', surface: 'timelister' }, {});
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringMatching(/\/meldinger\/strom$/),
      expect.objectContaining({
        headers: expect.objectContaining({ 'Accept-Language': 'en' }),
      }),
    );
  });
});

describe('timelister translateText dictionary and regex coverage across all pages', () => {
  it('translates PortalLayout chrome, navigation, banners, and footer', () => {
    expect(translateText('Hopp til innhold')).toBe('Skip to content');
    expect(translateText('Timelister')).toBe('Timesheets');
    expect(translateText('Min uke')).toBe('My week');
    expect(translateText('KI-assistent')).toBe('AI assistant');
    expect(translateText('Godkjenning & team')).toBe('Approvals & team');
    expect(translateText('Ansattportal ↗')).toBe('Employee portal ↗');
    expect(translateText('Regnskap ↗')).toBe('Accounting ↗');
    expect(translateText('Bytt til mørkt tema')).toBe('Switch to dark theme');
    expect(translateText('Logg ut')).toBe('Sign out');
    expect(translateText('Du byttet selskap i en annen fane.')).toBe(
      'You switched companies in another tab.',
    );
    expect(translateText('Last siden på nytt')).toBe('Reload page');
    expect(translateText('Gi tilbakemelding')).toBe('Send feedback');
    expect(translateText('Konto & tilgang')).toBe('Account & access');
    expect(translateText('Personvern')).toBe('Privacy policy');
  });

  it('translates FeedbackWidget copy and validation messages', () => {
    expect(translateText('Tilbakemelding')).toBe('Feedback');
    expect(translateText('Hva kan vi gjøre bedre?')).toBe('How can we improve?');
    expect(translateText('Fortell kort hva du opplevde, savner eller ville hatt annerledes …')).toBe(
      'Briefly describe what you experienced, miss, or would like changed …',
    );
    expect(translateText('Åpne tilbakemeldingssiden ↗')).toBe('Open feedback page ↗');
    expect(translateText('Skriv litt mer, minst 10 tegn, så vi forstår hva det gjelder.')).toBe(
      'Please write a bit more, at least 10 characters, so we understand what this is about.',
    );
    expect(translateText('Takk! Tilbakemeldingen er sendt.')).toBe(
      'Thank you! Your feedback has been sent.',
    );
  });

  it('translates all 7 page titles', () => {
    expect(translateText('Min uke | Myntos Timelister')).toBe('My week | Myntos Timesheets');
    expect(translateText('KI-assistent | Myntos Timelister')).toBe(
      'AI assistant | Myntos Timesheets',
    );
    expect(translateText('Godkjenning & team | Myntos Timelister')).toBe(
      'Approvals & team | Myntos Timesheets',
    );
    expect(translateText('Konto & tilgang | Myntos Timelister')).toBe(
      'Account & access | Myntos Timesheets',
    );
    expect(translateText('Logg inn | Myntos Timelister')).toBe('Sign in | Myntos Timesheets');
    expect(translateText('Invitasjon | Myntos Timelister')).toBe('Invitation | Myntos Timesheets');
    expect(translateText('Fant ikke siden | Myntos Timelister')).toBe(
      'Page not found | Myntos Timesheets',
    );
  });

  it('translates index.astro (Min uke) static & dynamic strings', () => {
    expect(translateText('Live stempling')).toBe('Live timer');
    expect(translateText('Ukesskjema (Man–Søn)')).toBe('Weekly timesheet (Mon–Sun)');
    expect(translateText('Send inn uke til godkjenning')).toBe('Submit week for approval');
    expect(translateText('Uke 12 · 16.03–22.03.2026')).toBe('Week 12 · 16 Mar–22 Mar 2026');
    expect(translateText('Uke 12 er sendt inn til godkjenning.')).toBe(
      'Week 12 has been submitted for approval.',
    );
    expect(translateText('37,50 t')).toBe('37.50 h');
    expect(translateText('+1,25 t')).toBe('+1.25 h');
    expect(translateText('Totalt 37,50 t')).toBe('Total 37.50 h');
    expect(translateText('(5 føringer · 30,00 t fakturerbar)')).toBe(
      '(5 entries · 30.00 h billable)',
    );
    expect(translateText('(1 føringer · 7,50 t fakturerbar)')).toBe('(1 entry · 7.50 h billable)');
    expect(translateText('Beregnet: 7,50 t')).toBe('Calculated: 7.50 h');
    expect(translateText('Stempling lagret: 2,50 t på Prosjekt X.')).toBe(
      'Timer saved: 2.50 h on Prosjekt X.',
    );
    expect(translateText('Kopierte 4 registreringer fra forrige uke.')).toBe(
      'Copied 4 entries from the previous week.',
    );
    expect(
      translateText('Timelisten ble avvist: Mangler kommentar. Rett opp timene og send inn på nytt.'),
    ).toBe('The timesheet was rejected: Mangler kommentar. Correct the hours and submit again.');
    expect(translateText('P-01 Nordlys · Utvikling (på pause)')).toBe(
      'P-01 Nordlys · Utvikling (paused)',
    );
    expect(translateText('Utvikling · Overtid 50 % · Ikke fakturerbar')).toBe(
      'Utvikling · Overtime 50% · Non-billable',
    );
  });

  it('translates ki.astro, godkjenning.astro, konto.astro, logg-inn.astro, invitasjon.astro, and 404.astro', () => {
    // ki.astro
    expect(translateText('Privat timeliste-KI (null regnskapsinnsyn):')).toBe(
      'Private timesheet AI (zero accounting access):',
    );
    expect(translateText('Oppsummer timene mine denne uken')).toBe('Summarize my hours this week');
    expect(translateText('Bruk Lite')).toBe('Use Lite');
    expect(translateText('Ultra er ikke tilgjengelig på nåværende plan')).toBe(
      'Ultra is not available on the current plan',
    );
    expect(translateText('85 %')).toBe('85%');
    expect(translateText('Bekreft og registrer timer')).toBe('Confirm and log hours');

    // godkjenning.astro
    expect(translateText('Teamets ukeoversikt')).toBe('Team weekly overview');
    expect(translateText('Uke 12 (16.03–22.03.2026)')).toBe('Week 12 (16 Mar–22 Mar 2026)');
    expect(translateText('Godkjente 3 timelister.')).toBe('Approved 3 timesheets.');
    expect(translateText('Godkjente 1 timelister.')).toBe('Approved 1 timesheet.');
    expect(translateText('Overført til lønnskjøring 2026-03.')).toBe(
      'Transferred to payroll run 2026-03.',
    );
    expect(translateText('Invitasjon opprettet for kari@bedrift.no.')).toBe(
      'Invitation created for kari@bedrift.no.',
    );
    expect(translateText('(Eier)')).toBe('(Owner)');
    expect(translateText('(Regnskapsfører)')).toBe('(Accountant)');
    expect(translateText('(Revisor)')).toBe('(Auditor)');
    expect(translateText('(Salg og faktura)')).toBe('(Sales & invoicing)');
    expect(translateText('(Tilbud og ordre)')).toBe('(Quotes & orders)');
    expect(translateText('16.03.2026 – 22.03.2026')).toBe('16 Mar 2026 – 22 Mar 2026');

    // konto.astro
    expect(translateText('Språk')).toBe('Language');
    expect(translateText('Mine KI-agent- og MCP-nøkler')).toBe('My AI agent & MCP keys');
    expect(translateText(' Passord, passnøkler og tofaktor-innstillinger administreres på ')).toBe(
      ' Password, passkeys, and two-factor settings are managed at ',
    );

    // logg-inn.astro & invitasjon.astro
    expect(translateText('Logg inn på Timelister')).toBe('Sign in to Timesheets');
    expect(translateText('Fortsett med Google')).toBe('Continue with Google');
    expect(translateText('Bli med i Nordlys AS')).toBe('Join Nordlys AS');
    expect(translateText('Ola Nordmann har invitert deg til Nordlys AS.')).toBe(
      'Ola Nordmann has invited you to Nordlys AS.',
    );
    expect(translateText('Du er invitert til Nordlys AS.')).toBe(
      'You have been invited to Nordlys AS.',
    );
    expect(
      translateText('Du er innlogget som kari@bedrift.no. Klikk under for å godta invitasjonen.'),
    ).toBe('You are signed in as kari@bedrift.no. Click below to accept the invitation.');
    expect(translateText('Velg passord')).toBe('Choose a password');
    expect(translateText('Velg passord (minst 14 tegn)')).toBe(
      'Choose password (at least 14 characters)',
    );
    expect(translateText('16.03.2026')).toBe('16 Mar 2026');

    // 404.astro
    expect(translateText('404: Fant ikke siden')).toBe('404: Page not found');
    expect(translateText('Tilbake til Min uke')).toBe('Back to My week');
  });
});

describe('timelister format helpers in English vs Norwegian', () => {
  it('formats hours, dates, weekdays, and status/role labels in English when active', () => {
    stubLanguage('en');
    expect(fmtHours('7.5')).toBe('7.50');
    expect(fmtHours(0)).toBe('0.00');
    expect(fmtSignedHours('1.25')).toBe('+1.25');
    expect(fmtSignedHours('-0.5')).toBe('-0.50');
    expect(fmtHoursUnit('7.5')).toBe('7.50 h');
    expect(fmtSignedHoursUnit('1.25')).toBe('+1.25 h');
    expect(fmtDateNo('2026-03-16')).toBe('16 Mar 2026');
    expect(fmtShortDateNo('2026-03-16')).toBe('16 Mar');
    expect(weekdayShort(0)).toBe('Mon');
    expect(weekdayShort(6)).toBe('Sun');
    expect(entryKindLabel('normal')).toBe('Regular hours');
    expect(entryKindLabel('overtid_50')).toBe('Overtime 50%');
    expect(periodStatusLabel('innsendt')).toBe('Pending approval');
    expect(periodStatusLabel('overfort_lonn')).toBe('Transferred to payroll');
    expect(roleLabel('ansatt')).toBe('Employee (timesheets & employee portal only)');
  });

  it('keeps Norwegian formatting identical when nb is active', () => {
    stubLanguage('nb');
    expect(fmtHours('7.5')).toBe('7,50');
    expect(fmtSignedHours('1.25')).toBe('+1,25');
    expect(fmtHoursUnit('7.5')).toBe('7,50 t');
    expect(fmtDateNo('2026-03-16')).toBe('16.03.2026');
    expect(fmtShortDateNo('2026-03-16')).toBe('16.03');
    expect(weekdayShort(0)).toBe('Man');
    expect(weekdayShort(6)).toBe('Søn');
    expect(entryKindLabel('normal')).toBe('Normaltid');
    expect(periodStatusLabel('innsendt')).toBe('Til godkjenning');
    expect(roleLabel('ansatt')).toBe('Ansatt (kun timelister & ansattportal)');
  });

  it('syncs OIDC start links with explicit lang=nb|en while preserving cross-portal and feedback link rules', () => {
    const makeLink = (href: string, fb = false) => ({
      href,
      hasAttribute: (attr: string) => fb && attr === 'data-fb-link',
    });
    const oauthLink = makeLink('https://api.myntos.no/api/v1/auth/google/start?redirect_to=%2F&lang=en');
    const portalLink = makeLink('https://ansatt.myntos.no/?lang=en');
    const fbLink = makeLink('https://myntos.no/tilbakemelding/#ref=secret', true);
    vi.stubGlobal('document', {
      querySelectorAll: (sel: string) =>
        sel === 'a[href]' ? [oauthLink, portalLink, fbLink] : [portalLink],
    });

    syncCrossPortalLinks('nb');
    expect(oauthLink.href).toBe('https://api.myntos.no/api/v1/auth/google/start?redirect_to=%2F&lang=nb');
    expect(portalLink.href).toBe('https://ansatt.myntos.no/');
    expect(fbLink.href).toBe('https://myntos.no/tilbakemelding/#ref=secret');

    syncCrossPortalLinks('en');
    expect(oauthLink.href).toBe('https://api.myntos.no/api/v1/auth/google/start?redirect_to=%2F&lang=en');
    expect(portalLink.href).toBe('https://ansatt.myntos.no/?lang=en');
    expect(fbLink.href).toBe('https://myntos.no/tilbakemelding/#ref=secret');
  });

  it('translates quick-entry, preset, date-range, and agent key validation messages', () => {
    expect(translateText('Velg en dato.')).toBe('Choose a date.');
    expect(translateText('Pause må være et helt tall mellom 0 og 480 minutter.')).toBe(
      'Break must be a whole number between 0 and 480 minutes.',
    );
    expect(translateText('Pausen må være kortere enn arbeidstiden.')).toBe(
      'Break must be shorter than the work duration.',
    );
    expect(translateText('Velg både fra- og til-dato.')).toBe('Choose both start and end dates.');
    expect(translateText('Fra-dato kan ikke være etter til-dato.')).toBe(
      'Start date cannot be after end date.',
    );
    expect(translateText('Kopierte 1 registrering fra forrige uke.')).toBe(
      'Copied 1 entry from the previous week.',
    );
    expect(translateText('Godkjente 1 timeliste.')).toBe('Approved 1 timesheet.');
    expect(translateText('Oppgi navn på aktiviteten.')).toBe('Enter an activity name.');
    expect(translateText('Oppgi et navn på nøkkelen.')).toBe('Enter a name for the key.');
  });

  it('guards against Object.prototype keys, preserves plain-text fallback dates, and ignores non-http links', () => {
    for (const protoKey of ['constructor', 'toString', '__proto__', 'valueOf:']) {
      expect(translateText(protoKey)).toBe(protoKey);
    }
    expect(roleLabel('constructor')).toBe('constructor');
    expect(entryKindLabel('toString')).toBe('toString');
    expect(fmtDateNo('A & B')).toBe('A & B');
    expect(withLangParam('javascript:alert(1)', 'en')).toBe('javascript:alert(1)');
  });

  it('preserves ?lang=en in initI18n even when localStorage throws SecurityError', () => {
    const docEl = { dataset: {} as Record<string, string>, lang: 'nb' };
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', search: '?lang=en' },
      get localStorage(): Storage {
        throw new DOMException('Blocked', 'SecurityError');
      },
    });
    vi.stubGlobal('document', {
      documentElement: docEl,
      title: 'Min uke | Myntos Timelister',
      body: null,
      querySelectorAll: () => [],
    });

    initI18n();
    expect(docEl.dataset.lang).toBe('en');
    expect(docEl.lang).toBe('en');
    expect(docEl.dataset.i18nReady).toBe('true');
  });
});

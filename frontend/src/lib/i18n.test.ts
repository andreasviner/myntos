import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  resetClientErrorReporting,
  setClientErrorReportingEnabled,
} from './clienterrors';
import {
  applyDomLanguage,
  applyLanguageHeader,
  currentLanguage,
  currentLocale,
  initI18n,
  isEnglish,
  LANG_STORAGE_KEY,
  normalizeLanguage,
  normalizeTextKey,
  setActiveBundleForTest,
  t,
  translateSubtree,
  translateText,
  type TranslationBundle,
} from './i18n';
import { detectSystemAlertSlot, looksLikeUntranslatedNorwegian } from './i18n/audit';
import { EN_COMMON } from './i18n/en/common';
import { nbDateToEn } from './i18n/en/helpers';
import { loadRouteBundle } from './i18n/en/routes';
import { CALLBACK_ERRORS } from './providers';

function mergeBundle(pageBundle: TranslationBundle | null): TranslationBundle {
  return pageBundle
    ? {
        exact: { ...EN_COMMON.exact, ...pageBundle.exact },
        patterns: [...(pageBundle.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
      }
    : EN_COMMON;
}

function makeMockEl(tagName: string, attrs = new Map<string, string>()) {
  return {
    nodeType: 1,
    tagName,
    parentElement: null,
    hasAttribute: (k: string) => attrs.has(k),
    getAttribute: (k: string) => attrs.get(k) ?? null,
    setAttribute: (k: string, v: string) => {
      attrs.set(k, v);
    },
  };
}

async function withMockDom<T>(doc: Record<string, unknown>, fn: () => T | Promise<T>): Promise<T> {
  const g = globalThis as Record<string, unknown>;
  g.Node = { ELEMENT_NODE: 1, TEXT_NODE: 3 };
  g.NodeFilter = { SHOW_ELEMENT: 1, SHOW_TEXT: 4 };
  g.HTMLInputElement = class {};
  g.document = doc;
  try {
    return await fn();
  } finally {
    delete g.Node;
    delete g.NodeFilter;
    delete g.HTMLInputElement;
    delete g.document;
  }
}

function mockStorage(initial: Record<string, string> = {}) {
  const store = new Map<string, string>(Object.entries(initial));
  const localStorage: Storage = {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.get(key) ?? null;
    },
    key(index: number) {
      return [...store.keys()][index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, value);
    },
  };
  (globalThis as unknown as { window?: { localStorage: Storage } }).window = { localStorage };
  return store;
}

afterEach(() => {
  delete (globalThis as unknown as { window?: unknown }).window;
  setActiveBundleForTest(null);
});

describe('frontend i18n runtime', () => {
  it('defaults to Norwegian Bokmål when no browser choice is stored', () => {
    expect(currentLanguage()).toBe('nb');
    expect(isEnglish()).toBe(false);
    expect(currentLocale()).toBe('nb-NO');
    expect(t('Lagre', 'Save')).toBe('Lagre');
  });

  it('normalizes BCP-47 language tags cleanly', () => {
    expect(normalizeLanguage('en')).toBe('en');
    expect(normalizeLanguage('en-GB')).toBe('en');
    expect(normalizeLanguage('en_US')).toBe('en');
    expect(normalizeLanguage('nb')).toBe('nb');
    expect(normalizeLanguage('nb-NO')).toBe('nb');
    expect(normalizeLanguage('fr')).toBe('nb');
    expect(normalizeLanguage(null)).toBe('nb');
  });

  it('switches helpers and Accept-Language header when localStorage selects English', () => {
    mockStorage({ [LANG_STORAGE_KEY]: 'en' });
    expect(currentLanguage()).toBe('en');
    expect(isEnglish()).toBe(true);
    expect(currentLocale()).toBe('en-GB');
    expect(t('Lagre', 'Save')).toBe('Save');

    expect(applyLanguageHeader(undefined)).toEqual({ 'Accept-Language': 'en' });
    expect(applyLanguageHeader({ 'Content-Type': 'application/json' })).toEqual({
      'Content-Type': 'application/json',
      'Accept-Language': 'en',
    });
    // Does not overwrite an explicit caller header.
    expect(applyLanguageHeader({ 'Accept-Language': 'nb' })).toEqual({ 'Accept-Language': 'nb' });
  });

  it('sends explicit Accept-Language: nb in default Norwegian mode', () => {
    mockStorage({ [LANG_STORAGE_KEY]: 'nb' });
    expect(applyLanguageHeader(undefined)).toEqual({ 'Accept-Language': 'nb' });
    expect(applyLanguageHeader({ 'Content-Type': 'application/json' })).toEqual({
      'Content-Type': 'application/json',
      'Accept-Language': 'nb',
    });
    // Preserves an explicit caller header.
    expect(applyLanguageHeader({ 'accept-language': 'en' })).toEqual({ 'accept-language': 'en' });
    const hdrs = applyLanguageHeader(new Headers({ 'X-Test': '1' })) as Headers;
    expect(hdrs.get('Accept-Language')).toBe('nb');
    expect(hdrs.get('X-Test')).toBe('1');
    expect(applyLanguageHeader([['X-Test', '1']])).toEqual([
      ['X-Test', '1'],
      ['Accept-Language', 'nb'],
    ]);
  });

  it('translates exact strings, whitespace padding, trailing punctuation, and regex patterns', () => {
    expect(normalizeTextKey('  Lagre \n  endringer  ')).toBe('Lagre endringer');
    expect(translateText('Logg inn', EN_COMMON)).toBe('Sign in');
    expect(translateText('  Faktura  ', EN_COMMON)).toBe('  Invoices  ');
    expect(translateText('Kunde:', EN_COMMON)).toBe('Customer:');
    expect(translateText('Kontoplan…', EN_COMMON)).toBe('Chart of accounts…');
    expect(translateText('Innloggingen ble avbrutt.', EN_COMMON)).toBe('Sign-in was cancelled.');
    expect(translateText('Språk i Myntos', EN_COMMON)).toBe('Language in Myntos');
    expect(translateText('Flyttet fra 31. jan. 2027 (søndag)', EN_COMMON)).toBe(
      'Moved from 31 Jan 2027 (Sunday)',
    );
    expect(translateText('Flyttet fra 31 Jan 2027 (søndag)', EN_COMMON)).toBe(
      'Moved from 31 Jan 2027 (Sunday)',
    );
    expect(translateText('Flyttet fra 05. apr. 2026 (Første påskedag)', EN_COMMON)).toBe(
      'Moved from 05 Apr 2026 (Easter Sunday)',
    );
    expect(translateText('Opprinnelig 31. mai 2027', EN_COMMON)).toBe('Original 31 May 2027');
    expect(translateText('Opprinnelig 31 May 2027', EN_COMMON)).toBe('Original 31 May 2027');
  });

  it('never resolves Object.prototype keys in translateText', () => {
    for (const protoKey of ['constructor', 'toString', '__proto__', 'valueOf', 'toString:']) {
      expect(translateText(protoKey, EN_COMMON)).toBe(protoKey);
    }
  });

  it('translates Altinn party access summaries and deleted tag on /nytt-selskap/', async () => {
    const routeBundle = await loadRouteBundle('/nytt-selskap/');
    expect(routeBundle).not.toBeNull();
    const merged = mergeBundle(routeBundle);
    expect(translateText('Slettet', merged)).toBe('Deleted');
    expect(translateText('Allerede tilgang', merged)).toBe('Already have access');
    expect(translateText('Sett opp eget', merged)).toBe('Set up own books');
    expect(translateText('Innstillinger', merged)).toBe('Settings');
    expect(translateText('Satt opp som «Gammelt navn AS»', merged)).toBe(
      'Set up as "Gammelt navn AS"',
    );
    expect(translateText('Innehaver', merged)).toBe('Sole proprietor');
    expect(translateText('Daglig leder, Styrets leder', merged)).toBe(
      'Managing director, Chair of the board',
    );
    expect(translateText('Merverdiavgift, Skatt næring, Lønn + 3 til', merged)).toBe(
      'VAT, Business tax, Payroll + 3 more',
    );
    expect(translateText('byggesoknad, dyrehold, fiske + 2 til', merged)).toBe(
      'byggesoknad, dyrehold, fiske + 2 more',
    );
    // Unrelated prose with commas must not be touched by the party-access rule.
    expect(translateText('Daglig leder, eller styreleder', merged)).toBe(
      'Daglig leder, eller styreleder',
    );
    expect(translateText('LINDEMAN SOLUTIONS, avd Oslo', merged)).toBe(
      'LINDEMAN SOLUTIONS, avd Oslo',
    );
  });

  it('contains no em dashes in EN_COMMON or any route translation bundle', async () => {
    const samplePaths = [
      '/',
      '/funksjoner/',
      '/personvern/',
      '/databehandleravtale/',
      '/status/',
      '/bankpriser/',
      '/kid-og-ocr/',
      '/voec-og-importmva/',
      '/llms/',
      '/ordbok/',
      '/kalkulator/',
      '/gratis-regnskapsprogram/',
      '/sammenlign/',
      '/logg-inn/',
      '/organisasjon/',
      '/kontantstrom/',
      '/faktura/',
      '/bank/',
      '/mva/',
      '/lonn/',
      '/analyse/',
    ];
    const bundles = [
      EN_COMMON,
      ...(await Promise.all(samplePaths.map((p) => loadRouteBundle(p)))),
    ];
    const offenders: string[] = [];
    for (const bundle of bundles) {
      if (!bundle) continue;
      for (const [k, v] of Object.entries(bundle.exact)) {
        if (k.includes('\u2014') || v.includes('\u2014')) offenders.push(`${k} => ${v}`);
      }
      for (const rule of bundle.patterns ?? []) {
        if (rule.pattern.source.includes('\u2014')) offenders.push(rule.pattern.source);
        if (typeof rule.replace === 'string' && rule.replace.includes('\u2014')) {
          offenders.push(rule.replace);
        }
      }
    }
    expect(offenders).toEqual([]);
  });

  it('translates textarea placeholders without mutating textarea text content', async () => {
    const bookkeeping = await loadRouteBundle('/kontantstrom/');
    expect(bookkeeping).not.toBeNull();
    const merged = mergeBundle(bookkeeping);

    const attrs = new Map<string, string>([['placeholder', 'Hva gjaldt betalingen?']]);
    const textarea = makeMockEl('TEXTAREA', attrs);
    const innerText = {
      nodeType: 3,
      nodeValue: 'Hva gjaldt betalingen?',
      parentElement: textarea,
    };

    await withMockDom({ createTreeWalker: () => ({ nextNode: () => null }) }, () => {
      translateSubtree(textarea as unknown as Node, merged);
      translateSubtree(innerText as unknown as Node, merged);
    });

    expect(attrs.get('placeholder')).toBe('What was the payment for?');
    expect(innerText.nodeValue).toBe('Hva gjaldt betalingen?');
    expect(translateText('Medium, Smart og Ultra krever en KI-plan.', merged)).toBe(
      'Medium, Smart, and Ultra require an AI plan.',
    );
    expect(translateText('Se KI-planene', merged)).toBe('See AI plans');
    expect(translateText('Last ned importmal (.xlsx)', merged)).toBe(
      'Download Import Template (.xlsx)',
    );
  });

  it('translates all /faktura/ tabs and dynamic invoice copy', async () => {
    const routeBundle = await loadRouteBundle('/faktura/');
    expect(routeBundle).not.toBeNull();
    const merged = mergeBundle(routeBundle);

    expect(translateText('Fakturaer', merged)).toBe('Invoices');
    expect(translateText('Faste fakturaer', merged)).toBe('Recurring invoices');
    expect(translateText('Innstillinger', merged)).toBe('Settings');
    expect(translateText('Prosentrabatt (%)', merged)).toBe('Percentage discount (%)');
    expect(translateText('Utsted delkreditnota', merged)).toBe('Issue partial credit note');
    expect(translateText('Utsted full kreditnota', merged)).toBe('Issue full credit note');
    expect(translateText('Pauset', merged)).toBe('Paused');
    expect(translateText('Ikke forfalt', merged)).toBe('Not due');
  });

  it('translates backend ledger labels, reversals, tax codes, accounts, deadlines, and forecast warnings', async () => {
    const publicBundle = await loadRouteBundle('/');
    expect(publicBundle).not.toBeNull();
    const merged = mergeBundle(publicBundle);

    expect(translateText('Antall', merged)).toBe('Count');
    expect(translateText('Innbetaling på faktura', merged)).toBe('Invoice payment');
    expect(translateText('Betaling av leverandørfaktura', merged)).toBe('Supplier invoice payment');
    expect(translateText('Sammensatt bilag', merged)).toBe('Composite voucher');
    expect(translateText('Salg med 25 % mva', merged)).toBe('Sales with 25% VAT');
    expect(translateText('Refusjon: varekjøp', merged)).toBe('Refund: purchases of goods');
    expect(translateText('Kreditnota: salg med 25 % mva', merged)).toBe(
      'Credit note: sales with 25% VAT',
    );
    expect(translateText('1: 25 % – Inngående mva, høy sats', merged)).toBe(
      '1: 25% – Input VAT, standard rate',
    );
    expect(translateText('0: Ingen merverdiavgiftsbehandling', merged)).toBe(
      '0: No VAT treatment',
    );
    expect(translateText('3000 Salgsinntekt, avgiftspliktig høy sats', merged)).toBe(
      '3000 Sales revenue, standard VAT rate',
    );
    expect(translateText('A-melding for november 2026', merged)).toBe('A-melding for November 2026');
    expect(translateText('Mva-melding for 5. termin 2026 (september-oktober)', merged)).toBe(
      'VAT return for Term 5 2026 (September–October)',
    );
    expect(translateText('Skattemeldingen for 2026', merged)).toBe('Tax return for 2026');
    expect(translateText('Forskuddsskatt for 2026, 1. termin', merged)).toBe(
      'Advance tax for 2026, instalment 1',
    );
    expect(translateText('Norge', merged)).toBe('Norway');
    expect(translateText('EØS', merged)).toBe('EEA');
  });

  it('translates optgroup label attributes', async () => {
    const attrs = new Map<string, string>([['label', 'Import og omvendt avgiftsplikt']]);
    const optgroup = makeMockEl('OPTGROUP', attrs);
    await withMockDom({ createTreeWalker: () => ({ nextNode: () => null }) }, () => {
      translateSubtree(optgroup as unknown as Node, EN_COMMON);
    });
    expect(attrs.get('label')).toBe('Import and reverse charge');
  });

  it('translates Altinn systembruker advanced picker and unverified copy on /organisasjon/', async () => {
    const adminBundle = await loadRouteBundle('/organisasjon/');
    expect(adminBundle).not.toBeNull();
    const merged = mergeBundle(adminBundle);
    expect(translateText('Avansert: velg hvilke tjenester som skal inkluderes', merged)).toBe(
      'Advanced: choose which services to include',
    );
    expect(translateText('Avansert: endre tilganger for systembruker', merged)).toBe(
      'Advanced: change system user permissions',
    );
    expect(translateText('Kun aksjonærregisteroppgaven (RF-1086)', merged)).toBe(
      'Only the shareholder register return (RF-1086)',
    );
    expect(translateText('Alle anbefalte', merged)).toBe('All recommended');
    expect(translateText('Velg minst en tjeneste før du oppretter forespørsel.', merged)).toBe(
      'Select at least one service before creating a request.',
    );
    expect(translateText('Opprett ny forespørsel med valgte tjenester', merged)).toBe(
      'Create new request with selected services',
    );
    expect(translateText('Bekreft via Altinn-systembruker →', merged)).toBe(
      'Verify via Altinn system user →',
    );
    expect(
      translateText(
        'For å sende aksjonærregisteroppgaven (RF-1086) og andre oppgaver direkte fra Myntos trenger selskapet en godkjent systembruker i Altinn. Godkjenningen i Altinn bekrefter samtidig selskapet i Myntos, uten separat ID-porten-samtykke.',
        merged,
      ),
    ).toBe(
      'To submit the shareholder register return (RF-1086) and other filings directly from Myntos, the company needs an approved system user in Altinn. Approving it in Altinn also verifies the company in Myntos, without a separate ID-porten consent.',
    );
    expect(
      translateText(
        'Tilkoblingen til Altinn er godkjent. Myntos kan sende på vegne av selskapet for: Aksjonærregisteroppgaven (RF-1086), Frister hos Skatteetaten.',
        merged,
      ),
    ).toBe(
      'The Altinn connection is approved. Myntos can submit on behalf of the company for: Shareholder register return (RF-1086), Deadlines at Skatteetaten.',
    );
  });

  it('translates PSD2 fee gate, dynamic cost confirmation, and /innkommende/ pay-now copy', async () => {
    const invBundle = await loadRouteBundle('/innkommende/');
    expect(invBundle).not.toBeNull();
    const merged = mergeBundle(invBundle);
    expect(translateText('Godkjenn og betal nå', merged)).toBe('Approve and pay now');
    expect(translateText('Betaling via Myntos krever gebyravtale', merged)).toBe(
      'Paying via Myntos requires a fee agreement',
    );
    expect(translateText('Gå til gebyravtale', merged)).toBe('Go to fee agreement');
    expect(translateText('Bekreft betaling via Myntos', merged)).toBe('Confirm payment via Myntos');
    expect(translateText('Ikke vis denne igjen', merged)).toBe("Don't show this again");
    expect(
      translateText(
        'Er du sikker? Dette vil koste 61,25 kr + 2,50 kr i transaksjonsgebyr (eks. mva).',
        merged,
      ),
    ).toBe('Are you sure? This will cost 61,25 kr + 2,50 kr in transaction fee (excl. VAT).');
    expect(
      translateText('Er du sikker? Dette vil koste 500,00 € + 0 kr i transaksjonsgebyr.', merged),
    ).toBe('Are you sure? This will cost 500,00 € + NOK 0 in transaction fee.');
    expect(
      translateText(
        'Priser (eks. mva): 3,75 kr per innenlands betaling, 6,50 kr per innenlands lønnstransaksjon og 1,25 kr for utenlandsbetaling. Påløpte gebyrer samles opp og faktureres månedlig først når totalen når 150,00 kr (påløpt nå: 12,50 kr).',
        merged,
      ),
    ).toBe(
      'Pricing (excl. VAT): 3,75 kr per domestic payment, 6,50 kr per domestic salary transaction, and 1,25 kr for international payments. Accrued fees roll over and are invoiced monthly only once the total reaches 150,00 kr (accrued so far: 12,50 kr).',
    );

    const orgBundle = await loadRouteBundle('/organisasjon/');
    expect(orgBundle).not.toBeNull();
    const orgMerged = mergeBundle(orgBundle);
    expect(translateText('Priser per gjennomført betaling', orgMerged)).toBe(
      'Prices per completed payment',
    );
    expect(translateText('Fakturering og påløpt beløp', orgMerged)).toBe(
      'Invoicing and accrued amount',
    );
    expect(translateText('Godkjenn gebyravtale', orgMerged)).toBe('Accept fee agreement');
    expect(translateText('Aktiv gebyravtale', orgMerged)).toBe('Active fee agreement');
    expect(translateText('Påløpt 37,50 kr av 100,00 kr eks. mva.', orgMerged)).toBe(
      'Accrued 37,50 kr of 100,00 kr excl. VAT.',
    );
    expect(translateText('2 til godkjenning', orgMerged)).toBe('2 awaiting approval');
    expect(
      translateText(
        'Gebyrer samles opp fra måned til måned og faktureres først når ufakturert beløp når 150,00 kr (eks. mva).',
        orgMerged,
      ),
    ).toBe(
      'Fees roll over from month to month and are invoiced only once the unbilled total reaches 150,00 kr (excl. VAT).',
    );
  });

  it('translates new external filing, bulk VAT, register filter, and overview strings', async () => {
    const [mvaBundle, ameldingBundle, bookkeepingBundle, overviewBundle] = await Promise.all([
      loadRouteBundle('/mva/'),
      loadRouteBundle('/amelding/'),
      loadRouteBundle('/kontantstrom/'),
      loadRouteBundle('/'),
    ]);

    const mvaMerged = mergeBundle(mvaBundle);
    expect(translateText('Bokfør også mva-oppgjøret i regnskapet', mvaMerged)).toBe(
      'Also post the VAT settlement to the ledger',
    );
    expect(translateText('Sjekk betalinger hos Skatteetaten', mvaMerged)).toBe(
      'Check payments with Skatteetaten',
    );

    const amMerged = mergeBundle(ameldingBundle);
    expect(
      translateText(
        'Forhåndsvisning klar fra PDF (Januar 2026). Kontroller tallene før du importerer.',
        amMerged,
      ),
    ).toBe('Preview ready from PDF (January 2026). Review the figures before importing.');
    expect(translateText('Før lønnsutbetaling', amMerged)).toBe('Record salary payout');

    const bkMerged = mergeBundle(bookkeepingBundle);
    expect(translateText('Endre mva-kode på flere', bkMerged)).toBe('Change VAT code on multiple');
    expect(translateText('Endret mva-kode til 86 på 3 betalinger.', bkMerged)).toBe(
      'Updated VAT code to 86 on 3 payments.',
    );
    expect(translateText('Viser 12 betalinger (flere finnes)', bkMerged)).toBe(
      'Showing 12 payments (more available)',
    );
    expect(translateText('1. termin (jan–feb)', bkMerged)).toBe('Period 1 (Jan–Feb)');
    expect(translateText('Utbetalt skyldig nettolønn', bkMerged)).toBe(
      'Net salary liability payment',
    );
    expect(translateText('Innbetalt skyldig arbeidsgiveravgift', bkMerged)).toBe(
      "Employer's NIC (AGA) liability payment",
    );

    const ovMerged = mergeBundle(overviewBundle);
    expect(translateText('Resultat →', ovMerged)).toBe('Profit & loss →');
    expect(
      translateText(
        'Fra bank/kasse · ikke betalt ut ennå: 45 000,00 kr skyldig lønn/trekk, 2 500,00 kr kredittkort',
        ovMerged,
      ),
    ).toBe(
      'Bank/cash · not paid out yet: 45 000,00 kr payroll/tax payable, 2 500,00 kr credit card',
    );
    expect(translateText('E-postadressen din mangler.', ovMerged)).toBe(
      'Your email address is missing.',
    );
    expect(translateText('Legg inn e-postadresse', ovMerged)).toBe('Add email address');

    const releaseBundle = await loadRouteBundle('/frigjor-epost/');
    expect(releaseBundle).not.toBeNull();
    const authMerged = mergeBundle(releaseBundle);
    expect(translateText('Frigjør e-postadresse | Myntos', authMerged)).toBe(
      'Release email address | Myntos',
    );
    expect(translateText('Frigjør e-postadressen', authMerged)).toBe('Release email address');
    expect(translateText('E-postadressen er frigjort', authMerged)).toBe('Email address released');
    expect(translateText('Ingen bekreftet e-postadresse', authMerged)).toBe(
      'No confirmed email address',
    );
    expect(
      translateText(
        'E-postadressen er lagret. Vi har sendt en bekreftelseslenke til kari@example.no.',
        authMerged,
      ),
    ).toBe('Email address saved. We have sent a confirmation link to kari@example.no.');
  });

  it('syncs lang query parameters on rendered OAuth, ID-porten, payslip PDF, and cross-portal links without reloading', async () => {
    const makeAnchor = (initialHref: string) => {
      let currentHref = initialHref;
      return {
        get href() {
          return currentHref;
        },
        set href(next: string) {
          currentHref = next;
        },
        getAttribute(name: string) {
          return name === 'href' ? currentHref : null;
        },
      };
    };

    const crossPortalLink = makeAnchor('https://timelister.myntos.no/timer/');
    const bankidLink = makeAnchor(
      'https://api.myntos.no/api/v1/auth/bankid/start?redirect_to=%2F&lang=nb',
    );
    const googleLink = makeAnchor(
      'https://api.myntos.no/api/v1/auth/google/start?redirect_to=%2Fkonto%2F&intent=link',
    );
    const idportenLink = makeAnchor(
      'https://api.myntos.no/api/v1/skatt/idporten/start?redirect_to=%2Fmva%2F&purpose=mva&lang=nb',
    );
    const payslipLink = makeAnchor(
      'https://api.myntos.no/api/v1/companies/12/lonn/kjoringer/5/lonnsslipp/99/pdf?lang=nb',
    );
    const relativePayslipLink = makeAnchor('/api/v1/companies/12/lonn/kjoring/5/pdf');
    const unrelatedAuthLink = makeAnchor('https://api.myntos.no/api/v1/auth/providers');

    const allLinks = [
      crossPortalLink,
      bankidLink,
      googleLink,
      idportenLink,
      payslipLink,
      relativePayslipLink,
      unrelatedAuthLink,
    ];

    const g = globalThis as unknown as {
      window?: { localStorage: Storage; location?: { origin: string; pathname: string } };
      document?: unknown;
    };
    mockStorage({ [LANG_STORAGE_KEY]: 'nb' });
    g.window!.location = { origin: 'https://myntos.no', pathname: '/' };
    setActiveBundleForTest(EN_COMMON);

    g.document = {
      title: 'Myntos',
      body: null,
      documentElement: { lang: 'nb', dataset: { lang: 'nb' } },
      querySelectorAll(selector: string) {
        if (selector.includes('timelister.myntos.no')) {
          return allLinks.filter(
            (a) =>
              a.href.includes('timelister.myntos.no') || a.href.includes('ansatt.myntos.no'),
          );
        }
        if (selector.includes('/api/v1/auth/')) {
          return allLinks.filter(
            (a) =>
              a.href.includes('/api/v1/auth/') ||
              a.href.includes('/api/v1/skatt/idporten/start') ||
              a.href.includes('/lonn/kjoring'),
          );
        }
        return [];
      },
    };

    try {
      await applyDomLanguage('en');
      expect(new URL(crossPortalLink.href).searchParams.get('lang')).toBe('en');
      expect(new URL(bankidLink.href).searchParams.get('lang')).toBe('en');
      expect(new URL(bankidLink.href).searchParams.get('redirect_to')).toBe('/');
      expect(new URL(googleLink.href).searchParams.get('lang')).toBe('en');
      expect(new URL(googleLink.href).searchParams.get('intent')).toBe('link');
      expect(new URL(idportenLink.href).searchParams.get('lang')).toBe('en');
      expect(new URL(idportenLink.href).searchParams.get('purpose')).toBe('mva');
      expect(new URL(payslipLink.href).searchParams.get('lang')).toBe('en');
      expect(relativePayslipLink.href).toBe('/api/v1/companies/12/lonn/kjoring/5/pdf?lang=en');
      expect(unrelatedAuthLink.href).toBe('https://api.myntos.no/api/v1/auth/providers');

      await applyDomLanguage('nb');
      expect(translateText('Lagre')).toBe('Lagre');
      expect(new URL(crossPortalLink.href).searchParams.has('lang')).toBe(false);
      expect(new URL(bankidLink.href).searchParams.get('lang')).toBe('nb');
      expect(new URL(googleLink.href).searchParams.get('lang')).toBe('nb');
      expect(new URL(idportenLink.href).searchParams.get('lang')).toBe('nb');
      expect(new URL(payslipLink.href).searchParams.get('lang')).toBe('nb');
      expect(relativePayslipLink.href).toBe('/api/v1/companies/12/lonn/kjoring/5/pdf?lang=nb');
      expect(unrelatedAuthLink.href).toBe('https://api.myntos.no/api/v1/auth/providers');
    } finally {
      delete g.document;
    }
  });

  it('translates shared helper and dynamic <script> strings across route bundles', async () => {
    // Shared src/lib helpers in EN_COMMON (available on every route)
    expect(translateText('Laster hjelpeartikkel …', EN_COMMON)).toBe('Loading help article …');
    expect(translateText('Kopiert 1920', EN_COMMON)).toBe('Copied 1920');
    expect(translateText('Kopier 1920', EN_COMMON)).toBe('Copy 1920');
    expect(translateText('Leser bilde 1 av 3 (kvittering.jpg) …', EN_COMMON)).toBe(
      'Reading image 1 of 3 (kvittering.jpg) …',
    );
    expect(
      translateText(
        'Teksten fra bildene er lagt inn, men ett bilde hadde ingen lesbar tekst. Se over før du sender.',
        EN_COMMON,
      ),
    ).toBe(
      'Text from the images has been inserted, but one image had no readable text. Review before sending.',
    );
    expect(translateText('7,5 t', EN_COMMON)).toBe('7.5 h');
    expect(translateText('40 t', EN_COMMON)).toBe('40 h');
    expect(translateText('3 ubehandlede fakturaer i Innboks', EN_COMMON)).toBe(
      '3 unprocessed invoices in Inbox',
    );
    expect(translateText('Bokførte betalingen som bilag 2026-0014.', EN_COMMON)).toBe(
      'Posted payment as voucher 2026-0014.',
    );
    expect(translateText('Skatteetaten · MVA 1. termin 2026', EN_COMMON)).toBe(
      'Skatteetaten · VAT 1. termin 2026',
    );
    expect(translateText('Før betaling', EN_COMMON)).toBe('Record payment');

    const [pub, auth, admin, books, inv, bank, tax] = await Promise.all([
      loadRouteBundle('/planer/'),
      loadRouteBundle('/konto/'),
      loadRouteBundle('/organisasjon/'),
      loadRouteBundle('/regnskap/'),
      loadRouteBundle('/tilbud/'),
      loadRouteBundle('/oppgjor/'),
      loadRouteBundle('/aksjonaer/'),
    ]);

    expect(translateText('Kjøp AI Start', mergeBundle(pub))).toBe('Buy AI Start');
    expect(
      translateText('Bekreft identiteten din for å koble Google til Myntos-kontoen.', mergeBundle(auth)),
    ).toBe('Verify your identity to link Google to your Myntos account.');
    expect(
      translateText('Tidligere meldinger i samtalen (4)', mergeBundle(admin)),
    ).toBe('Previous messages in the conversation (4)');
    expect(
      translateText('1 betaling(er) fra bunten sendt til banken og klare for BankID-godkjenning.', mergeBundle(admin)),
    ).toBe('1 payment from the batch sent to the bank and ready for BankID approval.');
    expect(
      translateText('Bankkobling (PSD2): 1 tilkoblet konto · Ikke synkronisert ennå', mergeBundle(books)),
    ).toBe('Bank connection (PSD2): 1 connected account · Not synced yet');
    expect(translateText('IB: 12 500,00 kr', mergeBundle(books))).toBe('OB: 12 500,00 kr');
    expect(translateText('UB: 18 000,00 kr', mergeBundle(books))).toBe('CB: 18 000,00 kr');
    expect(translateText('Lag ordrebekreftelse', mergeBundle(inv))).toBe('Create order confirmation');
    expect(translateText('1 tilkoblet bankkonto · Oppdatert 2026-04-10', mergeBundle(bank))).toBe(
      '1 connected bank account · Updated 2026-04-10',
    );
    expect(
      translateText('Dagsoppgjøret er bokført som bilag 2026-0099', mergeBundle(bank)),
    ).toBe('The daily settlement has been posted as voucher 2026-0099');
    expect(
      translateText('2026-01-15 · Stiftelse (klasse 01)', mergeBundle(tax)),
    ).toBe('2026-01-15 · Incorporation (class 01)');
    expect(translateText('Aksjeklasse 01', mergeBundle(tax))).toBe('Share class 01');
    expect(translateText('Rediger aksjeklasse 01 Ordinære aksjer', mergeBundle(tax))).toBe(
      'Edit share class 01 Ordinary shares',
    );
    expect(translateText('Må rettes før innsending av RF-1086', mergeBundle(tax))).toBe(
      'Must be fixed before submitting RF-1086',
    );
    expect(translateText('Må rettes før innsending av årsregnskapet', mergeBundle(tax))).toBe(
      'Must be fixed before submitting the annual accounts',
    );
    expect(translateText('Må rettes før innsending av skattemeldingen', mergeBundle(tax))).toBe(
      'Must be fixed before submitting the tax return',
    );
    expect(translateText('Merknader til kontroll', mergeBundle(tax))).toBe('Notes to review');
    // Multi-word Norwegian sentences starting with "Aksjeklasse " must never be half-translated.
    const rawFinding =
      'Aksjeklasse 01 (Ordinære aksjer) har ingen aksjonærer i 2026. Skatteetaten krever minst ett underskjema ved innsending.';
    expect(translateText(rawFinding, mergeBundle(tax))).toBe(rawFinding);
    expect(
      translateText('Periode 2026-T1 · Renter 120,00 kr · Gebyr 50,00 kr', mergeBundle(tax)),
    ).toBe('Period 2026-T1 · Interest 120,00 kr · Fee 50,00 kr');
  });

  it('prevents greedy single-word prefix patterns across all bundles from half-translating Norwegian sentences', async () => {
    const routes = [
      '/',
      '/logg-inn/',
      '/innstillinger/',
      '/bilag/',
      '/faktura/',
      '/bank/',
      '/lonn/',
      '/aksjonaer/',
      '/lager/',
    ];
    const bundles = await Promise.all(routes.map((r) => loadRouteBundle(r)));
    const probes = [
      'Aksjeklasse 01 (Ordinære aksjer) har ingen aksjonærer i 2026. Skatteetaten krever minst ett underskjema ved innsending.',
      'Konto 1700 Forskuddsbetalt kostnad finnes ikke i kontoplanen ennå.',
      'Bilag 2026-0001 er allerede reversert eller rettet i regnskapet.',
      'Faktura 1001 kan ikke bokføres fordi regnskapsåret er avsluttet.',
      'Tilbud 2026-01 er utløpt og kan ikke sendes til kunden.',
      'Periode 2026-03 er låst og kan ikke endres før du låser den opp.',
      'Frist 31.05.2026 er overskredet og meldingen kan ikke sendes uten retting.',
      'Beløp 1000 kr stemmer ikke med saldoen i hovedboken.',
    ];

    for (const pageBundle of bundles) {
      const merged = mergeBundle(pageBundle);
      for (const probe of probes) {
        const out = translateText(probe, merged);
        // Either untouched (so no Frankenstein half-translation) or fully translated into clean English.
        if (out !== probe) {
          expect(looksLikeUntranslatedNorwegian(out)).toBe(false);
        }
      }
    }
  });

  it('detects untranslated Norwegian in findings containers and reports zero-PII client leak', async () => {
    expect(
      looksLikeUntranslatedNorwegian(
        'Share class 01 (Ordinære aksjer) har ingen aksjonærer i 2026.',
      ),
    ).toBe(true);
    expect(
      looksLikeUntranslatedNorwegian("Company 'Ola og Kari fra Bergen AS' was not found."),
    ).toBe(false);
    expect(looksLikeUntranslatedNorwegian('Tax expense has fractions of an øre.')).toBe(false);

    const makeEl = (tagName: string, id: string, classes: string[], parent: unknown = null) => ({
      nodeType: 1,
      tagName,
      id,
      parentElement: parent,
      classList: { contains: (c: string) => classes.includes(c) },
      hasAttribute: () => false,
      getAttribute: () => null,
    });

    const findingsBox = makeEl('SECTION', 'errors-box', ['findings-box', 'errors']);
    const list = makeEl('UL', 'errors', ['findings-list'], findingsBox);
    const li = makeEl('LI', '', [], list);
    expect(detectSystemAlertSlot(li as unknown as Element)).toBe('findings');

    const regularDiv = makeEl('DIV', 'main', ['card']);
    expect(detectSystemAlertSlot(regularDiv as unknown as Element)).toBeNull();

    // Verify translateSubtree sends a single zero-PII report for a leaked finding, never user text.
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    const g = globalThis as unknown as {
      window?: { location: { origin: string; pathname: string } };
      fetch?: typeof fetch;
    };
    const prevWindow = g.window;
    const prevFetch = g.fetch;
    resetClientErrorReporting();
    setClientErrorReportingEnabled(true);
    g.window = { location: { origin: 'https://myntos.no', pathname: '/aksjonaer/' } };
    g.fetch = fetchMock as unknown as typeof fetch;
    const leakedText = {
      nodeType: 3,
      parentElement: li,
      nodeValue: 'Konto 9876 for Hemmelig AS finnes ikke i kontoplanen.',
    };
    let yielded = false;
    try {
      await withMockDom(
        {
          createTreeWalker: () => ({
            nextNode: () => {
              if (yielded) return null;
              yielded = true;
              return leakedText;
            },
          }),
        },
        () => translateSubtree(leakedText as unknown as Node, { exact: {} }),
      );
    } finally {
      resetClientErrorReporting();
      g.window = prevWindow;
      g.fetch = prevFetch;
    }

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body ?? '{}')) as {
      kind?: string;
      exception?: string;
      page?: string;
      frames?: Array<{ file: string; function: string }>;
    };
    expect(body.kind).toBe('untranslated_en_ui');
    expect(body.exception).toBe('I18nLeakError');
    expect(body.page).toBe('/aksjonaer/');
    expect(body.frames?.[0]?.function).toBe('i18n.findings');
    expect(JSON.stringify(body)).not.toContain('Hemmelig');
    expect(JSON.stringify(body)).not.toContain('9876');
  });

  it('translates enPlan quota notices, glossary_shared terms/patterns, and Regnskapsfører role hints', async () => {
    const [kontohjelpBundle, bkBundle] = await Promise.all([
      loadRouteBundle('/kontohjelp/'),
      loadRouteBundle('/inngaende-balanse/'),
    ]);

    // common.ts quota patterns using enPlan()
    expect(
      translateText(
        'Ukekvoten i KI Start er brukt opp (0 % igjen). Nullstilles mandag 4. januar.',
        EN_COMMON,
      ),
    ).toBe('Weekly quota in AI Start is used up (0% left). Resets Monday 4 January.');
    expect(translateText('KI Pluss: 40 % igjen denne uken.', EN_COMMON)).toBe(
      'AI Plus: 40% left this week.',
    );
    expect(
      translateText('Kvoten i KI Pro er brukt opp. Neste måned starter 1. februar.', EN_COMMON),
    ).toBe('Quota in AI Pro is used up. Next month starts 1 February.');
    expect(
      translateText('Kvoten i KI Ekspert er brukt opp til 1. mars.', EN_COMMON),
    ).toBe('Quota in AI Expert is used up until 1 March.');
    expect(translateText('KI Pluss: 25 % igjen, til 1. april.', EN_COMMON)).toBe(
      'AI Plus: 25% left, until 1 April.',
    );

    // glossary_shared exact + dynamic representasjon short_definition pattern
    const khMerged = mergeBundle(kontohjelpBundle);
    expect(
      translateText(
        'Merverdiavgiften du legger på når du selger varer og tjenester til kundene dine. Alle avgiftssatser (25 %, 15 %, 12 %, 11,11 %) bokføres samlet på konto 2700 med eksakt SAF-T mva-kode på hver linje (ikke egne underkontoer per sats) fram til mva-oppgjøret på 2740.',
        khMerged,
      ),
    ).toBe(
      'The VAT you add when selling goods and services to customers. All VAT rates (25%, 15%, 12%, 11.11%) are posted together on account 2700 with the exact SAF-T VAT code on each line (not separate sub-accounts per rate) until VAT settlement on 2740.',
    );
    expect(
      translateText(
        'Tiltak som retter seg utad mot personer som ikke er knyttet til bedriften (kunder, leverandører, forretningsforbindelser), typisk mat og drikke på restaurant. Som hovedregel uten skattefradrag (unntatt beskjeden bevertning uten brennevin, inntil 608 kr per person i 2027 og 625 kr per person i 2028) og alltid uten mva-fradrag.',
        khMerged,
      ),
    ).toBe(
      'Hospitality directed externally toward people outside the company (clients, suppliers, business contacts), typically restaurant meals and drinks. Generally non-deductible for tax (except modest catering without spirits, up to NOK 608 per person in 2027 and NOK 625 per person in 2028) and never deductible for VAT.',
    );
    expect(
      translateText(
        'På /perioder/ kan administrator, regnskapsfører eller eier låse avstemte måneder og inspisere den kronologiske hendelsesloggen.',
        khMerged,
      ),
    ).toBe(
      'On /perioder/, an administrator, accountant, or owner can lock reconciled months and inspect the chronological event log.',
    );

    // Updated ledger:chart role copy including Regnskapsfører
    const bkMerged = mergeBundle(bkBundle);
    expect(
      translateText(
        'Bare en administrator, regnskapsfører eller eier kan legge til kontoer i kontoplanen.',
        bkMerged,
      ),
    ).toBe('Only an administrator, accountant, or owner can add accounts to the chart of accounts.');
    expect(
      translateText(
        'Bare en administrator, regnskapsfører eller eier kan sette opp avdelinger, prosjekter og driftsgrener.',
        bkMerged,
      ),
    ).toBe('Only an administrator, accountant, or owner can set up departments, projects, and branches.');
  });

  it('matches all 7 unshadowed specific EN patterns and shared PSD2 translations across bundles', async () => {
    const [productBundle, aiBundle, orgBundle, invBundle, bankBundle] = await Promise.all([
      loadRouteBundle('/priser/'),
      loadRouteBundle('/ki/'),
      loadRouteBundle('/organisasjon/'),
      loadRouteBundle('/faktura/'),
      loadRouteBundle('/bank/'),
    ]);

    const prodMerged = mergeBundle(productBundle);
    expect(translateText('199 kr / md eks. mva (248,75 kr inkl. mva)', prodMerged)).toBe(
      'NOK 199 / mo excl. VAT (NOK 248.75 incl. VAT)',
    );

    const aiMerged = mergeBundle(aiBundle);
    expect(translateText('Periode: 01.01.2026 til 31.12.2026', aiMerged)).toBe(
      'Period: 01.01.2026 to 31.12.2026',
    );

    const orgMerged = mergeBundle(orgBundle);
    expect(
      translateText('Betaling bokført som bilag 42 og avstemt mot banklinjen.', orgMerged),
    ).toBe('Payment posted as voucher 42 and reconciled against the bank line.');
    expect(translateText('Betaling bokført som bilag 42.', orgMerged)).toBe(
      'Payment posted as voucher 42.',
    );

    const invMerged = mergeBundle(invBundle);
    expect(
      translateText(
        'Bokført verdi på 2400: 11 500,00 kr. La feltet stå tomt for 0,00 kr i valutadifferanse.',
        invMerged,
      ),
    ).toBe('Booked value on 2400: 11 500,00 kr. Leave blank for 0.00 NOK currency difference.');
    expect(translateText('Avregnet beløp i NOK', invMerged)).toBe('Settled amount in NOK');
    expect(
      translateText(
        'Fakturadato endret til 14. jan. 2026. Ny faktura 2026-0042 er klar, og tidligere faktura er kreditert i bakgrunnen. Innbetaling på 1 250,00 kr er overført automatisk.',
        invMerged,
      ),
    ).toBe(
      'Invoice date changed to 14 Jan 2026. New invoice 2026-0042 is ready, and the previous invoice has been credited in the background. Payment of 1 250,00 kr has been transferred automatically.',
    );
    expect(translateText('Bilag 123 er bokført.', invMerged)).toBe('Voucher 123 has been posted.');

    // Shared PSD2 keys and patterns work identically across /bank/ and /organisasjon/
    const bankMerged = mergeBundle(bankBundle);
    for (const merged of [bankMerged, orgMerged]) {
      expect(translateText('Klar for godkjenning', merged)).toBe('Ready for approval');
      expect(
        translateText('Utland / valuta · Leverandør AS · 500 EUR', merged),
      ).toBe('International / FX · Leverandør AS · 500 EUR');
      expect(
        translateText('Gebyravtale godkjent 14. jan. 2026 (versjon v1) Faktura-e-post: post@eksempel.no.', merged),
      ).toBe('Fee agreement accepted 14 Jan 2026 (version v1) Billing email: post@eksempel.no.');
    }
  });

  it('prevents Wave 15 cross-bundle and intra-bundle regex shadowing in EN', async () => {
    const [orgBundle, invBundle, mvaBundle, lonnBundle] = await Promise.all([
      loadRouteBundle('/organisasjon/'),
      loadRouteBundle('/faktura/'),
      loadRouteBundle('/mva/'),
      loadRouteBundle('/lonn/'),
    ]);

    // #82: Sist synket on /organisasjon/ must reach common.ts instead of company_admin_core /^Sist (.+)$/
    const orgMerged = mergeBundle(orgBundle);
    expect(translateText('Sist synket 14. jan. 2026', orgMerged)).toBe('Last synced 14 Jan 2026');
    expect(translateText('Sist 14. jan. 2026', orgMerged)).toBe('Last 14 Jan 2026');

    // #83: PSD2 dialog metadata patterns must not be shadowed on /faktura/ or /mva/, and Melding: translates
    const invMerged = mergeBundle(invBundle);
    expect(
      translateText(
        'Forfall 14. jan. 2026 · Ref E2E-123 · Melding: Faktura 42 · Kurs 11,50 · Belastes 1 150,00 kr · Feil: Timeout',
        invMerged,
      ),
    ).toBe(
      'Due 14 Jan 2026 · Ref E2E-123 · Message: Faktura 42 · Rate 11,50 · Charged 1 150,00 kr · Error: Timeout',
    );
    expect(translateText('Forfall 14. jan. 2026', invMerged)).toBe('Due 14 Jan 2026');

    const mvaMerged = mergeBundle(mvaBundle);
    expect(
      translateText('Konto 7694.05.24802 · KID 123456 · Frist 10. apr. 2026', mvaMerged),
    ).toBe('Account 7694.05.24802 · KID 123456 · Due 10 Apr 2026');
    expect(translateText('Konto 7694.05.24802 · KID 123456', mvaMerged)).toBe(
      'Account 7694.05.24802 · KID 123456',
    );
    // #109: Frist fra Skatteetaten must reach ledger_catalog instead of tax_yearend /^Frist (.+)$/
    expect(translateText('Frist fra Skatteetaten (10. apr. 2026)', mvaMerged)).toBe(
      'Deadline from Skatteetaten (10. apr. 2026)',
    );
    expect(translateText('Frist 10. apr. 2026', mvaMerged)).toBe('Due 10 Apr 2026');

    // #109: /mnd salary patterns on /lonn/ must beat generic comma-list pattern
    const lonnMerged = mergeBundle(lonnBundle);
    expect(
      translateText('55 000,00 kr/mnd (100 %, fra 1. jan. 2026, kode 1234)', lonnMerged),
    ).toBe('55 000,00 kr/month (100%, from 1 Jan 2026, code 1234)');
    expect(translateText('55 000,00 kr/mnd (100 %, kode 1234)', lonnMerged)).toBe(
      '55 000,00 kr/month (100%, code 1234)',
    );
  });

  it('prevents Wave 16 cross-bundle regex shadowing, fixes tilkoblet singular typos, and preserves promoted common keys', async () => {
    const [bankBundle, invBundle, bkBundle, orgBundle, prodBundle] = await Promise.all([
      loadRouteBundle('/bank/'),
      loadRouteBundle('/faktura/'),
      loadRouteBundle('/avstemming/'),
      loadRouteBundle('/organisasjon/'),
      loadRouteBundle('/planer/'),
    ]);

    // #143: page regexes must not shadow common.ts
    const bankMerged = mergeBundle(bankBundle);
    expect(translateText('Kurs utløper om 2 min 15 sek', bankMerged)).toBe(
      'Quote expires in 2 min 15 sec',
    );
    expect(translateText('Kurs 11,50', bankMerged)).toBe('Rate 11,50');

    const invMerged = mergeBundle(invBundle);
    expect(translateText('Fjern Faktura fra favoritter', invMerged)).toBe(
      'Remove Invoices from favorites',
    );
    expect(translateText('Fjern linje 1 fra utkastet', invMerged)).toBe(
      'Remove linje 1 from utkastet',
    );

    const bkMerged = mergeBundle(bkBundle);
    expect(
      translateText('Forfall 14. jan. 2026 · Ref E2E-7 · Melding: Test', bkMerged),
    ).toBe('Due 14 Jan 2026 · Ref E2E-7 · Message: Test');
    expect(translateText('Forfall 14. jan. 2026', bkMerged)).toBe('Due 14. jan. 2026');

    // #200: singular "tilkoblet" must match on /avstemming/ and /organisasjon/
    expect(
      translateText('Bankkobling (PSD2): 1 tilkoblet konto · Ikke synkronisert ennå', bkMerged),
    ).toBe('Bank connection (PSD2): 1 connected account · Not synced yet');
    expect(
      translateText('Bankkobling (PSD2): 2 tilkoblede kontoer · Sist synkronisert i dag', bkMerged),
    ).toBe('Bank connection (PSD2): 2 connected accounts · Last synced i dag');

    const orgMerged = mergeBundle(orgBundle);
    expect(translateText('1 tilkoblet bankkonto', orgMerged)).toBe('1 connected bank account');
    expect(translateText('2 tilkoblede bankkontoer', orgMerged)).toBe('2 connected bank accounts');

    // #197: updated owner-only #plan-no-books copy
    const prodMerged = mergeBundle(prodBundle);
    expect(translateText('KI-plan administreres av eier', prodMerged)).toBe(
      'AI plans are managed by an owner',
    );
    expect(
      translateText(
        'Kontoen din har ikke regnskapstilgang for dette selskapet (for eksempel som ansatt-, faktura- eller tilbudsbruker), og kan ikke endre KI-plan.',
        prodMerged,
      ),
    ).toBe(
      'Your account does not have accounting access for this company (for example with an employee, invoicing, or quotes role) and cannot change the AI plan.',
    );

    // #209: promoted multi-bundle keys stay available in EN_COMMON
    expect(translateText('Bokføringsdato', EN_COMMON)).toBe('Posting date');
    expect(translateText('MVA-kode', EN_COMMON)).toBe('VAT code');
    expect(translateText('Januar', EN_COMMON)).toBe('January');
  });

  it('translates and losslessly restores data-label attributes on responsive table cells', async () => {
    const [gratisBundle, compareBundle] = await Promise.all([
      loadRouteBundle('/gratis-regnskapsprogram/'),
      loadRouteBundle('/sammenlign/fiken/'),
    ]);
    expect(gratisBundle).not.toBeNull();
    expect(compareBundle).not.toBeNull();

    const merged: TranslationBundle = {
      exact: { ...EN_COMMON.exact, ...gratisBundle!.exact, ...compareBundle!.exact },
      patterns: [
        ...(compareBundle!.patterns ?? []),
        ...(gratisBundle!.patterns ?? []),
        ...(EN_COMMON.patterns ?? []),
      ],
    };

    const attrs1 = new Map<string, string>([['data-label', 'Prismodell']]);
    const attrs2 = new Map<string, string>([['data-label', 'Fiken, eks. mva']]);
    const td1 = makeMockEl('TD', attrs1);
    const td2 = makeMockEl('TD', attrs2);
    const body = makeMockEl('BODY');
    const nodes = [td1, td2];
    await withMockDom(
      {
        documentElement: { dataset: { lang: 'en' }, lang: 'en' },
        title: 'Myntos',
        body,
        querySelectorAll: () => [],
        createTreeWalker: () => {
          let idx = 0;
          return { nextNode: () => nodes[idx++] ?? null };
        },
      },
      async () => {
        translateSubtree(body as unknown as Node, merged);
        expect(attrs1.get('data-label')).toBe('Pricing model');
        expect(attrs2.get('data-label')).toBe('Fiken, excl. VAT');

        await applyDomLanguage('nb');
        expect(attrs1.get('data-label')).toBe('Prismodell');
        expect(attrs2.get('data-label')).toBe('Fiken, eks. mva');
      },
    );
  });

  it('translates every /ki/ starter suggestion chip to English without Norwegian leftovers', async () => {
    const { CHAT_SUGGESTIONS } = await import('./kichat');
    const kiBundle = await loadRouteBundle('/ki/');
    expect(kiBundle).not.toBeNull();
    const merged = mergeBundle(kiBundle);

    for (const suggestion of CHAT_SUGGESTIONS) {
      const translated = translateText(suggestion, merged);
      expect(translated).not.toBe(suggestion);
      expect(translated).not.toMatch(/[æøåÆØÅ]/);
      expect(translated.endsWith('?')).toBe(true);
    }
  });

  it('translates all special cash-flow voucher labels from backend helpers._label_for()', () => {
    const cases: ReadonlyArray<readonly [string, string]> = [
      ['Skatteoppgjør', 'Tax assessment'],
      ['Forskuddsbetaling til leverandør', 'Supplier prepayment'],
      ['Kontooverføring', 'Account transfer'],
      ['Firmakortkjøp', 'Corporate card purchase'],
      ['Firmakortoppgjør', 'Corporate card settlement'],
      ['Utbetaling av reiseregning og utlegg', 'Travel claim and expense payout'],
      ['Utbetaling av NAV-refusjon', 'NAV refund payout'],
      ['Låneutbetaling', 'Loan drawdown'],
      ['Låneutvidelse', 'Loan increase'],
      ['Terminbeløp på lån', 'Loan instalment'],
      ['Ekstraordinært avdrag på lån', 'Extra loan repayment'],
      ['Renter på lån', 'Loan interest'],
      ['Utbytteutbetaling', 'Dividend payout'],
      ['Kjøp av verdipapir', 'Purchase of security'],
      ['Salg av verdipapir', 'Sale of security'],
      ['Utbytte fra verdipapir', 'Dividend from security'],
      ['Fiskerioppgjør', 'Fisheries settlement'],
      ['Forholdsmessig mva-fradrag', 'Proportional VAT deduction'],
      ['Tolldeklarasjon', 'Customs declaration'],
      ['Lønnsutbetaling', 'Salary payout'],
    ];
    for (const [nb, en] of cases) {
      expect(translateText(nb, EN_COMMON)).toBe(en);
    }
  });

  it('formats yearless Norwegian dates cleanly, translates kimail/author strings, and guards prototype lookups', () => {
    // Yearless & dotless Norwegian dates never emit "undefined"
    expect(translateText('15. juni', EN_COMMON)).toBe('15 June');
    expect(translateText('14. jan.', EN_COMMON)).toBe('14 Jan');
    expect(translateText('14. jan 2026', EN_COMMON)).toBe('14 Jan 2026');

    // kimail.ts technical summaries and unattributed author
    expect(translateText('Microsoft Graph (kun lesetilgang · Mail.Read)', EN_COMMON)).toBe(
      'Microsoft Graph (read-only · Mail.Read)',
    );
    expect(
      translateText('imap.example.no:993 (SSL/TLS) · mappe INBOX · passord ••••', EN_COMMON),
    ).toBe('imap.example.no:993 (SSL/TLS) · folder INBOX · password ••••');
    expect(translateText('imap.example.no:993 (STARTTLS) · mappe Faktura', EN_COMMON)).toBe(
      'imap.example.no:993 (STARTTLS) · folder Faktura',
    );
    expect(translateText('Ført av ukjent', EN_COMMON)).toBe('Recorded by unknown');
    expect(translateText('Ført av Kari Nordmann', EN_COMMON)).toBe('Recorded by Kari Nordmann');

    // Promoted multi-bundle strings
    expect(translateText('Innstillinger for selskapet → Tilgang', EN_COMMON)).toBe(
      'Company settings → Access',
    );
    expect(translateText('Innstillinger for selskapet → Tilkoblinger', EN_COMMON)).toBe(
      'Company settings → Connections',
    );
    expect(translateText('Godkjenn først', EN_COMMON)).toBe('Approve first');
    expect(
      translateText(
        'Faktura til Bygg AS for 10 timer rådgivning levert 14. oktober, 1 500 kroner timen. Deres ref: Ola Nordmann',
        EN_COMMON,
      ),
    ).toBe(
      'Invoice Bygg AS for 10 hours of advisory delivered 14 October, NOK 1,500 per hour. Their ref: Ola Nordmann',
    );

    // Narrowed prefix patterns never half-translate Norwegian prose
    expect(translateText('Faktura med KID, purringer, tilbud og kunderegister', EN_COMMON)).toBe(
      'Faktura med KID, purringer, tilbud og kunderegister',
    );
    expect(translateText('Faktura 2026-0042, Kunde AS', EN_COMMON)).toBe(
      'Invoice 2026-0042, Kunde AS',
    );
    expect(translateText('Koble til tjeneste →', EN_COMMON)).toBe('Koble til tjeneste →');
    expect(
      translateText('Koble til direkte med ett klikk via OAuth 2.0 (eller bruk API-nøkkel under).', EN_COMMON),
    ).toBe('Koble til direkte med ett klikk via OAuth 2.0 (eller bruk API-nøkkel under).');
    expect(translateText('Koble til Google', EN_COMMON)).toBe('Connect Google');
    expect(translateText('Koble til ID-porten', EN_COMMON)).toBe('Connect ID-porten');
    expect(translateText('Koble fra Google', EN_COMMON)).toBe('Disconnect Google');
    expect(translateText('Innstillinger for selskapet → Ukjent', EN_COMMON)).toBe(
      'Innstillinger for selskapet → Ukjent',
    );
    expect(translateText('Innstillinger for Acme AS', EN_COMMON)).toBe('Settings for Acme AS');

    // Prototype keys in pattern lookups never interpolate native Object.prototype functions
    expect(translateText('Legg til constructor i favoritter', EN_COMMON)).toBe(
      'Pin constructor to favorites',
    );
    expect(translateText('constructor | Myntos', EN_COMMON)).toBe('constructor | Myntos');
    expect(translateText('Refusjon: constructor', EN_COMMON)).toBe('Refusjon: constructor');
    expect(translateText('3000 toString', EN_COMMON)).toBe('3000 toString');
    expect(translateText('1: 25 % – toString', EN_COMMON)).toBe('1: 25 % – toString');
    expect(translateText('Mva-melding for Hele 2026, constructor', EN_COMMON)).toBe(
      'VAT return for Full year 2026, constructor',
    );
  });

  it('keeps <template>.content pristine in Norwegian and preserves dynamic document.title on EN->NB switch', async () => {
    const tplText = { nodeType: 3, nodeValue: 'Lagre', parentElement: null };
    const templateEl = {
      ...makeMockEl('TEMPLATE'),
      content: { nodeType: 11, childNodes: [tplText] },
    };
    const bodyText = { nodeType: 3, nodeValue: 'Avbryt', parentElement: null };
    const body = makeMockEl('BODY');
    const favBar = { lang: 'nb' };

    mockStorage({ [LANG_STORAGE_KEY]: 'nb' });
    (globalThis as unknown as { window: { location?: { origin: string; pathname: string } } }).window.location = {
      origin: 'https://myntos.no',
      pathname: '/',
    };
    setActiveBundleForTest(EN_COMMON);
    const doc = {
      documentElement: { dataset: { lang: 'nb' }, lang: 'nb' },
      title: 'Oversikt | Myntos',
      body,
      querySelector: () => null,
      querySelectorAll: (sel: string) => (sel.includes('[data-favorites-bar][lang]') ? [favBar] : []),
      createTreeWalker: (root: unknown) => {
        const list = root === body ? [templateEl, bodyText] : [tplText];
        let idx = 0;
        return { nextNode: () => list[idx++] ?? null };
      },
    };

    await withMockDom(doc, async () => {
      await applyDomLanguage('en');
      expect(bodyText.nodeValue).toBe('Cancel');
      expect(tplText.nodeValue).toBe('Lagre');
      expect(doc.title).toBe('Overview | Myntos');
      expect(favBar.lang).toBe('en');

      // A page script (e.g. dashboard_page.ts) updates document.title dynamically.
      doc.title = 'Myntos';
      await applyDomLanguage('nb');
      expect(bodyText.nodeValue).toBe('Avbryt');
      expect(doc.title).toBe('Myntos');
      expect(favBar.lang).toBe('nb');
      // Further Norwegian updates and a repeated NB pass must not roll back to stale originals,
      // and toggling back to EN must use the fresh title rather than the stale pre-reset title.
      bodyText.nodeValue = 'Lagre';
      await applyDomLanguage('nb');
      expect(bodyText.nodeValue).toBe('Lagre');
      expect(doc.title).toBe('Myntos');
      await applyDomLanguage('en');
      expect(bodyText.nodeValue).toBe('Save');
      expect(doc.title).toBe('Myntos');
    });
  });

  it('loads the 404 bundle for unknown URLs carrying [data-not-found] and binds initI18n toggles idempotently', async () => {
    const h1Text = { nodeType: 3, nodeValue: 'Fant ikke siden', parentElement: null };
    const body = makeMockEl('BODY');
    const listeners: Array<() => void> = [];
    const toggleBtn = {
      dataset: {} as Record<string, string>,
      title: '',
      textContent: 'EN',
      querySelector: () => null,
      setAttribute: () => {},
      addEventListener: (_evt: string, fn: () => void) => {
        listeners.push(fn);
      },
    };

    mockStorage({ [LANG_STORAGE_KEY]: 'nb' });
    (
      globalThis as unknown as {
        window: { location?: { origin: string; pathname: string; search: string } };
      }
    ).window.location = { origin: 'https://myntos.no', pathname: '/finnes-ikke/', search: '' };
    setActiveBundleForTest(null);
    const doc = {
      documentElement: { dataset: { lang: 'nb' }, lang: 'nb' },
      title: 'Fant ikke siden | Myntos',
      body,
      querySelector: (sel: string) => (sel === '[data-not-found]' ? {} : null),
      querySelectorAll: (sel: string) => (sel === '[data-lang-toggle]' ? [toggleBtn] : []),
      createTreeWalker: () => {
        let idx = 0;
        const list = [h1Text];
        return { nextNode: () => list[idx++] ?? null };
      },
    };

    await withMockDom(doc, async () => {
      initI18n();
      initI18n();
      expect(listeners).toHaveLength(1);

      await applyDomLanguage('en');
      expect(h1Text.nodeValue).toBe('Page not found');
      expect(doc.title).toBe('Page not found | Myntos');
    });
  });

  it('guards check-i18n HTML extraction and entity decoding against script tags, attribute collisions, and bad entities', async () => {
    const htmlMod = (await import('../../scripts/check-i18n-html.mjs')) as {
      extractStringsFromHtml: (html: string) => Set<string>;
      findUntranslatedDataAttrPrompts: (html: string) => Array<{ attr: string; value: string }>;
    };
    const neutralMod = (await import('../../scripts/check-i18n-neutral.mjs')) as {
      decodeHtml: (raw: string) => string;
    };

    // Inline <script> with `<` / HTML literals must not desync skipStack for later body copy.
    const html = `
      <html><head><title>Testside</title></head><body>
        <script>if (a < b && c > d) { const x = '<div><span>'; }</script>
        <p data-title="Skal ikke matche title" title="Ekte tittel">Synlig etter skript</p>
        <a title="Innstillinger -> Tilkoblinger" href="/organisasjon/">Lenketekst</a>
        <input placeholder='Enkelt anførselstegn' />
        <optgroup data-custom-label="Ikke label" label="Valggruppe"></optgroup>
        <button data-prompt='Still et spørsmål nå'>Send</button>
      </body></html>
    `;
    const extracted = htmlMod.extractStringsFromHtml(html);
    expect(extracted.has('Synlig etter skript')).toBe(true);
    expect(extracted.has('Ekte tittel')).toBe(true);
    expect(extracted.has('Skal ikke matche title')).toBe(false);
    expect(extracted.has('Innstillinger -> Tilkoblinger')).toBe(true);
    expect(extracted.has('Lenketekst')).toBe(true);
    expect(extracted.has('Tilkoblinger" href="/organisasjon/">Lenketekst')).toBe(false);
    expect(extracted.has('Enkelt anførselstegn')).toBe(true);
    expect(extracted.has('Valggruppe')).toBe(true);
    expect(extracted.has('Ikke label')).toBe(false);

    const violations = htmlMod.findUntranslatedDataAttrPrompts(html);
    expect(violations).toEqual([{ attr: 'data-prompt', value: 'Still et spørsmål nå' }]);

    // Out-of-range numeric entities and Object.prototype names never throw or leak functions.
    expect(neutralMod.decodeHtml('&#99999999; &#x110000; &toString; &constructor; &amp;')).toBe(
      '&#99999999; &#x110000; &toString; &constructor; &',
    );
  });

  it('covers CALLBACK_ERRORS parity, promoted PSD2 return-dialog copy, and tightened common/audit guards', () => {
    for (const msg of Object.values(CALLBACK_ERRORS)) {
      expect(translateText(msg, EN_COMMON)).not.toBe(msg);
    }
    expect(
      translateText(
        'Det finnes allerede en Myntos-konto med denne e-postadressen. Prøv å logge inn på nytt.',
        EN_COMMON,
      ),
    ).toBe('A Myntos account already exists with this email address. Please try signing in again.');

    const psd2Cases: ReadonlyArray<readonly [string, string]> = [
      ['Klar for godkjenning', 'Ready for approval'],
      ['Venter på 2. godkjenner', 'Awaiting 2nd approver'],
      ['Godkjent (BankID)', 'Approved (BankID)'],
      ['Planlagt i bank', 'Scheduled in bank'],
      ['Under behandling i bank', 'Processing in bank'],
      ['Avvist', 'Rejected'],
      ['Feilet ved opprettelse', 'Failed on creation'],
      [
        'Delvis signert: venter på BankID-signering fra en 2. godkjenner (to-personers kontroll).',
        'Partially signed: awaiting BankID signing from a 2nd approver (dual control).',
      ],
      [
        'Banken krever bekreftelse på SMS før betalingen fullføres.',
        'The bank requires SMS confirmation before the payment is completed.',
      ],
      [
        'Ikke tilstrekkelig dekning på konto. Banken prøver igjen før eventuell avvisning.',
        'Insufficient funds in account. The bank will retry before declining.',
      ],
      ['Kansellert av bruker eller i nettbank.', 'Cancelled by user or in online banking.'],
      ['Valutakurs utløpt før godkjenning.', 'Exchange rate expired before approval.'],
    ];
    for (const [nb, en] of psd2Cases) {
      expect(translateText(nb, EN_COMMON)).toBe(en);
    }

    // Proper-noun provider guards, filename-only Leser, and ledger_catalog tightening.
    const commonCases: ReadonlyArray<readonly [string, string]> = [
      ['Logg inn med ID-porten', 'Sign in with ID-porten'],
      ['Opprett konto med BankID', 'Create account with BankID'],
      ['Fortsett med Google', 'Continue with Google'],
      ['Logg inn med det nye.', 'Logg inn med det nye.'],
      ['Fortsett med bare denne siden', 'Fortsett med bare denne siden'],
      ['Leser kvittering.pdf …', 'Reading kvittering.pdf …'],
      ['Leser vedlegget med KI (Medium) …', 'Reading attachment with AI (Medium) …'],
      ['Leser norsk lovverk …', 'Reading Norwegian laws …'],
      ['Leser ukjent norsk setning …', 'Leser ukjent norsk setning …'],
      ['Leverandørfaktura LF-1, Leverandør AS', 'Supplier invoice LF-1, Leverandør AS'],
      ['Leverandørfaktura betalt, ført på 2400', 'Leverandørfaktura betalt, ført på 2400'],
      [
        'Mva-melding for 5. termin 2026 (september–oktober)',
        'VAT return for Term 5 2026 (September–October)',
      ],
    ];
    for (const [nb, en] of commonCases) expect(translateText(nb, EN_COMMON)).toBe(en);
    expect(nbDateToEn('14. jan. 2026–20. feb. 2026 kl. 12:00')).toBe('14 Jan 2026–20 Feb 2026, 12:00');

    // Audit guards: in-word apostrophes must not mask NB leaks, and .ki-msg ancestors suppress alerts.
    expect(
      looksLikeUntranslatedNorwegian("Employer's kontoplanen bilaget balansen selskapet for it's broken."),
    ).toBe(true);
    const kiMsg = {
      id: '', parentElement: null,
      classList: { contains: (c: string) => c === 'ki-msg' },
      hasAttribute: () => false, getAttribute: () => null,
    };
    const statusInsideKi = {
      id: 'chat-status', parentElement: kiMsg,
      classList: { contains: (c: string) => c === 'status' },
      hasAttribute: () => false, getAttribute: (a: string) => (a === 'role' ? 'status' : null),
    };
    expect(detectSystemAlertSlot(statusInsideKi as unknown as Element)).toBeNull();
  });

  it('covers yearly/EN-unit /planer/, public_ordbok prototype guard, and tightened tax_yearend rules', async () => {
    const [prod, ordbok, tax] = await Promise.all([
      loadRouteBundle('/planer/'),
      loadRouteBundle('/ordbok/'),
      loadRouteBundle('/aksjonaer/'),
    ]);
    const [prodMerged, ordbokMerged, taxMerged] = [prod, ordbok, tax].map(mergeBundle);

    const planerCases: ReadonlyArray<readonly [string, string]> = [
      ['Bekreft bestilling (490 kr/år inkl. mva)', 'Confirm order (NOK 490/yr incl. VAT)'],
      ['Bekreft bestilling (490 kr/yr inkl. mva)', 'Confirm order (NOK 490/yr incl. VAT)'],
      ['Fortsett abonnement (490 kr/år fra 1. januar 2027)', 'Resume subscription (NOK 490/yr from 1 January 2027)'],
      ['+490 kr / år', '+NOK 490 / yr'],
      ['0 kr / år (ingen faktura)', 'NOK 0 / yr (no invoice)'],
      ['KI Pro: 15× ukekvote (årsplan, inkluderer Ultra)', 'AI Pro: 15× weekly quota (yearly plan, includes Ultra)'],
      ['KI Pro: 15× ukekvote (yearly plan, includes Ultra)', 'AI Pro: 15× weekly quota (yearly plan, includes Ultra)'],
      ['490 kr / år eks. mva (612,50 kr inkl. mva)', 'NOK 490 / yr excl. VAT (NOK 612.50 incl. VAT)'],
      ['490 kr / yr eks. mva (612,50 kr inkl. mva) fra 1. januar 2027', 'NOK 490 / yr excl. VAT (NOK 612.50 incl. VAT) from 1 January 2027'],
      ['0 kr (ingen faktura, prisforskjell −100 kr/år)', 'NOK 0 (no invoice, price difference −NOK 100/yr)'],
      [
        'KI Start (årsplan): 80 % igjen denne uken (nullstilles mandag 4. januar). Årsperioden løper til 1. januar 2027, deretter månedlig fakturering.',
        'AI Start (yearly plan): 80% remaining this week (resets Monday 4 January). Yearly period runs until 1 January 2027, then monthly billing.',
      ],
      [
        'KI Start (yearly plan): ukekvoten er brukt opp (0 % igjen). «Lite» svarer til mandag 4. januar. Yearly period runs until 1. januar 2027, then monthly billing.',
        'AI Start (yearly plan): weekly quota used up (0% remaining). "Lite" answers until Monday 4 January. Yearly period runs until 1 January 2027, then monthly billing.',
      ],
    ];
    for (const [nb, en] of planerCases) expect(translateText(nb, prodMerged!)).toBe(en);

    // Object.prototype lookup guard in public_ordbok.ts
    const ordbokCases: ReadonlyArray<readonly [string, string]> = [
      ['constructor: enkelt forklart med eksempel | Myntos', 'constructor: explained with example | Myntos'],
      ['toString – regnskapsordbok | Myntos', 'toString – glossary | Myntos'],
      ['valueOf | Myntos', 'valueOf | Myntos'],
    ];
    for (const [nb, en] of ordbokCases) expect(translateText(nb, ordbokMerged!)).toBe(en);

    // Tightened aksjer / RF-1086 / Aktivert-sist-rotert / exact keys in tax_yearend.ts
    const taxCases: ReadonlyArray<readonly [string, string]> = [
      ['1 000 aksjer', '1 000 shares'],
      ['Nye utstedte aksjer', 'Nye utstedte aksjer'],
      ['Antall vederlags-/innløste aksjer', 'Number of consideration / redeemed shares'],
      ['Skattefri fisjon med sletting av aksjer', 'Tax-free demerger with cancellation of shares'],
      ['RF-1086 for 2026 · Aksjeklasse 01 Ordinære aksjer (1 underskjema)', 'RF-1086 for 2026 · Share class 01 Ordinary shares (1 sub-form)'],
      ['RF-1086 for 2026 · Aksjeklasse 01 Ordinære aksjer (3 underskjemaer)', 'RF-1086 for 2026 · Share class 01 Ordinary shares (3 sub-forms)'],
      ['Inngående aksjer i 01 Ordinære aksjer', 'Opening shares in 01 Ordinary shares'],
      ['Aktivert 2026-01-15 · sist rotert 2026-06-01', 'Enabled 2026-01-15 · last rotated 2026-06-01'],
      ['Aktivert 2026-01-15', 'Enabled 2026-01-15'],
    ];
    for (const [nb, en] of taxCases) expect(translateText(nb, taxMerged!)).toBe(en);
  });
});

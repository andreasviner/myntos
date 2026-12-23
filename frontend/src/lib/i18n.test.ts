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
import { loadRouteBundle } from './i18n/en/routes';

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
    const merged = {
      exact: { ...EN_COMMON.exact, ...routeBundle!.exact },
      patterns: [...(routeBundle!.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    };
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
    const merged: TranslationBundle = {
      exact: { ...EN_COMMON.exact, ...bookkeeping!.exact },
      patterns: [...(EN_COMMON.patterns ?? []), ...(bookkeeping!.patterns ?? [])],
    };

    const attrs = new Map<string, string>([['placeholder', 'Hva gjaldt betalingen?']]);
    const textarea = {
      nodeType: 1,
      tagName: 'TEXTAREA',
      parentElement: null,
      hasAttribute: (k: string) => attrs.has(k),
      getAttribute: (k: string) => attrs.get(k) ?? null,
      setAttribute: (k: string, v: string) => {
        attrs.set(k, v);
      },
    };
    const innerText = {
      nodeType: 3,
      nodeValue: 'Hva gjaldt betalingen?',
      parentElement: textarea,
    };

    const g = globalThis as unknown as {
      Node?: { ELEMENT_NODE: number; TEXT_NODE: number };
      HTMLInputElement?: unknown;
      document?: { createTreeWalker: () => { nextNode: () => unknown } };
    };
    g.Node = { ELEMENT_NODE: 1, TEXT_NODE: 3 };
    g.HTMLInputElement = class {};
    g.document = { createTreeWalker: () => ({ nextNode: () => null }) };
    try {
      translateSubtree(textarea as unknown as Node, merged);
      translateSubtree(innerText as unknown as Node, merged);
    } finally {
      delete g.Node;
      delete g.HTMLInputElement;
      delete g.document;
    }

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
    const merged: TranslationBundle = {
      exact: { ...EN_COMMON.exact, ...routeBundle!.exact },
      patterns: [...(routeBundle!.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    };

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
    const merged: TranslationBundle = {
      exact: { ...EN_COMMON.exact, ...publicBundle!.exact },
      patterns: [...(publicBundle!.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    };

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

  it('translates optgroup label attributes', () => {
    const attrs = new Map<string, string>([['label', 'Import og omvendt avgiftsplikt']]);
    const optgroup = {
      nodeType: 1,
      tagName: 'OPTGROUP',
      parentElement: null,
      hasAttribute: (k: string) => attrs.has(k),
      getAttribute: (k: string) => attrs.get(k) ?? null,
      setAttribute: (k: string, v: string) => {
        attrs.set(k, v);
      },
    };
    const g = globalThis as unknown as {
      Node?: { ELEMENT_NODE: number; TEXT_NODE: number };
      NodeFilter?: { SHOW_ELEMENT: number; SHOW_TEXT: number };
      HTMLInputElement?: unknown;
      document?: { createTreeWalker: () => { nextNode: () => unknown } };
    };
    g.Node = { ELEMENT_NODE: 1, TEXT_NODE: 3 };
    g.NodeFilter = { SHOW_ELEMENT: 1, SHOW_TEXT: 4 };
    g.HTMLInputElement = class {};
    g.document = { createTreeWalker: () => ({ nextNode: () => null }) };
    try {
      translateSubtree(optgroup as unknown as Node, EN_COMMON);
    } finally {
      delete g.Node;
      delete g.NodeFilter;
      delete g.HTMLInputElement;
      delete g.document;
    }
    expect(attrs.get('label')).toBe('Import and reverse charge');
  });

  it('translates Altinn systembruker advanced picker and unverified copy on /organisasjon/', async () => {
    const adminBundle = await loadRouteBundle('/organisasjon/');
    expect(adminBundle).not.toBeNull();
    const merged: TranslationBundle = {
      exact: { ...EN_COMMON.exact, ...adminBundle!.exact },
      patterns: [...(adminBundle!.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    };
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
    const merged: TranslationBundle = {
      exact: { ...EN_COMMON.exact, ...invBundle!.exact },
      patterns: [...(invBundle!.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    };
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
    const orgMerged: TranslationBundle = {
      exact: { ...EN_COMMON.exact, ...orgBundle!.exact },
      patterns: [...(orgBundle!.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    };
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
    const merge = (b: TranslationBundle | null): TranslationBundle => ({
      exact: { ...EN_COMMON.exact, ...(b?.exact ?? {}) },
      patterns: [...(b?.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    });

    const mvaMerged = merge(mvaBundle);
    expect(translateText('Bokfør også mva-oppgjøret i regnskapet', mvaMerged)).toBe(
      'Also post the VAT settlement to the ledger',
    );
    expect(translateText('Sjekk betalinger hos Skatteetaten', mvaMerged)).toBe(
      'Check payments with Skatteetaten',
    );

    const amMerged = merge(ameldingBundle);
    expect(
      translateText(
        'Forhåndsvisning klar fra PDF (Januar 2026). Kontroller tallene før du importerer.',
        amMerged,
      ),
    ).toBe('Preview ready from PDF (January 2026). Review the figures before importing.');
    expect(translateText('Før lønnsutbetaling', amMerged)).toBe('Record salary payout');

    const bkMerged = merge(bookkeepingBundle);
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

    const ovMerged = merge(overviewBundle);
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
    const authMerged = merge(releaseBundle);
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

    const merge = (b: TranslationBundle | null): TranslationBundle => ({
      exact: { ...EN_COMMON.exact, ...(b?.exact ?? {}) },
      patterns: [...(b?.patterns ?? []), ...(EN_COMMON.patterns ?? [])],
    });

    const [pub, auth, admin, books, inv, bank, tax, ai] = await Promise.all([
      loadRouteBundle('/planer/'),
      loadRouteBundle('/konto/'),
      loadRouteBundle('/organisasjon/'),
      loadRouteBundle('/regnskap/'),
      loadRouteBundle('/tilbud/'),
      loadRouteBundle('/oppgjor/'),
      loadRouteBundle('/aksjonaer/'),
      loadRouteBundle('/lager/'),
    ]);

    expect(translateText('Kjøp AI Start', merge(pub))).toBe('Buy AI Start');
    expect(
      translateText('Bekreft identiteten din for å koble Google til Myntos-kontoen.', merge(auth)),
    ).toBe('Verify your identity to link Google to your Myntos account.');
    expect(
      translateText('Tidligere meldinger i samtalen (4)', merge(admin)),
    ).toBe('Previous messages in the conversation (4)');
    expect(
      translateText('1 betaling(er) fra bunten sendt til banken og klare for BankID-godkjenning.', merge(admin)),
    ).toBe('1 payment from the batch sent to the bank and ready for BankID approval.');
    expect(
      translateText('Bankkobling (PSD2): 1 tilkoblet konto · Ikke synkronisert ennå', merge(books)),
    ).toBe('Bank connection (PSD2): 1 connected account · Not synced yet');
    expect(translateText('IB: 12 500,00 kr', merge(books))).toBe('OB: 12 500,00 kr');
    expect(translateText('UB: 18 000,00 kr', merge(books))).toBe('CB: 18 000,00 kr');
    expect(translateText('Lag ordrebekreftelse', merge(inv))).toBe('Create order confirmation');
    expect(translateText('1 tilkoblet bankkonto · Oppdatert 2026-04-10', merge(bank))).toBe(
      '1 connected bank account · Updated 2026-04-10',
    );
    expect(
      translateText('Dagsoppgjøret er bokført som bilag 2026-0099', merge(bank)),
    ).toBe('The daily settlement has been posted as voucher 2026-0099');
    expect(
      translateText('2026-01-15 · Stiftelse (klasse 01)', merge(tax)),
    ).toBe('2026-01-15 · Incorporation (class 01)');
    expect(translateText('Aksjeklasse 01', merge(tax))).toBe('Share class 01');
    expect(translateText('Rediger aksjeklasse 01 Ordinære aksjer', merge(tax))).toBe(
      'Edit share class 01 Ordinary shares',
    );
    expect(translateText('Må rettes før innsending av RF-1086', merge(tax))).toBe(
      'Must be fixed before submitting RF-1086',
    );
    expect(translateText('Må rettes før innsending av årsregnskapet', merge(tax))).toBe(
      'Must be fixed before submitting the annual accounts',
    );
    expect(translateText('Må rettes før innsending av skattemeldingen', merge(tax))).toBe(
      'Must be fixed before submitting the tax return',
    );
    expect(translateText('Merknader til kontroll', merge(tax))).toBe('Notes to review');
    // Multi-word Norwegian sentences starting with "Aksjeklasse " must never be half-translated.
    const rawFinding =
      'Aksjeklasse 01 (Ordinære aksjer) har ingen aksjonærer i 2026. Skatteetaten krever minst ett underskjema ved innsending.';
    expect(translateText(rawFinding, merge(tax))).toBe(rawFinding);
    expect(
      translateText('Periode 2026-T1 · Renter 120,00 kr · Gebyr 50,00 kr', merge(tax)),
    ).toBe('Period 2026-T1 · Interest 120,00 kr · Fee 50,00 kr');
    expect(
      translateText(
        'Bokført verdi: 10 000,00 kr | Talt verdi: 9 500,00 kr | Avvik: -500,00 kr. Ingen regnskapsføring opprettet.',
        merge(ai),
      ),
    ).toBe(
      'Book value: 10 000,00 kr | Counted value: 9 500,00 kr | Variance: -500,00 kr. No accounting entry created.',
    );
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
      const merged: TranslationBundle = {
        exact: pageBundle ? { ...EN_COMMON.exact, ...pageBundle.exact } : EN_COMMON.exact,
        patterns: pageBundle?.patterns
          ? [...pageBundle.patterns, ...(EN_COMMON.patterns ?? [])]
          : EN_COMMON.patterns,
      };
      for (const probe of probes) {
        const out = translateText(probe, merged);
        // Either untouched (so no Frankenstein half-translation) or fully translated into clean English.
        if (out !== probe) {
          expect(looksLikeUntranslatedNorwegian(out)).toBe(false);
        }
      }
    }
  });

  it('detects untranslated Norwegian in findings containers and reports zero-PII client leak', () => {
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
      Node?: { ELEMENT_NODE: number; TEXT_NODE: number };
      NodeFilter?: { SHOW_ELEMENT: number; SHOW_TEXT: number };
      HTMLInputElement?: unknown;
      document?: {
        createTreeWalker: () => { nextNode: () => unknown };
      };
    };
    const prevWindow = g.window;
    const prevFetch = g.fetch;
    resetClientErrorReporting();
    setClientErrorReportingEnabled(true);
    g.window = { location: { origin: 'https://myntos.no', pathname: '/aksjonaer/' } };
    g.fetch = fetchMock as unknown as typeof fetch;
    g.Node = { ELEMENT_NODE: 1, TEXT_NODE: 3 };
    g.HTMLInputElement = class {};
    const leakedText = {
      nodeType: 3,
      parentElement: li,
      nodeValue: 'Konto 9876 for Hemmelig AS finnes ikke i kontoplanen.',
    };
    let yielded = false;
    g.document = {
      createTreeWalker: () => ({
        nextNode: () => {
          if (yielded) return null;
          yielded = true;
          return leakedText;
        },
      }),
    };

    try {
      translateSubtree(leakedText as unknown as Node, { exact: {} });
    } finally {
      resetClientErrorReporting();
      g.window = prevWindow;
      g.fetch = prevFetch;
      delete g.Node;
      delete g.HTMLInputElement;
      delete g.document;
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
});

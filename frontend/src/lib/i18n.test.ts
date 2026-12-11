import { afterEach, describe, expect, it } from 'vitest';

import {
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

  it('leaves headers completely untouched in default Norwegian mode', () => {
    mockStorage({ [LANG_STORAGE_KEY]: 'nb' });
    const orig = { 'Content-Type': 'application/json' };
    expect(applyLanguageHeader(undefined)).toBeUndefined();
    expect(applyLanguageHeader(orig)).toBe(orig);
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
});

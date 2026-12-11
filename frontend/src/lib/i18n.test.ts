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
  translateText,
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
});

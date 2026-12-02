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
  });

  it('never resolves Object.prototype keys in translateText', () => {
    for (const protoKey of ['constructor', 'toString', '__proto__', 'valueOf', 'toString:']) {
      expect(translateText(protoKey, EN_COMMON)).toBe(protoKey);
    }
  });
});

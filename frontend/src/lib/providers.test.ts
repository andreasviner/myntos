import { afterEach, describe, expect, it, vi } from 'vitest';

import { LANG_STORAGE_KEY } from './i18n';
import { CALLBACK_ERRORS, CALLBACK_ERRORS_EN, callbackErrorMessage } from './providers';

function stubLang(lang: 'nb' | 'en'): void {
  const store = new Map<string, string>([[LANG_STORAGE_KEY, lang]]);
  vi.stubGlobal('window', {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k),
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('callbackErrorMessage', () => {
  it('returns Norwegian messages by default and English when language is en', () => {
    stubLang('nb');
    expect(callbackErrorMessage('innlogging_avbrutt')).toBe('Innloggingen ble avbrutt.');
    expect(callbackErrorMessage('bankid_account')).toContain('BankID');
    expect(callbackErrorMessage('email_already_registered')).toContain('e-postadressen');

    stubLang('en');
    expect(callbackErrorMessage('innlogging_avbrutt')).toBe('Sign-in was cancelled.');
    expect(callbackErrorMessage('account_disabled')).toBe('This account is disabled.');
    expect(callbackErrorMessage('email_already_registered')).toContain('email address');
  });

  it('keeps 100% key parity between Norwegian and English callback error dictionaries', () => {
    expect(Object.keys(CALLBACK_ERRORS_EN).sort()).toEqual(Object.keys(CALLBACK_ERRORS).sort());
  });

  it('returns undefined for unknown and Object.prototype keys', () => {
    for (const key of ['unknown_marker', 'constructor', 'toString', '__proto__', 'valueOf']) {
      stubLang('nb');
      expect(callbackErrorMessage(key)).toBeUndefined();
      stubLang('en');
      expect(callbackErrorMessage(key)).toBeUndefined();
    }
  });
});

import { describe, expect, it } from 'vitest';

import { documentLanguage } from './spellcheck';

describe('documentLanguage', () => {
  it('follows the invoice language select, defaulting to bokmål', () => {
    expect(documentLanguage('en')).toBe('en');
    expect(documentLanguage('nb')).toBe('nb');
    // Anything the select could not have meant is the invoice default, never
    // the interface language: an English UI writing a Norwegian invoice still
    // wants the Norwegian dictionary.
    expect(documentLanguage('')).toBe('nb');
    expect(documentLanguage(null)).toBe('nb');
    expect(documentLanguage(undefined)).toBe('nb');
    expect(documentLanguage('de')).toBe('nb');
  });
});

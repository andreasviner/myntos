import { afterEach, describe, expect, it } from 'vitest';

import { LANG_STORAGE_KEY } from './i18n';
import {
  EMAIL_LOGO_LAYOUT_VALUES,
  emailLogoLayoutLabel,
  normalizeEmailLogoLayout,
  normalizeLogoLayout,
} from './logolayout';

function setEnglish(enabled: boolean): void {
  if (!enabled) {
    delete (globalThis as unknown as { window?: unknown }).window;
    return;
  }
  const store = new Map([[LANG_STORAGE_KEY, 'en']]);
  (globalThis as unknown as { window?: unknown }).window = {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k),
    },
  };
}

afterEach(() => {
  setEnglish(false);
});

describe('email logo layout helpers', () => {
  it('exposes all five outbound email logo placements including top_right', () => {
    expect(EMAIL_LOGO_LAYOUT_VALUES).toEqual([
      'side_by_side',
      'stacked',
      'compact_name',
      'top_right',
      'none',
    ]);
  });

  it('accepts top_right for emails while keeping PDF layout normalization strict', () => {
    expect(normalizeEmailLogoLayout('top_right')).toBe('top_right');
    expect(normalizeEmailLogoLayout('side_by_side')).toBe('side_by_side');
    expect(normalizeEmailLogoLayout('stacked')).toBe('stacked');
    expect(normalizeEmailLogoLayout('compact_name')).toBe('compact_name');
    expect(normalizeEmailLogoLayout('none')).toBe('none');
    expect(normalizeEmailLogoLayout('switcher_only')).toBe('none');
    expect(normalizeEmailLogoLayout('unknown')).toBe('side_by_side');
    expect(normalizeLogoLayout('top_right')).toBe('side_by_side');
  });

  it('returns bilingual labels for top_right and shared placements', () => {
    expect(emailLogoLayoutLabel('top_right')).toBe('Logo øverst til høyre');
    expect(emailLogoLayoutLabel('none')).toBe('Ingen logo');

    setEnglish(true);
    expect(emailLogoLayoutLabel('top_right')).toBe('Logo top right');
    expect(emailLogoLayoutLabel('none')).toBe('No logo');
  });
});

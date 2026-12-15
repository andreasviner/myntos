import { afterEach, describe, expect, it } from 'vitest';

import { LANG_STORAGE_KEY } from './i18n';
import {
  DEFAULT_LOGO_LAYOUT,
  LOGO_LAYOUT_VALUES,
  logoLayoutLabel,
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

describe('logolayout helpers', () => {
  it('exposes all four supported PDF logo layouts', () => {
    expect(LOGO_LAYOUT_VALUES).toEqual([
      'side_by_side',
      'stacked',
      'compact_name',
      'none',
    ]);
    expect(DEFAULT_LOGO_LAYOUT).toBe('side_by_side');
  });

  it('normalises valid and legacy values and falls back safely to side_by_side', () => {
    expect(normalizeLogoLayout('side_by_side')).toBe('side_by_side');
    expect(normalizeLogoLayout('stacked')).toBe('stacked');
    expect(normalizeLogoLayout('compact_name')).toBe('compact_name');
    expect(normalizeLogoLayout('none')).toBe('none');
    expect(normalizeLogoLayout('switcher_only')).toBe('none');
    expect(normalizeLogoLayout(null)).toBe('side_by_side');
    expect(normalizeLogoLayout(undefined)).toBe('side_by_side');
    expect(normalizeLogoLayout('unknown')).toBe('side_by_side');
    expect(normalizeLogoLayout('')).toBe('side_by_side');
  });

  it('returns concise Norwegian and English labels for the collapsed summary', () => {
    expect(logoLayoutLabel('side_by_side')).toBe('Ved siden av navn');
    expect(logoLayoutLabel('stacked')).toBe('Over navn');
    expect(logoLayoutLabel('compact_name')).toBe('Kun logo øverst');
    expect(logoLayoutLabel('none')).toBe('Ingen logo');

    setEnglish(true);
    expect(logoLayoutLabel('side_by_side')).toBe('Beside name');
    expect(logoLayoutLabel('stacked')).toBe('Above name');
    expect(logoLayoutLabel('compact_name')).toBe('Logo only at top');
    expect(logoLayoutLabel('none')).toBe('No logo');
  });
});

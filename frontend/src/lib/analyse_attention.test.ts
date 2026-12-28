import { afterEach, describe, expect, it, vi } from 'vitest';

import { alikeText, shortList } from './analyse_attention';
import type { AnalysisAttention } from './api';

afterEach(() => vi.unstubAllGlobals());

const item = (type: 'kontroll' | 'dokument', kode: string, emne: string): AnalysisAttention =>
  ({ type, kode, emne }) as AnalysisAttention;

describe('shortList', () => {
  it('lets one kind take one place, and says how many are like it', () => {
    const items = [
      item('kontroll', 'bilag_uten_dokument', 'a'),
      item('kontroll', 'bilag_uten_dokument', 'b'),
      item('kontroll', 'mulig_dobbeltforing', 'c'),
      item('kontroll', 'bilag_uten_dokument', 'd'),
    ];
    expect(shortList(items, 5).map((shown) => [shown.item.emne, shown.alike])).toEqual([
      ['a', 2],
      ['c', 0],
    ]);
  });

  it('gives each document its own place, up to the limit', () => {
    const items = ['1', '2', '3'].map((id) => item('dokument', 'usikker', `dokument:${id}`));
    expect(shortList(items, 2).map((shown) => shown.item.emne)).toEqual(['dokument:1', 'dokument:2']);
  });
});

describe('alikeText', () => {
  it('counts in both languages', () => {
    expect(alikeText(16)).toBe('Det er 16 til av samme slag.');
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(alikeText(1)).toBe('There is 1 more of the same kind.');
    expect(alikeText(2)).toBe('There are 2 more of the same kind.');
  });
});

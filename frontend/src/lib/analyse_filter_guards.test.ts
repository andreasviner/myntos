/**
 * A filter has to be known everywhere on the page: the address, the chips, the
 * «+ Filter» menu and the sentence. Forgetting one of them breaks nothing: the
 * filter is just not seen, or is lost on the next press. So these tests go
 * through every filter in `NO_FILTERS` that takes a list.
 */

import { describe, expect, it } from 'vitest';

import {
  addressOf,
  chipsOf,
  filtersFrom,
  filtersUsed,
  isNarrowed,
  knownOnly,
  NO_FILTERS,
  withValue,
  without,
  type ListFilter,
} from './analyse_filters';
import { filterOptions } from './analyse_options';
import { answerSentence } from './analyse_sentences';
import type { AnalysisAnswer, AnalysisChoices, AnalysisUnderstood } from './api';

const TODAY = '2026-11-27';
const LISTS = Object.entries(NO_FILTERS)
  .filter(([, value]) => Array.isArray(value))
  .map(([name]) => name as ListFilter);

const item = { key: '7', label: 'papir', active: true };
const topic = { id: 7, navn: 'papir', ord: ['a4'], uten_ord: [] };

/** What the answer says it understood, for each filter by itself. */
const SAID: Record<ListFilter, Partial<AnalysisUnderstood>> = {
  ord: { ord: ['papir'] },
  uten_ord: { uten_ord: ['papir'] },
  motpart: { motparter: [item] },
  prosjekt: { prosjekter: [item] },
  dimensjon: { dimensjoner: [item] },
  konto: { kontoer: [item] },
  kategori: { kategorier: [item] },
  tema: { temaer: [topic] },
};
const CHOICES: AnalysisChoices = {
  motparter: [item],
  prosjekter: [item],
  dimensjoner: [item],
  kontoer: [item],
  kategorier: [item],
  temaer: [topic],
};
/** Left out on purpose, and why. */
const NOT_IN_THE_MENU: Partial<Record<ListFilter, string>> = {
  uten_ord: 'comes with a topic or a link, and is taken away with its chip',
};
const NOT_IN_THE_SENTENCE: Partial<Record<ListFilter, string>> = {
  uten_ord: 'the chip says what was left out',
};

const NONE = { bilag: 0, belop: '0.00' };
const understood = (name: ListFilter): AnalysisUnderstood => ({
  side: null,
  ord: [],
  uten_ord: [],
  motparter: [],
  motpart_navn: null,
  prosjekter: [],
  dimensjoner: [],
  kontoer: [],
  kategorier: [],
  temaer: [],
  til_ki: false,
  ...SAID[name],
});
/** An answer that found nothing: the one that has to name all it looked for. */
const nothingFound = (name: ListFilter): AnalysisAnswer => ({
  periode: { fra: '2025-01-01', til: '2025-12-31' },
  forstatt: understood(name),
  nokkeltall: { inntekter: '0.00', kostnader: '0.00', resultat: '0.00', forrige: null },
  antall_bilag: 0,
  maneder: [],
  fordeling: { side: 'kostnader', grupper: 'motpart', deler: [] },
  treff: [],
  antall_treff: 0,
  dekning: null,
  usikkert: NONE,
  nevner_motpart: NONE,
  ki: null,
});

describe.each(LISTS)('the filter %s', (name) => {
  const chosen = { ...NO_FILTERS, [name]: ['7'] };

  it('has a place in the address, and is read back from it', () => {
    expect(addressOf(chosen)).toBe(`/analyse/?${name}=7`);
    expect(filtersFrom(`?${name}=7`, TODAY)).toEqual(chosen);
    expect(isNarrowed(chosen)).toBe(true);
  });

  it('has a chip that takes it away again', () => {
    const used = filtersUsed(nothingFound(name), TODAY);
    expect(used[name]).toHaveLength(1);
    const chips = chipsOf(understood(name));
    expect(chips.map((chip) => [chip.filter, chip.value])).toEqual([[name, used[name][0]]]);
    expect(chips.reduce(without, used)[name]).toEqual([]);
  });

  it.skipIf(name in NOT_IN_THE_MENU)('is offered under «+ Filter»', () => {
    const options = filterOptions(CHOICES, NO_FILTERS, 'papir').flatMap((group) => group.options);
    expect(options.filter((option) => option.next[name].length > 0)).toHaveLength(1);
  });

  it.skipIf(name in NOT_IN_THE_SENTENCE)('is named when nothing was found', () => {
    expect(answerSentence(nothingFound(name), TODAY)).toContain('papir');
  });

  it('is dropped from a link when these books do not have it', () => {
    const words = name === 'ord' || name === 'uten_ord';
    const elsewhere = withValue(NO_FILTERS, name, '99');
    expect(knownOnly(elsewhere, CHOICES)[name]).toEqual(words ? ['99'] : []);
    expect(knownOnly(chosen, CHOICES)[name]).toEqual(['7']);
  });
});

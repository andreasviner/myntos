import { describe, expect, it } from 'vitest';

import { NO_FILTERS } from './analyse_filters';
import { filterOptions, wordsFrom } from './analyse_options';
import type { AnalysisChoices } from './api';

const item = (key: string, label: string, active = true) => ({ key, label, active });

const CHOICES: AnalysisChoices = {
  motparter: [item('1', 'Østfold Papir AS'), item('2', 'Staples'), item('3', 'Café Papir')],
  prosjekter: [item('7', 'Hytta gammel', false), item('8', 'Ny hytta')],
  dimensjoner: [],
  kontoer: [item('6800', '6800 Kontorrekvisita')],
  kategorier: [],
  temaer: [{ id: 4, navn: 'Papir', ord: ['papir'], uten_ord: [] }],
};

const labels = (typed: string, filters = NO_FILTERS): string[] =>
  filterOptions(CHOICES, filters, typed).flatMap((group) => group.options.map((option) => option.label));

describe('filterOptions', () => {
  it('starts with a taste of everything there is', () => {
    expect(filterOptions(CHOICES, NO_FILTERS, '').map((group) => group.title)).toEqual([
      'Inntekter eller kostnader',
      'Prosjekter',
      'Kunder og leverandører',
      'Temaer',
      'Kontoer',
    ]);
  });

  it('finds a name by a part of it, whatever the letters', () => {
    expect(labels('ostfold')).toEqual(['ostfold', 'Østfold Papir AS']);
    expect(labels('CAFE')).toEqual(['CAFE', 'Café Papir']);
  });

  it('puts a project that is over last', () => {
    expect(labels('hytta')).toEqual(['hytta', 'Ny hytta', 'Hytta gammel']);
  });

  it('offers the word itself, and nothing twice', () => {
    const [word] = filterOptions(CHOICES, NO_FILTERS, ' papir ');
    expect(word?.options[0]?.next.ord).toEqual(['papir']);
    expect(labels('staples', { ...NO_FILTERS, motpart: ['2'], ord: ['staples'] })).toEqual([]);
  });
});

describe('wordsFrom', () => {
  it('splits on commas and lines, without doubles or blanks', () => {
    expect(wordsFrom('papir, a4;papir\n kopipapir ,')).toEqual(['papir', 'a4', 'kopipapir']);
  });
});

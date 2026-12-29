import { describe, expect, it } from 'vitest';

import {
  addressOf,
  chipsOf,
  drillInto,
  filtersFrom,
  filtersUsed,
  groupingsFor,
  isNarrowed,
  knownOnly,
  NO_FILTERS,
  questionFrom,
  withValue,
  without,
} from './analyse_filters';
import type { AnalysisAnswer, AnalysisChoices, AnalysisSlice, AnalysisUnderstood } from './api';
import { onlyTopic } from './analyse_page/topics';

const TODAY = '2026-11-27';

const NOTHING_SAID: AnalysisUnderstood = {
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
};

const slice = (key: string, label: string): AnalysisSlice => ({ key, label, belop: '1', andel: null, bilag: 1 });

describe('the address bar', () => {
  it('is the same filters back again', () => {
    const search = '?fra=2025-01-01&til=2025-12-31&side=kostnader&ord=papir&ord=a4&motpart=12&prosjekt=3&fordel_pa=konto';
    const filters = filtersFrom(search, TODAY);
    expect(filters.ord).toEqual(['papir', 'a4']);
    expect(filters.motpart).toEqual(['12']);
    expect(addressOf(filters)).toBe(`/analyse/${search}`);
  });

  it('is bare with nothing chosen', () => {
    expect(addressOf(NO_FILTERS)).toBe('/analyse/');
    expect(filtersFrom('', TODAY)).toEqual(NO_FILTERS);
  });

  it('round-trips all-time selection cleanly', () => {
    const allTime = filtersFrom('?all_tid=true', TODAY);
    expect(allTime.allTid).toBe(true);
    expect(allTime.fra).toBeNull();
    expect(allTime.til).toBeNull();
    expect(addressOf(allTime)).toBe('/analyse/?all_tid=true');
  });

  it('leaves out what cannot be a filter', () => {
    const filters = filtersFrom('?fra=2026-02-30&side=alt&fordel_pa=farge&ord=&ord=papir&ord=papir&motpart_navn=%20', TODAY);
    expect(filters).toEqual({ ...NO_FILTERS, ord: ['papir'] });
  });

  it('keeps names with signs and letters in them', () => {
    const filters = { ...NO_FILTERS, motpart_navn: 'Bø & Sønn AS', ord: ['kaffe/te'] };
    expect(filtersFrom(addressOf(filters).slice('/analyse/'.length), TODAY)).toEqual(filters);
  });

  it('leaves out what the search would refuse', () => {
    const many = Array.from({ length: 20 }, (_, n) => `ord=ord${n}`).join('&');
    const filters = filtersFrom(`?motpart=abc&motpart=-1&motpart=7&prosjekt=1.5&tema=0&${many}&uten_ord=${'x'.repeat(61)}`, TODAY);
    expect(filters.motpart).toEqual(['7']);
    expect([filters.prosjekt, filters.tema, filters.uten_ord]).toEqual([[], [], []]);
    expect(filters.ord).toHaveLength(12);
  });

  it('holds a question somebody linked to', () => {
    expect(questionFrom('?sporsmal=Hvor+mye+papir%3F')).toBe('Hvor mye papir?');
    expect(questionFrom('?ord=papir')).toBeNull();
  });
});

describe('a link from the chat', () => {
  // As the chat writes it: every parameter it can, dates always, spaces as %20.
  const link =
    '/analyse/?fra=2026-02-01&til=2026-10-31&side=kostnader&motpart_navn=B%C3%B8%20%26%20S%C3%B8nn%20AS' +
    '&ord=bl%C3%A5%20penn&ord=papir&uten_ord=porto&prosjekt=3&prosjekt=4&dimensjon=9&konto=6800' +
    '&kategori=kontorrekvisita&tema=7&fordel_pa=konto';

  it('gives the page the same filters', () => {
    expect(filtersFrom(link.slice('/analyse/'.length), TODAY)).toEqual({
      fra: '2026-02-01',
      til: '2026-10-31',
      side: 'kostnader',
      motpart: [],
      motpart_navn: 'Bø & Sønn AS',
      ord: ['blå penn', 'papir'],
      uten_ord: ['porto'],
      prosjekt: ['3', '4'],
      dimensjon: ['9'],
      konto: ['6800'],
      kategori: ['kontorrekvisita'],
      tema: ['7'],
      fordel_pa: 'konto',
    });
  });

  it('sends the search every parameter that was in it', () => {
    const sorted = (query: string): string[] => [...new URLSearchParams(query)].map((pair) => pair.join('=')).sort();
    const kept = addressOf(filtersFrom(link.slice('/analyse/'.length), TODAY));
    expect(sorted(kept.split('?')[1] ?? '')).toEqual(sorted(link.split('?')[1] ?? ''));
  });

  it('is «Hittil i år» when that is the period it was about', () => {
    expect(addressOf(filtersFrom(`?fra=2026-01-01&til=${TODAY}&motpart=1`, TODAY))).toBe('/analyse/?motpart=1');
  });

  it('loses only what these books do not have', () => {
    const item = (key: string): { key: string; label: string; active: boolean } => ({ key, label: key, active: true });
    const choices: AnalysisChoices = {
      motparter: [item('1')],
      prosjekter: [item('3')],
      dimensjoner: [],
      kontoer: [item('6800')],
      kategorier: [],
      temaer: [],
    };
    const known = knownOnly(filtersFrom(link.slice('/analyse/'.length), TODAY), choices);
    expect(known.prosjekt).toEqual(['3']);
    expect([known.dimensjon, known.kategori, known.tema]).toEqual([[], [], []]);
    expect(known.konto).toEqual(['6800']);
    expect(known.ord).toEqual(['blå penn', 'papir']);
    expect(known.motpart_navn).toBe('Bø & Sønn AS');
  });
});

describe('isNarrowed', () => {
  it('is true for anything but the period and the split', () => {
    expect(isNarrowed({ ...NO_FILTERS, fra: '2025-01-01', til: '2025-12-31', fordel_pa: 'konto' })).toBe(false);
    expect(isNarrowed({ ...NO_FILTERS, side: 'inntekter' })).toBe(true);
    expect(isNarrowed({ ...NO_FILTERS, tema: ['4'] })).toBe(true);
  });
});

describe('what was understood', () => {
  const said: AnalysisUnderstood = {
    ...NOTHING_SAID,
    side: 'kostnader',
    ord: ['papir'],
    motparter: [{ key: '12', label: 'Staples Norge AS', active: true }],
    prosjekter: [{ key: '3', label: 'Hytta', active: true }],
    temaer: [{ id: 7, navn: 'Kontor', ord: ['penn'], uten_ord: [] }],
  };

  it('becomes chips a person can read', () => {
    expect(chipsOf(said).map((chip) => `${chip.kind} ${chip.label}`)).toEqual([
      'Bare kostnader',
      'Tema Kontor',
      'Ord papir',
      'Hos Staples Norge AS',
      'Prosjekt Hytta',
    ]);
    expect(chipsOf({ ...NOTHING_SAID, motpart_navn: 'Ukjent AS' }).map((chip) => chip.filter)).toEqual(['motpart_navn']);
  });

  it('becomes the explicit filters the next step starts from', () => {
    const answer = {
      periode: { fra: '2026-01-01', til: '2026-11-27' },
      forstatt: said,
    } as AnalysisAnswer;
    const filters = filtersUsed(answer, '2026-11-27');
    expect(addressOf(filters)).toBe('/analyse/?side=kostnader&ord=papir&motpart=12&prosjekt=3&tema=7');
    expect(filtersUsed({ ...answer, periode: { fra: '2025-01-01', til: '2025-12-31' } }, '2026-11-27').fra).toBe('2025-01-01');
  });

  it('loses one thing per chip taken away', () => {
    const filters = { ...NO_FILTERS, ord: ['papir', 'a4'], side: 'kostnader' as const, motpart_navn: 'Ukjent AS' };
    expect(without(filters, { filter: 'ord', value: 'a4' }).ord).toEqual(['papir']);
    expect(without(filters, { filter: 'side', value: 'kostnader' }).side).toBeNull();
    expect(without(filters, { filter: 'motpart_navn', value: 'Ukjent AS' }).motpart_navn).toBeNull();
    expect(filters.ord).toEqual(['papir', 'a4']);
  });

  it('gains one, without doubles, and a register name replaces a typed one', () => {
    expect(withValue({ ...NO_FILTERS, ord: ['papir'] }, 'ord', 'papir').ord).toEqual(['papir']);
    expect(withValue({ ...NO_FILTERS, motpart_navn: 'Staples' }, 'motpart', '12')).toMatchObject({
      motpart: ['12'],
      motpart_navn: null,
    });
  });
});

describe('drillInto', () => {
  const filters = { ...NO_FILTERS, ord: ['papir'], prosjekt: ['3'], fordel_pa: 'motpart' as const };

  it('adds the row and lets the backend choose the next split', () => {
    expect(drillInto(filters, 'motpart', slice('12', 'Staples'))).toEqual({
      ...filters,
      motpart: ['12'],
      fordel_pa: null,
    });
    expect(drillInto(filters, 'konto', slice('6800', '6800 Kontorrekvisita'))?.konto).toEqual(['6800']);
  });

  it('goes from a project to the part of it that was pressed', () => {
    expect(drillInto(filters, 'prosjekt', slice('9', 'Hytta: tak'))?.prosjekt).toEqual(['9']);
  });

  it('uses the name for a supplier only the document knows', () => {
    expect(drillInto(filters, 'motpart', slice('motpart:Clas Ohlson', 'Clas Ohlson'))).toMatchObject({
      motpart: [],
      motpart_navn: 'Clas Ohlson',
    });
  });

  it('goes nowhere from what is not one thing', () => {
    expect(drillInto(filters, 'motpart', slice('uten_motpart', 'Uten motpart'))).toBeNull();
    expect(drillInto(filters, 'prosjekt', slice('uten_prosjekt', 'Uten prosjekt'))).toBeNull();
    expect(drillInto(filters, 'kategori', slice('ikke_lest', 'Ikke lest ennå'))).toBeNull();
  });
});

describe('groupingsFor', () => {
  it('offers what the books have and is not already settled', () => {
    expect(groupingsFor(NO_FILTERS, { projects: true, categories: true })).toEqual(['motpart', 'kategori', 'prosjekt', 'konto']);
    expect(groupingsFor(NO_FILTERS, { projects: false, categories: false })).toEqual(['motpart', 'konto']);
    expect(groupingsFor({ ...NO_FILTERS, motpart: ['12'] }, { projects: true, categories: false })).toEqual(['prosjekt', 'konto']);
    expect(groupingsFor({ ...NO_FILTERS, motpart: ['12', '13'] }, { projects: false, categories: false })).toEqual(['motpart', 'konto']);
  });
});

describe('onlyTopic', () => {
  it('preserves explicit dates and all-time selection when toggling a topic', () => {
    const allTime = filtersFrom('?all_tid=true', TODAY);
    const chosen = onlyTopic(allTime, '7');
    expect(chosen.allTid).toBe(true);
    expect(chosen.tema).toEqual(['7']);
    expect(addressOf(chosen)).toBe('/analyse/?all_tid=true&tema=7');

    const cleared = onlyTopic(chosen, '7');
    expect(cleared.allTid).toBe(true);
    expect(cleared.tema).toEqual([]);

    const custom = { ...NO_FILTERS, fra: '2025-01-01', til: '2025-12-31', ord: ['papir'] };
    expect(onlyTopic(custom, '9')).toMatchObject({
      fra: '2025-01-01',
      til: '2025-12-31',
      ord: [],
      tema: ['9'],
    });
  });
});

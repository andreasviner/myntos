/**
 * What a search on the Analyse page is narrowed by, and its two other shapes:
 * the address bar and the chips.
 *
 * The parameter names are the API's own (`GET …/analyse/sok`), repeated for
 * lists. A link the chat hands out is therefore the same question on the page,
 * a reload keeps it, and Back goes to the question before.
 */

import type {
  AnalysisAnswer,
  AnalysisChoices,
  AnalysisGrouping,
  AnalysisSide,
  AnalysisSlice,
  AnalysisUnderstood,
} from './api';
import { ALL_TIME, linkDates, tidyDates, type Dates } from './analyse_period';
import { t } from './i18n';

const LISTS = ['ord', 'uten_ord', 'motpart', 'prosjekt', 'dimensjon', 'konto', 'kategori', 'tema'] as const;
export type ListFilter = (typeof LISTS)[number];
type WordFilter = 'ord' | 'uten_ord';

function isWords(name: ListFilter): name is WordFilter {
  return name === 'ord' || name === 'uten_ord';
}

/** The filters that are numbers in the books. The rest are words, account numbers and categories. */
const IDS: ReadonlySet<ListFilter> = new Set(['motpart', 'prosjekt', 'dimensjon', 'tema']);
/** What the search takes: more is refused outright. */
const MAX_WORDS = 12;
const MAX_WORD_LENGTH = 60;
const MAX_NAME_LENGTH = 120;
const MAX_VALUES = 50;

const GROUPINGS: readonly AnalysisGrouping[] = ['motpart', 'kategori', 'prosjekt', 'konto'];

export interface Filters extends Dates, Record<ListFilter, string[]> {
  side: AnalysisSide | null;
  /** A counterparty by a name that is in no register. */
  motpart_navn: string | null;
  fordel_pa: AnalysisGrouping | null;
}

export const NO_FILTERS: Filters = {
  fra: null,
  til: null,
  side: null,
  ord: [],
  uten_ord: [],
  motpart: [],
  motpart_navn: null,
  prosjekt: [],
  dimensjon: [],
  konto: [],
  kategori: [],
  tema: [],
  fordel_pa: null,
};

export function isGrouping(value: string | null | undefined): value is AnalysisGrouping {
  return (GROUPINGS as readonly (string | null | undefined)[]).includes(value);
}

function canBe(name: ListFilter, value: string): boolean {
  if (IDS.has(name)) return /^[1-9]\d{0,14}$/.test(value);
  return value !== '' && value.length <= MAX_WORD_LENGTH;
}

/** The filters in an address. What cannot be one is left out rather than sent on. */
export function filtersFrom(search: string, today: string): Filters {
  const params = new URLSearchParams(search);
  const fra = params.get('fra');
  const til = params.get('til');
  const dates = fra === null && til === null && params.get('all_tid') === 'true' ? ALL_TIME : linkDates(fra, til, today);
  const filters: Filters = { ...NO_FILTERS, ...dates };
  for (const name of LISTS) {
    const values = new Set(params.getAll(name).map((value) => value.trim()));
    filters[name] = [...values]
      .filter((value) => canBe(name, value))
      .slice(0, isWords(name) ? MAX_WORDS : MAX_VALUES);
  }
  const side = params.get('side');
  filters.side = side === 'inntekter' || side === 'kostnader' ? side : null;
  const party = params.get('motpart_navn')?.trim() ?? '';
  filters.motpart_navn = party !== '' && party.length <= MAX_NAME_LENGTH ? party : null;
  const grouping = params.get('fordel_pa');
  filters.fordel_pa = isGrouping(grouping) ? grouping : null;
  return filters;
}

/** The filters this company's books have, for a link to something that is gone or is another company's. */
export function knownOnly(filters: Filters, choices: AnalysisChoices): Filters {
  const held: Record<Exclude<ListFilter, WordFilter>, string[]> = {
    motpart: choices.motparter.map((item) => item.key),
    prosjekt: choices.prosjekter.map((item) => item.key),
    dimensjon: choices.dimensjoner.map((item) => item.key),
    konto: choices.kontoer.map((item) => item.key),
    kategori: choices.kategorier.map((item) => item.key),
    tema: choices.temaer.map((topic) => String(topic.id)),
  };
  const known = { ...filters };
  for (const name of LISTS) {
    if (!isWords(name)) known[name] = filters[name].filter((value) => held[name].includes(value));
  }
  return known;
}

/** A question in the address, from a link somebody made with words. */
export function questionFrom(search: string): string | null {
  return new URLSearchParams(search).get('sporsmal')?.trim() || null;
}

export function paramsOf(filters: Filters): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.allTid === true && filters.fra === null && filters.til === null) {
    params.set('all_tid', 'true');
  }
  for (const name of ['fra', 'til', 'side'] as const) {
    const value = filters[name];
    if (value !== null) params.set(name, value);
  }
  for (const name of LISTS) for (const value of filters[name]) params.append(name, value);
  if (filters.motpart_navn !== null) params.set('motpart_navn', filters.motpart_navn);
  if (filters.fordel_pa !== null) params.set('fordel_pa', filters.fordel_pa);
  return params;
}

/** The page's address for these filters, without a trailing `?`. */
export function addressOf(filters: Filters, path = '/analyse/'): string {
  const query = paramsOf(filters).toString();
  return query === '' ? path : `${path}?${query}`;
}

/** Whether anything but the period is chosen, so the page answers instead of giving the overview. */
export function isNarrowed(filters: Filters): boolean {
  return filters.side !== null || filters.motpart_navn !== null || LISTS.some((name) => filters[name].length > 0);
}

/** The filters an answer used, so the next step starts from what was understood. */
export function filtersUsed(answer: AnalysisAnswer, today: string): Filters {
  const said = answer.forstatt;
  const keys = (items: Array<{ key: string }>): string[] => items.map((item) => item.key);
  return {
    ...tidyDates(answer.periode.fra, answer.periode.til, today),
    side: said.side,
    ord: said.ord,
    uten_ord: said.uten_ord,
    motpart: keys(said.motparter),
    motpart_navn: said.motparter.length > 0 ? null : said.motpart_navn,
    prosjekt: keys(said.prosjekter),
    dimensjon: keys(said.dimensjoner),
    konto: keys(said.kontoer),
    kategori: keys(said.kategorier),
    tema: said.temaer.map((topic) => String(topic.id)),
    fordel_pa: null,
  };
}

// --- Chips ---------------------------------------------------------------------------

export interface Chip {
  filter: ListFilter | 'side' | 'motpart_navn';
  value: string;
  /** What it is, in one word: «Prosjekt». */
  kind: string;
  /** The name, which is the company's own word for it. */
  label: string;
}

/** What was understood, one chip per value, in the order a sentence would say it. */
export function chipsOf(said: AnalysisUnderstood): Chip[] {
  const chips: Chip[] = [];
  const add = (filter: Chip['filter'], kind: string, items: Array<{ key: string; label: string }>): void => {
    for (const item of items) chips.push({ filter, value: item.key, kind, label: item.label });
  };
  const words = (list: string[]): Array<{ key: string; label: string }> =>
    list.map((word) => ({ key: word, label: word }));
  if (said.side !== null) {
    add('side', t('Bare', 'Only'), [
      { key: said.side, label: said.side === 'inntekter' ? t('inntekter', 'revenue') : t('kostnader', 'expenses') },
    ]);
  }
  add('tema', t('Tema', 'Topic'), said.temaer.map((topic) => ({ key: String(topic.id), label: topic.navn })));
  add('ord', t('Ord', 'Word'), words(said.ord));
  add('uten_ord', t('Uten ordet', 'Without the word'), words(said.uten_ord));
  add('motpart', t('Hos', 'With'), said.motparter);
  if (said.motparter.length === 0 && said.motpart_navn !== null) {
    add('motpart_navn', t('Hos', 'With'), words([said.motpart_navn]));
  }
  add('prosjekt', t('Prosjekt', 'Project'), said.prosjekter);
  // «Avdeling: Bergen» says what it is itself.
  add('dimensjon', '', said.dimensjoner);
  add('kategori', t('Kategori', 'Category'), said.kategorier);
  add('konto', t('Konto', 'Account'), said.kontoer);
  return chips;
}

export function without(filters: Filters, chip: Pick<Chip, 'filter' | 'value'>): Filters {
  if (chip.filter === 'side' || chip.filter === 'motpart_navn') return { ...filters, [chip.filter]: null };
  return { ...filters, [chip.filter]: filters[chip.filter].filter((value) => value !== chip.value) };
}

export function withValue(filters: Filters, filter: ListFilter, value: string): Filters {
  if (filters[filter].includes(value)) return filters;
  const added = { ...filters, [filter]: [...filters[filter], value] };
  return filter === 'motpart' ? { ...added, motpart_navn: null } : added;
}

// --- The ranked list -----------------------------------------------------------------

/**
 * The filters after pressing a row in the ranked list, or null for a row that
 * is not one thing («Uten motpart», «Ikke lest ennå»). The row takes the place
 * of what was chosen of the same kind, since it is a part of it, and the list
 * goes back to the split the backend finds best for the new question.
 */
export function drillInto(filters: Filters, grouping: AnalysisGrouping, slice: AnalysisSlice): Filters | null {
  const next: Filters = { ...filters, fordel_pa: null };
  if (grouping === 'motpart') {
    if (/^\d+$/.test(slice.key)) return { ...next, motpart: [slice.key], motpart_navn: null };
    // Read off the document by KI, and in no register: known by its name only.
    return slice.key.startsWith('motpart:') ? { ...next, motpart: [], motpart_navn: slice.label } : null;
  }
  if (slice.key === 'uten_prosjekt' || slice.key === 'ikke_lest') return null;
  return { ...next, [grouping]: [slice.key] };
}

/** The splits worth offering: not by what one value of is already chosen, or what the books do not use. */
export function groupingsFor(filters: Filters, has: { projects: boolean; categories: boolean }): AnalysisGrouping[] {
  return GROUPINGS.filter((grouping) => {
    if (grouping === 'prosjekt' && !has.projects) return false;
    if (grouping === 'kategori' && !has.categories) return false;
    if (grouping === 'motpart' && filters.motpart_navn !== null) return false;
    return filters[grouping].length !== 1 || grouping === 'prosjekt';
  });
}

export function groupingLabel(grouping: AnalysisGrouping, side: AnalysisSide): string {
  switch (grouping) {
    case 'motpart':
      return side === 'inntekter' ? t('Kunde', 'Customer') : t('Leverandør', 'Supplier');
    case 'kategori':
      return t('Kategori', 'Category');
    case 'prosjekt':
      return t('Prosjekt', 'Project');
    case 'konto':
      return t('Konto', 'Account');
  }
}

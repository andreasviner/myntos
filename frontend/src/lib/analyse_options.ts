/**
 * What «+ Filter» offers: everything a search can be narrowed by, found by
 * typing a part of its name.
 */

import type { AnalysisChoiceItem, AnalysisChoices } from './api';
import { withValue, type Filters, type ListFilter } from './analyse_filters';
import { t } from './i18n';

export interface FilterOption {
  label: string;
  /** Whether the name is the company's own, and so never translated. */
  own: boolean;
  next: Filters;
}

export interface OptionGroup {
  title: string;
  options: FilterOption[];
}

/** With nothing typed, a group is a taste of what is there. */
const FEW = 5;
const MANY = 12;

/** Lower case and without accents, so «ostfold» finds «Østfold» and «cafe» finds «Café». */
function plain(text: string): string {
  return text
    .toLowerCase()
    .replaceAll('ø', 'o')
    .replaceAll('æ', 'ae')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '');
}

/** The groups with something to offer for what is typed, without what is chosen already. */
export function filterOptions(choices: AnalysisChoices, filters: Filters, typed: string): OptionGroup[] {
  const wanted = plain(typed.trim());
  const groups: OptionGroup[] = [];
  const add = (title: string, filter: ListFilter, items: AnalysisChoiceItem[]): void => {
    const free = items.filter((item) => !filters[filter].includes(item.key) && plain(item.label).includes(wanted));
    // A name that starts with what is typed is the likelier one, and one that is over the least likely.
    const rank = (item: AnalysisChoiceItem): number =>
      (item.active ? 0 : 2) + (wanted !== '' && !plain(item.label).startsWith(wanted) ? 1 : 0);
    const options = free
      .map((item) => ({ item, rank: rank(item) }))
      .sort((a, b) => a.rank - b.rank)
      .slice(0, wanted === '' ? FEW : MANY)
      .map(({ item }) => ({ label: item.label, own: true, next: withValue(filters, filter, item.key) }));
    if (options.length > 0) groups.push({ title, options });
  };

  if (typed.trim() !== '') {
    const word = typed.trim();
    if (!filters.ord.includes(word)) {
      groups.push({
        title: t('Ord på bilagene', 'Words on the vouchers'),
        options: [{ label: word, own: true, next: withValue(filters, 'ord', word) }],
      });
    }
  } else if (filters.side === null) {
    groups.push({
      title: t('Inntekter eller kostnader', 'Revenue or expenses'),
      options: [
        { label: t('Bare kostnader', 'Only expenses'), own: false, next: { ...filters, side: 'kostnader' } },
        { label: t('Bare inntekter', 'Only revenue'), own: false, next: { ...filters, side: 'inntekter' } },
      ],
    });
  }
  add(t('Prosjekter', 'Projects'), 'prosjekt', choices.prosjekter);
  add(t('Kunder og leverandører', 'Customers and suppliers'), 'motpart', choices.motparter);
  add(t('Avdelinger og annet', 'Departments and more'), 'dimensjon', choices.dimensjoner);
  add(
    t('Temaer', 'Topics'),
    'tema',
    choices.temaer.map((topic) => ({ key: String(topic.id), label: topic.navn, active: true })),
  );
  add(t('Kategorier', 'Categories'), 'kategori', choices.kategorier);
  add(t('Kontoer', 'Accounts'), 'konto', choices.kontoer);
  return groups;
}

/** «papir, a4» as words, for the topic forms. */
export function wordsFrom(text: string): string[] {
  return [...new Set(text.split(/[,;\n]/).map((word) => word.trim()))].filter((word) => word !== '');
}

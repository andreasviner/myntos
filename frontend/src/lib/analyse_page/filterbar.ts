/** The period, what the question was understood as, and «+ Filter» for adding to it. */

import type { AnalysisChoices, AnalysisPeriod, AnalysisUnderstood } from '../api';
import { chipsOf, NO_FILTERS, without, type Filters } from '../analyse_filters';
import { filterOptions } from '../analyse_options';
import {
  choiceOf,
  datesOf,
  isDate,
  olderYears,
  tidyDates,
  wholeYear,
  yearOf,
  type Dates,
  type PeriodChoice,
} from '../analyse_period';
import { el, show } from '../dom';
import { t } from '../i18n';
import { h, pressable, type PageContext } from './build';

export interface FilterBar {
  draw(filters: Filters, period: AnalysisPeriod | null, said: AnalysisUnderstood | null): void;
  setYears(years: number[]): void;
  setChoices(choices: AnalysisChoices): void;
}

export function mountFilterBar(ctx: PageContext): FilterBar {
  const periodButtons = [...document.querySelectorAll<HTMLButtonElement>('[data-period]')];
  const ownForm = el<HTMLFormElement>('#an-own-dates');
  const from = el<HTMLInputElement>('#an-from');
  const to = el<HTMLInputElement>('#an-to');
  const ownError = el('#an-dates-error');
  const yearRow = el('#an-older-years');
  const chipRow = el('#an-chips');
  const panel = el('#an-filter-panel');
  const search = el<HTMLInputElement>('#an-filter-search');
  const list = el('#an-filter-options');

  let filters: Filters = NO_FILTERS;
  let years: number[] = [];
  let choices: AnalysisChoices | null = null;
  let ownOpen = false;
  let addButton: HTMLButtonElement | null = null;

  const pick = (dates: Dates): void => {
    ownOpen = false;
    ctx.go({ ...filters, allTid: false, ...dates });
  };

  function drawPeriod(): void {
    const chosen = ownOpen ? 'egne' : choiceOf(filters, ctx.today);
    for (const button of periodButtons) {
      const own = button.dataset.period === 'egne';
      button.setAttribute('aria-pressed', String(button.dataset.period === chosen));
      if (own) button.setAttribute('aria-expanded', String(ownOpen));
    }
    // «I fjor» is there only when the books go that far back.
    const lastYear = periodButtons.find((button) => button.dataset.period === 'i-fjor');
    if (lastYear !== undefined) show(lastYear, chosen === 'i-fjor' || years.includes(yearOf(ctx.today) - 1));
    show(ownForm, ownOpen);
    const older = olderYears(years, ctx.today);
    yearRow.replaceChildren(
      ...older.map((year) => pressable(String(year), 'an-choice', () => pick(wholeYear(year)))),
    );
    show(yearRow, older.length > 0);
  }

  for (const button of periodButtons) {
    button.addEventListener('click', () => {
      const choice = button.dataset.period as PeriodChoice;
      if (choice !== 'egne') {
        pick(datesOf(choice, ctx.today));
        return;
      }
      ownOpen = !ownOpen;
      drawPeriod();
      if (ownOpen) from.focus();
    });
  }

  ownForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const complete = isDate(from.value) && isDate(to.value);
    const wrong = !complete
      ? t('Fyll inn begge datoene.', 'Fill in both dates.')
      : from.value > to.value
        ? t('Fra-datoen må være før til-datoen.', 'The from date must be before the to date.')
        : '';
    ownError.textContent = wrong;
    show(ownError, wrong !== '');
    if (wrong === '') pick(tidyDates(from.value, to.value, ctx.today));
  });

  function drawOptions(): void {
    if (choices === null) {
      list.replaceChildren(h('p', { class: 'card-hint' }, t('Henter …', 'Loading …')));
      return;
    }
    const groups = filterOptions(choices, filters, search.value);
    if (groups.length === 0) {
      list.replaceChildren(h('p', { class: 'card-hint' }, t('Ingenting med det navnet.', 'Nothing by that name.')));
      return;
    }
    list.replaceChildren(
      ...groups.map((group) =>
        h(
          'div',
          { class: 'an-option-group', attrs: { role: 'group', 'aria-label': group.title } },
          h('p', { class: 'an-option-title', attrs: { 'aria-hidden': 'true' } }, group.title),
          h(
            'div',
            { class: 'an-choices' },
            ...group.options.map((option) => {
              const button = pressable(option.label, 'an-choice', () => {
                openPanel(false);
                ctx.go(option.next);
              });
              if (option.own) button.setAttribute('data-no-translate', '');
              return button;
            }),
          ),
        ),
      ),
    );
  }

  function openPanel(open: boolean): void {
    show(panel, open);
    addButton?.setAttribute('aria-expanded', String(open));
    if (!open) return;
    search.value = '';
    drawOptions();
    search.focus();
  }

  search.addEventListener('input', drawOptions);
  search.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    list.querySelector('button')?.click();
  });
  panel.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    openPanel(false);
    addButton?.focus();
  });

  function drawChips(said: AnalysisUnderstood | null): void {
    const chips = said === null ? [] : chipsOf(said);
    addButton = pressable(t('Legg til filter', 'Add filter'), 'an-choice an-choice-add', () => openPanel(panel.hidden));
    addButton.setAttribute('aria-expanded', 'false');
    addButton.setAttribute('aria-controls', 'an-filter-panel');
    const items = chips.map((chip) => {
      const button = h(
        'button',
        { class: 'an-chip', attrs: { type: 'button' } },
        chip.kind === '' ? null : h('span', { class: 'an-chip-kind' }, `${chip.kind} `),
        h('span', { own: true }, chip.label),
        h('span', { class: 'visually-hidden' }, t(', ta bort', ', remove')),
        cross(),
      );
      button.addEventListener('click', () => ctx.go(without(filters, chip)));
      return button;
    });
    const clear =
      chips.length > 1
        ? pressable(t('Ta bort alle', 'Remove all'), 'btn-link an-quiet', () =>
            ctx.go({ ...NO_FILTERS, fra: filters.fra, til: filters.til, allTid: filters.allTid }),
          )
        : null;
    chipRow.replaceChildren(...items, addButton, ...(clear === null ? [] : [clear]));
  }

  return {
    draw: (next, period, said) => {
      filters = next;
      if (period !== null) {
        from.value = period.fra;
        to.value = period.til;
      }
      show(ownError, false);
      show(panel, false);
      drawPeriod();
      drawChips(said);
    },
    setYears: (next) => {
      years = next;
      drawPeriod();
    },
    setChoices: (next) => {
      choices = next;
      if (!panel.hidden) drawOptions();
    },
  };
}

/** The cross on a chip, drawn like the other icons on the site. */
function cross(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 12 12');
  svg.setAttribute('class', 'an-cross');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', 'M2.5 2.5l7 7M9.5 2.5l-7 7');
  svg.append(path);
  return svg;
}

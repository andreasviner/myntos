/** Where the money went or came from: the months as a chart, and one ranked list. */

import type {
  AnalysisAnswer,
  AnalysisChoices,
  AnalysisFigures,
  AnalysisGrouping,
  AnalysisSide,
  AnalysisSlice,
  AnalysisSplit,
} from '../api';
import { drillInto, groupingLabel, groupingsFor, type Filters } from '../analyse_filters';
import { amountText, isZero, shareText, showsAsNothing, toOre } from '../analyse_figures';
import { monthsChart } from '../analyse_months';
import { renderChart } from '../charts';
import { el, show } from '../dom';
import { t } from '../i18n';
import { errorText, h, linkTo, pressable, type PageContext } from './build';

/** The rows shown before «Vis alle». */
const TOP_ROWS = 8;

export interface BreakdownInput {
  filters: Filters;
  answer: AnalysisAnswer;
  /** The page's own figures when nothing is asked, which bring their charts. */
  figures: AnalysisFigures | null;
}

export interface Breakdown {
  draw(input: BreakdownInput): void;
  /** The same question a year earlier, when it arrives: a quieter series in the chart. */
  setYearBefore(before: AnalysisAnswer): void;
  setChoices(choices: AnalysisChoices): void;
}

type FetchSplit = (filters: Filters, side: AnalysisSide, grouping: AnalysisGrouping) => Promise<AnalysisSplit>;

export function mountBreakdown(
  ctx: PageContext,
  fetchSplit: FetchSplit,
  onGrouping: (grouping: AnalysisGrouping) => void,
): Breakdown {
  const section = el('#an-money');
  const title = el('#an-money-title');
  const sideSwitch = el('#an-sides');
  const chartBox = el('#an-chart');
  const tabs = el('#an-groupings');
  const list = el('#an-ranks');

  let input: BreakdownInput | null = null;
  let before: AnalysisAnswer | null = null;
  let choices: AnalysisChoices | null = null;
  let side: AnalysisSide = 'kostnader';
  let split: AnalysisSplit | null = null;
  let all = false;
  let asked = 0;

  function sides(): AnalysisSide[] {
    if (input === null) return [];
    const { forstatt, nokkeltall } = input.answer;
    if (forstatt.side !== null) return [forstatt.side];
    return (['kostnader', 'inntekter'] as const).filter((one) => !isZero(nokkeltall[one]));
  }

  async function load(nextSide: AnalysisSide, grouping: AnalysisGrouping): Promise<void> {
    if (input === null) return;
    const ask = ++asked;
    side = nextSide;
    all = false;
    drawHead(grouping);
    drawChart();
    list.setAttribute('aria-busy', 'true');
    try {
      const next = await fetchSplit(input.filters, side, grouping);
      if (ask !== asked) return;
      split = next;
      drawHead(grouping);
      drawList();
    } catch (error: unknown) {
      if (ask !== asked) return;
      list.replaceChildren(
        h('li', { class: 'card-hint' }, errorText(error, t('Vi fikk ikke hentet fordelingen.', 'We could not get the breakdown.'))),
      );
    } finally {
      if (ask === asked) list.removeAttribute('aria-busy');
    }
  }

  function drawHead(grouping: AnalysisGrouping): void {
    title.textContent =
      side === 'inntekter' ? t('Hvor kom pengene fra?', 'Where did the money come from?') : t('Hva gikk pengene til?', 'Where did the money go?');
    const offered = sides();
    show(sideSwitch, offered.length > 1);
    sideSwitch.replaceChildren(
      ...offered.map((one) => {
        const button = pressable(
          one === 'inntekter' ? t('Inntekter', 'Revenue') : t('Kostnader', 'Expenses'),
          'an-segment',
          () => {
            if (one !== side) void load(one, grouping);
          },
        );
        button.setAttribute('aria-pressed', String(one === side));
        return button;
      }),
    );
    const groupings =
      input === null
        ? []
        : groupingsFor(input.filters, {
            projects: (choices?.prosjekter.length ?? 0) > 0,
            categories: input.answer.ki !== null && (choices?.kategorier.length ?? 0) > 0,
          });
    if (!groupings.includes(grouping)) groupings.push(grouping);
    show(tabs, groupings.length > 1);
    tabs.replaceChildren(
      ...groupings.map((one) => {
        const button = pressable(groupingLabel(one, side), 'an-tab', () => {
          if (one === split?.grupper && list.getAttribute('aria-busy') !== 'true') return;
          onGrouping(one);
          void load(side, one);
        });
        button.setAttribute('aria-pressed', String(one === grouping));
        return button;
      }),
    );
  }

  function drawChart(): void {
    if (input === null) return;
    // In overview mode, the standardized charts grid above already renders
    // revenue, costs, profit and splits, so keep the breakdown card focused
    // on the interactive ranked list without duplicating a monthly chart.
    const chart = input.figures !== null ? null : monthsChart(input.answer, side, before);
    show(chartBox, chart !== null);
    chartBox.replaceChildren(...(chart === null ? [] : [renderChart(chart)]));
    section.dataset.chart = String(chart !== null);
  }

  function drawList(): void {
    if (split === null) return;
    const { grupper } = split;
    // The answer still has every part, so they add up to the sum above to the øre.
    const deler = split.deler.filter((part) => !showsAsNothing(part.belop));
    const largest = deler.reduce((max, part) => {
      const size = toOre(part.belop) ?? 0n;
      return size > max ? size : max;
    }, 0n);
    const shown = all ? deler : deler.slice(0, TOP_ROWS);
    list.replaceChildren(...shown.map((part) => h('li', {}, row(part, grupper, largest))));
    if (deler.length === 0) {
      list.append(h('li', { class: 'card-hint' }, t('Ingenting å fordele her.', 'Nothing to break down here.')));
    }
    if (deler.length > shown.length) {
      list.append(
        h(
          'li',
          {},
          pressable(t(`Vis alle ${deler.length}`, `Show all ${deler.length}`), 'btn-link an-quiet', () => {
            all = true;
            drawList();
          }),
        ),
      );
    }
    const projects = grupper === 'prosjekt' || (input?.answer.forstatt.prosjekter.length ?? 0) > 0;
    if (projects) {
      list.append(
        h('li', { class: 'an-quiet' }, linkTo('/timer/', t('Se timer og prosjekter', 'See hours and projects'))),
      );
    }
  }

  function row(part: AnalysisSlice, grouping: AnalysisGrouping, largest: bigint): HTMLElement {
    const size = toOre(part.belop) ?? 0n;
    // Whole numbers all the way, so the widest bar is the largest amount exactly.
    const width = largest > 0n && size > 0n ? Number((size * 1000n) / largest) / 10 : 0;
    const bar = h('span', { class: 'an-rank-bar', attrs: { 'aria-hidden': 'true' } }, h('span'));
    (bar.firstElementChild as HTMLElement).style.width = `${width}%`;
    const inside = [
      h('span', { class: 'an-rank-name', own: true }, part.label),
      h('span', { class: 'an-rank-amount', own: true }, amountText(part.belop)),
      h('span', { class: 'an-rank-share', own: true }, part.andel === null ? '' : shareText(part.andel)),
      bar,
    ];
    const next = input === null ? null : drillInto(input.filters, grouping, part);
    if (next === null || isSameChoice(next)) return h('div', { class: 'an-rank' }, ...inside);
    const button = h(
      'button',
      { class: 'an-rank', attrs: { type: 'button' } },
      ...inside,
      h('span', { class: 'visually-hidden' }, t('. Se bare dette', '. See only this')),
    );
    button.addEventListener('click', () => ctx.go(next));
    return button;
  }

  /** A project split by project has a row that is the project already chosen. */
  function isSameChoice(next: Filters): boolean {
    if (input === null || split === null) return false;
    const chosen = input.filters[split.grupper];
    const [pressed] = next[split.grupper];
    return pressed !== undefined && chosen.length === 1 && chosen[0] === pressed;
  }

  return {
    draw: (next) => {
      asked += 1;
      input = next;
      before = null;
      all = false;
      split = next.answer.fordeling;
      side = split.side;
      show(section, next.answer.antall_treff > 0);
      list.removeAttribute('aria-busy');
      drawHead(split.grupper);
      drawChart();
      drawList();
    },
    setYearBefore: (answer) => {
      before = answer;
      drawChart();
    },
    setChoices: (next) => {
      choices = next;
      if (split !== null) drawHead(split.grupper);
    },
  };
}

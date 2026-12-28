/** The months of an answer as a chart, with the year before behind them. */

import type { AnalysisAnswer, AnalysisSide, Chart, ChartSeries } from './api';
import { yearOf } from './analyse_period';
import { t } from './i18n';

/** «2026» when the period is within one year, otherwise what it is. */
function seriesName(answer: Pick<AnalysisAnswer, 'periode'>, fallback: string): string {
  const { fra, til } = answer.periode;
  return yearOf(fra) === yearOf(til) ? String(yearOf(fra)) : fallback;
}

export function sideTitle(side: AnalysisSide): string {
  return side === 'inntekter'
    ? t('Inntekter måned for måned', 'Revenue month by month')
    : t('Kostnader måned for måned', 'Expenses month by month');
}

/**
 * One side of an answer, month by month, or null when there is only one month
 * and so nothing to compare along. `before` is the same question a year
 * earlier; its months line up by place, since the period is as long.
 */
export function monthsChart(answer: AnalysisAnswer, side: AnalysisSide, before: AnalysisAnswer | null): Chart | null {
  if (answer.maneder.length < 2) return null;
  const series: ChartSeries[] = [
    {
      key: side,
      label: seriesName(answer, t('Perioden', 'The period')),
      role: 'hoved',
      values: answer.maneder.map((month) => month[side]),
    },
  ];
  if (before !== null && before.maneder.length === answer.maneder.length) {
    series.push({
      key: 'forrige',
      label: seriesName(before, t('Året før', 'The year before')),
      role: 'sammenligning',
      values: before.maneder.map((month) => month[side]),
    });
  }
  return {
    id: `sok-${side}`,
    view: 'kolonner',
    title: sideTitle(side),
    caption: null,
    unit: 'kr',
    x: { kind: 'maned', labels: answer.maneder.map((month) => month.maned) },
    series,
    slices: null,
    total: null,
    dataset: { name: `${side}_per_maned`, params: {} },
  };
}

// --- The overview's own charts: where the books begin and end ---------------------------

export function mainValues(chart: Chart | undefined): Array<string | null> {
  return chart?.series.find((series) => series.role === 'hoved')?.values ?? [];
}

/**
 * Whether any month of the period has books. A month outside the books is
 * `null`, which is not the same as a month that came to zero.
 */
export function periodHasBooks(values: Array<string | null>): boolean {
  return values.some((value) => value !== null);
}

/**
 * The first month with books, as `YYYY-MM`, when the period starts before it.
 * A company that came to Myntos in November has empty columns from January to
 * October, and without a word those read as ten months of nothing earned.
 */
export function startsBeforeBooks(labels: string[], values: Array<string | null>): string | null {
  const first = values.findIndex((value) => value !== null);
  return first > 0 ? (labels[first] ?? null) : null;
}

/** Whether the period runs into months after the last voucher, which are not quiet but not booked yet. */
export function endsAfterBooks(lastVoucher: string, til: string): boolean {
  return lastVoucher.slice(0, 7) < til.slice(0, 7);
}

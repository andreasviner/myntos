/**
 * Standardized overview charts inside «Nøkkeltall»: revenue per month, expenses
 * per month, profit trend per month, and an interactive split donut/bar card.
 *
 * Every figure comes straight from the backend's dataset registry (`diagrammer`
 * from `GET …/analyse` plus `resultat_per_maned`). Hidden when narrowed to a
 * specific filter/search, where the focused breakdown chart takes over.
 */

import type { AnalysisFigures, AnalysisSide, Chart } from '../api';
import { renderChart } from '../charts';
import { el, show } from '../dom';
import { t } from '../i18n';
import { pressable } from './build';

export interface OverviewCharts {
  draw(figures: AnalysisFigures | null, resultChart: Chart | null): void;
}

export function mountOverviewCharts(): OverviewCharts {
  const section = el('#an-overview-charts');
  const incomeHost = el('#an-std-income');
  const costHost = el('#an-std-costs');
  const resultHost = el('#an-std-result');
  const resultCard = el('#an-std-result-card');
  const splitHost = el('#an-std-split');
  const splitSwitch = el('#an-std-split-switch');

  let currentFigures: AnalysisFigures | null = null;
  let splitSide: AnalysisSide = 'kostnader';

  function drawSplit(): void {
    if (currentFigures === null) return;
    const costChart = currentFigures.diagrammer[3];
    const incomeChart = currentFigures.diagrammer[2];
    const hasCosts = (costChart?.slices?.length ?? 0) > 0;
    const hasIncome = (incomeChart?.slices?.length ?? 0) > 0;
    if (splitSide === 'kostnader' && !hasCosts && hasIncome) splitSide = 'inntekter';
    if (splitSide === 'inntekter' && !hasIncome && hasCosts) splitSide = 'kostnader';

    show(splitSwitch, hasCosts && hasIncome);
    splitSwitch.replaceChildren(
      ...(['kostnader', 'inntekter'] as const).map((side) => {
        const button = pressable(
          side === 'kostnader' ? t('Kostnader', 'Expenses') : t('Inntekter', 'Revenue'),
          'an-segment',
          () => {
            if (side === splitSide) return;
            splitSide = side;
            drawSplit();
          },
        );
        button.setAttribute('aria-pressed', String(side === splitSide));
        return button;
      }),
    );

    const chosen = splitSide === 'inntekter' ? incomeChart : costChart;
    splitHost.replaceChildren(...(chosen === undefined ? [] : [renderChart(chosen)]));
  }

  return {
    draw: (figures, resultChart) => {
      currentFigures = figures;
      const visible = figures !== null && figures.diagrammer.length >= 2;
      show(section, visible);
      if (!visible) return;

      const incomeMonths = figures.diagrammer[0];
      const costMonths = figures.diagrammer[1];
      incomeHost.replaceChildren(...(incomeMonths === undefined ? [] : [renderChart(incomeMonths)]));
      costHost.replaceChildren(...(costMonths === undefined ? [] : [renderChart(costMonths)]));

      show(resultCard, resultChart !== null);
      resultHost.replaceChildren(...(resultChart === null ? [] : [renderChart(resultChart)]));

      drawSplit();
    },
  };
}

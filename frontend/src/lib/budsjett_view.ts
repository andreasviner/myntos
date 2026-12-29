/**
 * Presentation and comparison table builders for `/budsjett/`.
 *
 * Extracted from `src/pages/budsjett.astro` to keep the page script compact and
 * focused on load/save state transitions.
 */

import type { VarianceFigure } from './api';
import type {
  BudgetComparisonResponseV2,
  BudgetKind,
  ScenarioComparisonItem,
} from './api_budsjett_v2';
import {
  formatPercent,
  formatSignedKroner,
  isPositiveDraftRow,
  MONTH_LONG_NB,
  varianceTone,
} from './budsjett';
import { renderChart } from './charts';
import { el, show, tableCell } from './dom';
export { tableCell };
import { kroner } from './format';
import { t } from './i18n';

export function kindLabel(kind: BudgetKind): string {
  if (kind === 'balanse') return t('Balanse', 'Balance sheet');
  if (kind === 'likviditet') return t('Likviditet', 'Cash flow');
  return t('Resultat', 'Income statement');
}

export function sideHeadings(kind: BudgetKind): {
  side1: string;
  side2: string;
  sum1: string;
  sum2: string;
  net: string;
  colYear: string;
} {
  if (kind === 'balanse') {
    return {
      side1: t('Eiendeler (1000–1999)', 'Assets (1000–1999)'),
      side2: t('Egenkapital og gjeld (2000–2999)', 'Equity and liabilities (2000–2999)'),
      sum1: t('Sum eiendeler', 'Total assets'),
      sum2: t('Sum egenkapital og gjeld', 'Total equity and liabilities'),
      net: t('Differanse (eiendeler − EK/gjeld)', 'Difference (assets − equity/liabilities)'),
      colYear: t('Utgående 31.12', 'Closing 31 Dec'),
    };
  }
  if (kind === 'likviditet') {
    return {
      side1: t('Innbetalinger og finansieringstilgang', 'Cash inflows and financing'),
      side2: t('Utbetalinger og kapitalbinding', 'Cash outflows and capital commitments'),
      sum1: t('Sum innbetalinger / tilgang', 'Total inflows'),
      sum2: t('Sum utbetalinger / binding', 'Total outflows'),
      net: t('Netto likviditetsendring', 'Net cash change'),
      colYear: t('Årsbeløp', 'Annual amount'),
    };
  }
  return {
    side1: t('Inntekter', 'Revenue'),
    side2: t('Kostnader', 'Expenses'),
    sum1: t('Sum inntekter', 'Total revenue'),
    sum2: t('Sum kostnader', 'Total expenses'),
    net: t('Resultat', 'Operating result'),
    colYear: t('Årsbeløp', 'Annual amount'),
  };
}

export function varianceClass(fig: VarianceFigure): string {
  const tone = varianceTone(fig);
  if (tone === 'ok') return 'num var-ok';
  if (tone === 'warn') return 'num var-warn';
  return 'num';
}

function buildKpiTile(title: string, ytd: VarianceFigure, full: VarianceFigure): HTMLElement {
  const tile = document.createElement('div');
  tile.className = 'kpi-tile';

  const h3 = document.createElement('h3');
  h3.textContent = title;

  const main = document.createElement('p');
  main.className = 'kpi-main';
  main.textContent = kroner(ytd.regnskap);

  const avvik = document.createElement('p');
  const tone = varianceTone(ytd);
  avvik.className =
    tone === 'ok' ? 'kpi-sub var-ok' : tone === 'warn' ? 'kpi-sub var-warn' : 'kpi-sub';
  avvik.textContent = t(
    `Avvik hittil: ${formatSignedKroner(ytd.avvik_kr)} (${formatPercent(ytd.avvik_prosent)})`,
    `Variance YTD: ${formatSignedKroner(ytd.avvik_kr)} (${formatPercent(ytd.avvik_prosent)})`,
  );

  const sub = document.createElement('p');
  sub.className = 'kpi-sub';
  sub.textContent = t(
    `Budsjett hittil: ${kroner(ytd.budsjett)} · Årsbudsjett: ${kroner(full.budsjett)}`,
    `Budget YTD: ${kroner(ytd.budsjett)} · Annual budget: ${kroner(full.budsjett)}`,
  );

  tile.append(h3, main, avvik, sub);
  return tile;
}

export function buildEditorFooterRow(
  label: string,
  annual: string,
  monthly: string[],
): HTMLTableRowElement {
  const tr = document.createElement('tr');
  const nameTd = document.createElement('td');
  nameTd.textContent = label;
  const yearTd = document.createElement('td');
  yearTd.className = 'num';
  yearTd.textContent = kroner(annual);
  tr.append(nameTd, yearTd);
  for (let m = 0; m < 12; m++) {
    const td = document.createElement('td');
    td.className = 'num';
    td.textContent = kroner(monthly[m] ?? '0.00');
    tr.append(td);
  }
  tr.append(document.createElement('td'));
  return tr;
}

export function renderScenarioComparisonTable(
  scenarier: readonly ScenarioComparisonItem[],
  onOpen: (item: ScenarioComparisonItem) => void,
): void {
  if (scenarier.length < 2) {
    show(el('#scenarios-section'), false);
    return;
  }
  el('#scenarios-rows').replaceChildren(
    ...scenarier.map((s) => {
      const tr = document.createElement('tr');
      const openTd = document.createElement('td');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-ghost btn-small';
      btn.textContent = 'Åpne';
      btn.addEventListener('click', () => onOpen(s));
      openTd.append(btn);

      tr.append(
        tableCell(s.scenario),
        tableCell(kindLabel(s.budget_kind)),
        tableCell(s.dimension_label ?? 'Hele selskapet'),
        tableCell(kroner(s.total_inntekter), 'num'),
        tableCell(kroner(s.total_kostnader), 'num'),
        tableCell(kroner(s.total_resultat), 'num'),
        tableCell(
          formatSignedKroner(s.hittil.resultat.avvik_kr),
          varianceClass(s.hittil.resultat),
        ),
        openTd,
      );
      return tr;
    }),
  );
  show(el('#scenarios-section'), true);
}

export function renderBudgetComparisonView(
  comp: BudgetComparisonResponseV2,
  tomManedSelect: HTMLSelectElement,
  onThroughMonthResolved: (month: number) => void,
): void {
  const heads = sideHeadings(comp.budget_kind);
  onThroughMonthResolved(comp.tom_maned);
  tomManedSelect.value = String(comp.tom_maned);

  const monthName = MONTH_LONG_NB[comp.tom_maned - 1]?.toLowerCase() ?? '';
  const dimPart = comp.dimension_label ? ` · ${comp.dimension_label}` : '';
  el('#comparison-hint').textContent = t(
    `${comp.scenario} (${kindLabel(comp.budget_kind)}${dimPart}) – tall hittil i år gjelder januar til og med ${monthName} ${comp.year}.`,
    `${comp.scenario} (${kindLabel(comp.budget_kind)}${dimPart}) – YTD figures cover January through month ${comp.tom_maned} of ${comp.year}.`,
  );

  el('#kpi-grid').replaceChildren(
    buildKpiTile(heads.side1, comp.hittil.inntekter, comp.ar.inntekter),
    buildKpiTile(heads.side2, comp.hittil.kostnader, comp.ar.kostnader),
    buildKpiTile(heads.net, comp.hittil.resultat, comp.ar.resultat),
  );

  const chartsGrid = el('#charts-grid');
  chartsGrid.replaceChildren(
    ...comp.diagrammer.map((chart) => {
      const box = document.createElement('div');
      box.className = 'budget-chart-card';
      box.append(renderChart(chart));
      return box;
    }),
  );

  const tbody = el<HTMLTableSectionElement>('#variance-rows');
  tbody.replaceChildren();

  const appendVarianceRow = (
    label: string,
    hittil: VarianceFigure,
    ar: VarianceFigure,
    rowClass: string,
  ): void => {
    const tr = document.createElement('tr');
    tr.className = rowClass;
    tr.append(
      tableCell(label),
      tableCell(kroner(hittil.budsjett), 'num'),
      tableCell(kroner(hittil.regnskap), 'num'),
      tableCell(formatSignedKroner(hittil.avvik_kr), varianceClass(hittil)),
      tableCell(formatPercent(hittil.avvik_prosent), varianceClass(hittil)),
      tableCell(kroner(ar.budsjett), 'num'),
      tableCell(kroner(ar.regnskap), 'num'),
    );
    tbody.append(tr);
  };

  const side1Groups = comp.grupper.filter((g) =>
    isPositiveDraftRow(
      { side: g.side as 'inntekt' | 'kostnad' | 'eiendel' | 'gjeld_ek', group_key: g.key },
      comp.budget_kind,
    ),
  );
  const side2Groups = comp.grupper.filter(
    (g) =>
      !isPositiveDraftRow(
        { side: g.side as 'inntekt' | 'kostnad' | 'eiendel' | 'gjeld_ek', group_key: g.key },
        comp.budget_kind,
      ),
  );

  for (const grp of side1Groups) {
    appendVarianceRow(grp.label, grp.hittil, grp.ar, 'group-row');
    for (const acc of grp.kontoer) {
      appendVarianceRow(
        `${acc.account_number} ${acc.description}`,
        acc.hittil,
        acc.ar,
        'account-row',
      );
    }
  }
  appendVarianceRow(heads.sum1, comp.hittil.inntekter, comp.ar.inntekter, 'side-total');

  for (const grp of side2Groups) {
    appendVarianceRow(grp.label, grp.hittil, grp.ar, 'group-row');
    for (const acc of grp.kontoer) {
      appendVarianceRow(
        `${acc.account_number} ${acc.description}`,
        acc.hittil,
        acc.ar,
        'account-row',
      );
    }
  }
  appendVarianceRow(heads.sum2, comp.hittil.kostnader, comp.ar.kostnader, 'side-total');
  appendVarianceRow(heads.net, comp.hittil.resultat, comp.ar.resultat, 'side-total');

  show(el('#comparison-section'), true);
}

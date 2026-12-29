/**
 * Deployment statistics section controller for `/drift/`.
 *
 * Extracted from `pages/drift.astro` to keep the operator console modular.
 * Renders strictly with `textContent` and clears all state on lock.
 */

import {
  getOperatorStats,
  type OperatorCompanyHistoryPoint,
  type OperatorStats,
  type OperatorTierStats,
} from '../../lib/api';
import { renderChart } from '../../lib/charts';
import { createStyledNode as node, el, setStatus, show } from '../../lib/dom';
import {
  activityRows,
  bugReportsResolutionSummary,
  buildCompaniesOverTimeChart,
  cancelingLabel,
  companiesGrowthSummary,
  companiesNote,
  ehfReceivedNote,
  ehfSentNote,
  errorsResolutionSummary,
  formatCount,
  invoicesNote,
  kiAnalysisRows,
  kiWindowRows,
  loginMethodRows,
  loginMethodsMultiNote,
  loginMethodsSummary,
  loginMethodTotalRow,
  moment,
  openBankingRows,
  openBankingSummary,
  paidTiersSummary,
  sharePercent,
  tierCountLabel,
  type CompaniesChartMode,
  type CompaniesChartRange,
} from '../../lib/drift';
import type { DriftKiHost } from '../../lib/drift_ki_controller';
import { t } from '../../lib/i18n';

export interface DriftStatsController {
  load(): void;
  reset(): void;
}

export function createDriftStatsController(host: DriftKiHost): DriftStatsController {
  const statsBody = el('#stats-body');
  const statsStatus = el<HTMLParagraphElement>('#stats-status');
  const companiesChartSlot = el('#stat-companies-chart');
  const companiesChartMode = el<HTMLSelectElement>('#companies-chart-mode');
  const companiesChartRange = el<HTMLSelectElement>('#companies-chart-range');
  const tiersList = el<HTMLUListElement>('#stat-tiers');
  const activityList = el<HTMLDListElement>('#stat-activity');
  const openBankingCard = el('#stat-open-banking-card');
  const openBankingSummaryEl = el('#stat-open-banking-summary');
  const openBankingFactsList = el<HTMLDListElement>('#stat-open-banking-facts');
  const loginMethodsBody = el<HTMLTableSectionElement>('#stat-login-methods');
  const loginMethodsTotal = el<HTMLTableSectionElement>('#stat-login-methods-total');
  const loginMethodsNote = el<HTMLParagraphElement>('#stat-login-note');
  const kiWindowsBody = el<HTMLTableSectionElement>('#stat-ki-windows');
  const kiFactsList = el<HTMLDListElement>('#stat-ki-facts');
  const errorsResolution = el<HTMLParagraphElement>('#errors-resolution');
  const feedbackResolution = el<HTMLParagraphElement>('#feedback-resolution');

  let statsSeq = 0;
  let companyHistory: OperatorCompanyHistoryPoint[] = [];

  function tierRow(tier: OperatorTierStats, totalCompanies: number): HTMLLIElement {
    const row = document.createElement('li');
    const top = node('div', 'tier-top');
    const nameWrap = node('span', 'tier-name-wrap');
    nameWrap.append(node('span', 'tier-name', tier.name));
    const canceling = cancelingLabel(tier.canceling);
    if (canceling !== null) {
      nameWrap.append(node('span', 'tier-canceling', canceling));
    }
    top.append(nameWrap, node('span', 'tier-count', tierCountLabel(tier, totalCompanies)));

    const track = node('div', 'tier-track');
    const fill = node('span', 'tier-fill');
    fill.dataset.tier = tier.code;
    fill.style.width = `${sharePercent(tier.companies, totalCompanies)}%`;
    track.append(fill);

    row.append(top, track);
    return row;
  }

  function renderCompaniesChart(): void {
    const mode = companiesChartMode.value as CompaniesChartMode;
    const range = companiesChartRange.value as CompaniesChartRange;
    const chart = buildCompaniesOverTimeChart(companyHistory, range, mode);
    companiesChartSlot.replaceChildren(renderChart(chart));
  }

  function renderStats(stats: OperatorStats): void {
    el('#stats-when').textContent = t(`Per ${moment(stats.generated_at)}`, `As of ${moment(stats.generated_at)}`);
    el('#stat-companies').textContent = formatCount(stats.companies.active);
    el('#stat-companies-note').textContent = companiesNote(stats.companies);
    el('#stat-invoices').textContent = formatCount(stats.invoices.issued);
    el('#stat-invoices-note').textContent = invoicesNote(stats.invoices);
    el('#stat-ehf-sent').textContent = formatCount(stats.ehf.sent);
    el('#stat-ehf-sent-note').textContent = ehfSentNote(stats.ehf);
    el('#stat-ehf-received').textContent = formatCount(stats.ehf.received);
    el('#stat-ehf-received-note').textContent = ehfReceivedNote(stats.ehf);

    companyHistory = stats.companies_over_time;
    el('#stat-companies-growth').textContent = companiesGrowthSummary(companyHistory);

    el('#stat-paid-summary').textContent = paidTiersSummary(stats.tiers, stats.companies.active);
    tiersList.replaceChildren(...stats.tiers.map((tier) => tierRow(tier, stats.companies.active)));

    activityList.replaceChildren(
      ...activityRows(stats.activity).map((fact) => {
        const pair = node('div', 'fact-row');
        pair.append(node('dt', '', fact.label), node('dd', '', fact.value));
        return pair;
      }),
    );

    if (stats.open_banking !== undefined) {
      openBankingSummaryEl.textContent = openBankingSummary(stats.open_banking);
      openBankingFactsList.replaceChildren(
        ...openBankingRows(stats.open_banking).map((fact) => {
          const pair = node('div', 'fact-row');
          pair.append(node('dt', '', fact.label), node('dd', '', fact.value));
          return pair;
        }),
      );
      show(openBankingCard, true);
    } else {
      openBankingFactsList.replaceChildren();
      show(openBankingCard, false);
    }

    const lm = stats.login_methods;
    el('#stat-login-summary').textContent = loginMethodsSummary(lm);
    loginMethodsBody.replaceChildren(
      ...loginMethodRows(lm).map((row) => {
        const tr = document.createElement('tr');
        tr.append(
          node('td', '', row.name),
          node('td', 'num', row.confirmed),
          node('td', 'num', row.unconfirmed),
          node('td', 'num', row.total),
          node('td', 'num', row.confirmedRate),
        );
        return tr;
      }),
    );
    const totalRow = loginMethodTotalRow(lm);
    const totalTr = document.createElement('tr');
    totalTr.append(
      node('td', '', totalRow.name),
      node('td', 'num', totalRow.confirmed),
      node('td', 'num', totalRow.unconfirmed),
      node('td', 'num', totalRow.total),
      node('td', 'num', totalRow.confirmedRate),
    );
    loginMethodsTotal.replaceChildren(totalTr);
    const multiNote = loginMethodsMultiNote(lm);
    loginMethodsNote.textContent = multiNote ?? '';
    show(loginMethodsNote, multiNote !== null);

    const ki = stats.ki_analyse;
    el('#stat-ki-summary').textContent = t(
      `${formatCount(ki.last_30d.total)} siste 30 dager`,
      `${formatCount(ki.last_30d.total)} last 30 days`,
    );
    kiWindowsBody.replaceChildren(
      ...kiWindowRows(ki).map((win) => {
        const tr = document.createElement('tr');
        tr.append(
          node('td', '', win.period),
          node('td', 'num', win.total),
          node('td', '', win.kinds),
          node('td', '', win.statuses),
        );
        return tr;
      }),
    );
    kiFactsList.replaceChildren(
      ...kiAnalysisRows(ki).map((fact) => {
        const pair = node('div', 'fact-row');
        pair.append(node('dt', '', fact.label), node('dd', '', fact.value));
        return pair;
      }),
    );
    const errResNote = errorsResolutionSummary(stats.resolution);
    errorsResolution.textContent = errResNote ?? '';
    show(errorsResolution, errResNote !== null);
    const bugResNote = bugReportsResolutionSummary(stats.resolution);
    feedbackResolution.textContent = bugResNote ?? '';
    show(feedbackResolution, bugResNote !== null);

    show(statsBody, true);
    renderCompaniesChart();
  }

  companiesChartMode.addEventListener('change', () => renderCompaniesChart());
  companiesChartRange.addEventListener('change', () => renderCompaniesChart());

  function load(): void {
    const key = host.getKey();
    if (key === null) return;
    const seq = ++statsSeq;
    void getOperatorStats(key)
      .then((stats) => {
        if (seq !== statsSeq || host.getKey() === null) return;
        setStatus(statsStatus, '');
        renderStats(stats);
      })
      .catch((error: unknown) => {
        if (seq !== statsSeq || host.getKey() === null) return;
        host.failed(statsStatus, error, t('Fikk ikke hentet statistikken.', 'Could not load statistics.'));
      });
  }

  function reset(): void {
    statsSeq += 1;
    companyHistory = [];
    el('#stats-when').textContent = '';
    el('#stat-companies').textContent = '';
    el('#stat-companies-note').textContent = '';
    el('#stat-invoices').textContent = '';
    el('#stat-invoices-note').textContent = '';
    el('#stat-ehf-sent').textContent = '';
    el('#stat-ehf-sent-note').textContent = '';
    el('#stat-ehf-received').textContent = '';
    el('#stat-ehf-received-note').textContent = '';
    el('#stat-companies-growth').textContent = '';
    el('#stat-paid-summary').textContent = '';
    el('#stat-login-summary').textContent = '';
    el('#stat-ki-summary').textContent = '';
    companiesChartSlot.replaceChildren();
    tiersList.replaceChildren();
    activityList.replaceChildren();
    openBankingSummaryEl.textContent = '';
    openBankingFactsList.replaceChildren();
    show(openBankingCard, false);
    loginMethodsBody.replaceChildren();
    loginMethodsTotal.replaceChildren();
    loginMethodsNote.textContent = '';
    show(loginMethodsNote, false);
    kiWindowsBody.replaceChildren();
    kiFactsList.replaceChildren();
    setStatus(statsStatus, '');
    errorsResolution.textContent = '';
    show(errorsResolution, false);
    feedbackResolution.textContent = '';
    show(feedbackResolution, false);
    show(statsBody, false);
  }

  return { load, reset };
}

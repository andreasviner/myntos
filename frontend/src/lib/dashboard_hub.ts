/**
 * DOM controller for the adaptive two-column overview hub (`#overview-hub`).
 *
 * Coordinates asynchronous arrivals of summary, deadlines, cash forecast, and
 * open-banking overview without flashing between booked and live bank modes.
 */

import type { CashForecast, Company, Frister, Summary } from './api';
import type { OpenBankingOverviewResponse } from './api_bank_payments';
import {
  buildHubActionQueue,
  buildHubBankModel,
  shouldShowDashboardHub,
  type HubBankMetric,
  type HubLink,
} from './dashboard_hub_data';
import { el, setStatus, show } from './dom';
import { safeInternalPath } from './links';

const SVG_NS = 'http://www.w3.org/2000/svg';

function createArrowIcon(): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', 'dash-hub-arrow');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.75');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const shaft = document.createElementNS(SVG_NS, 'path');
  shaft.setAttribute('d', 'M3 8h9.5');
  const head = document.createElementNS(SVG_NS, 'path');
  head.setAttribute('d', 'M8.75 4.25 12.5 8l-3.75 3.75');
  svg.append(shaft, head);
  return svg;
}

function renderFooterLinks(container: HTMLElement, links: readonly HubLink[]): void {
  if (links.length === 0) {
    container.replaceChildren();
    show(container, false);
    return;
  }
  container.replaceChildren(
    ...links.map((item) => {
      const a = document.createElement('a');
      a.href = safeInternalPath(item.href) ?? '/';
      a.textContent = item.label;
      return a;
    }),
  );
  show(container, true);
}

function buildMetricCell(metric: HubBankMetric): HTMLElement {
  const group = document.createElement('div');
  group.className = 'dash-hub-metric';
  if (metric.tone !== 'neutral') group.dataset.tone = metric.tone;

  const dt = document.createElement('dt');
  dt.textContent = metric.label;

  const dd = document.createElement('dd');
  dd.className = 'dash-hub-metric-val';
  if (metric.href !== undefined) {
    const link = document.createElement('a');
    link.href = safeInternalPath(metric.href) ?? '/';
    link.textContent = metric.value;
    dd.append(link);
  } else {
    dd.textContent = metric.value;
  }

  group.append(dt, dd);
  if (metric.note !== null) {
    const sub = document.createElement('dd');
    sub.className = 'dash-hub-metric-note';
    sub.textContent = metric.note;
    group.append(sub);
  }
  return group;
}

export interface DashboardHubController {
  reset: (company: Company | null) => void;
  setSummary: (summary: Summary | null) => void;
  setForecast: (forecast: CashForecast | null) => void;
  setFrister: (frister: Frister | null) => void;
  setPsd2: (psd2: OpenBankingOverviewResponse | null) => void;
  setFirstRunVisible: (visible: boolean) => void;
  clearOnError: () => void;
}

export function createDashboardHub(): DashboardHubController {
  let company: Company | null = null;
  let summary: Summary | null = null;
  let forecast: CashForecast | null = null;
  let frister: Frister | null = null;
  let psd2: OpenBankingOverviewResponse | null = null;
  let psd2Settled = false;
  let firstRunVisible = false;

  function render(): void {
    const host = el<HTMLElement>('#overview-hub');
    if (company === null) {
      show(host, false);
      return;
    }

    const visible = shouldShowDashboardHub({ firstRunVisible, company, psd2 });
    show(host, visible);
    if (!visible) return;

    // Wait until summary and the PSD2 check have both settled (unless live bank
    // accounts already arrived) so the right card never flickers between modes.
    const hasLiveAccounts = psd2 !== null && psd2.connected_accounts.length > 0;
    if (summary === null && !hasLiveAccounts) return;
    if (!psd2Settled && !hasLiveAccounts) return;

    const input = { company, summary, forecast, frister, psd2 };
    renderActions(input);
    renderBank(input);
  }

  function renderActions(input: {
    company: Company;
    summary: Summary | null;
    forecast: CashForecast | null;
    frister: Frister | null;
    psd2: OpenBankingOverviewResponse | null;
  }): void {
    const queue = buildHubActionQueue(input);

    const badge = el<HTMLElement>('#hub-actions-badge');
    badge.textContent = queue.badgeText;
    badge.dataset.tone = queue.badgeTone;
    show(badge, true);

    const list = el<HTMLUListElement>('#hub-actions-list');
    const emptyBox = el<HTMLElement>('#hub-actions-empty');
    renderFooterLinks(el('#hub-actions-footer'), queue.footerLinks);

    if (queue.items.length === 0) {
      list.replaceChildren();
      show(list, false);
      el('#hub-actions-empty-title').textContent = queue.emptyTitle;
      el('#hub-actions-empty-hint').textContent = queue.emptyHint;
      show(emptyBox, true);
      return;
    }

    show(emptyBox, false);
    list.replaceChildren(
      ...queue.items.map((item) => {
        const li = document.createElement('li');
        const link = document.createElement('a');
        link.className = 'dash-action-row';
        link.href = safeInternalPath(item.href) ?? '/';
        if (item.tone !== 'neutral') link.dataset.tone = item.tone;

        const copy = document.createElement('span');
        copy.className = 'dash-action-copy';

        const title = document.createElement('span');
        title.className = 'dash-action-title';
        title.textContent = item.label;
        copy.append(title);

        if (item.meta !== null) {
          const meta = document.createElement('span');
          meta.className = 'dash-action-meta';
          meta.textContent = item.meta;
          copy.append(meta);
        }

        const right = document.createElement('span');
        right.className = 'dash-action-right';
        if (item.value !== null) {
          const val = document.createElement('span');
          val.className = 'dash-action-value';
          val.textContent = item.value;
          right.append(val);
        }
        right.append(createArrowIcon());

        link.append(copy, right);
        li.append(link);
        return li;
      }),
    );
    show(list, true);
  }

  function renderBank(input: {
    company: Company;
    summary: Summary | null;
    forecast: CashForecast | null;
    frister: Frister | null;
    psd2: OpenBankingOverviewResponse | null;
  }): void {
    const model = buildHubBankModel(input);
    const card = el<HTMLElement>('#hub-bank-card');
    card.dataset.mode = model.mode;

    el('#hub-bank-heading').textContent = model.title;
    const summaryEl = el<HTMLParagraphElement>('#hub-bank-summary');
    summaryEl.textContent = model.subtitle;
    show(summaryEl, model.subtitle !== '');

    const syncBtn = el<HTMLButtonElement>('#psd2-sync-btn');
    show(syncBtn, model.showSyncButton);

    const headerLink = el<HTMLAnchorElement>('#hub-bank-link');
    headerLink.textContent = model.headerLink.label;
    headerLink.href = safeInternalPath(model.headerLink.href) ?? '/';
    show(headerLink, true);

    const accountsList = el<HTMLUListElement>('#hub-accounts-list');
    if (model.accounts.length > 0) {
      accountsList.replaceChildren(
        ...model.accounts.map((acct) => {
          const li = document.createElement('li');

          const idWrap = document.createElement('div');
          idWrap.className = 'dash-acct-id';
          const nameEl = document.createElement('span');
          nameEl.className = 'dash-acct-name';
          nameEl.textContent = acct.name;
          const metaEl = document.createElement('span');
          metaEl.className = 'dash-acct-meta';
          metaEl.textContent = acct.meta;
          idWrap.append(nameEl, metaEl);

          const balWrap = document.createElement('div');
          balWrap.className = 'dash-acct-bal';
          const primaryEl = document.createElement('span');
          primaryEl.className = 'dash-acct-primary';
          primaryEl.textContent = acct.primaryBalance;
          balWrap.append(primaryEl);
          if (acct.secondaryBalance !== null) {
            const secondaryEl = document.createElement('span');
            secondaryEl.className = 'dash-acct-secondary';
            secondaryEl.textContent = acct.secondaryBalance;
            balWrap.append(secondaryEl);
          }

          li.append(idWrap, balWrap);
          return li;
        }),
      );
      show(accountsList, true);
    } else {
      accountsList.replaceChildren();
      show(accountsList, false);
    }

    const metricsEl = el<HTMLDListElement>('#hub-bank-metrics');
    if (model.metrics.length > 0) {
      metricsEl.replaceChildren(...model.metrics.map(buildMetricCell));
      show(metricsEl, true);
    } else {
      metricsEl.replaceChildren();
      show(metricsEl, false);
    }

    renderFooterLinks(el('#hub-bank-footer'), model.footerLinks);
  }

  return {
    reset(nextCompany: Company | null): void {
      company = nextCompany;
      summary = null;
      forecast = null;
      frister = null;
      psd2 = null;
      psd2Settled = false;
      firstRunVisible = false;
      setStatus(el<HTMLParagraphElement>('#psd2-live-status'), '');
      show(el('#psd2-sync-btn'), false);
      show(el('#hub-actions-badge'), false);
      show(el('#hub-actions-empty'), false);
      show(el('#hub-actions-footer'), false);
      show(el('#hub-bank-metrics'), false);
      show(el('#hub-bank-footer'), false);
      show(el('#overview-hub'), nextCompany !== null);
    },
    setSummary(nextSummary: Summary | null): void {
      summary = nextSummary;
      render();
    },
    setForecast(nextForecast: CashForecast | null): void {
      forecast = nextForecast;
      render();
    },
    setFrister(nextFrister: Frister | null): void {
      frister = nextFrister;
      render();
    },
    setPsd2(nextPsd2: OpenBankingOverviewResponse | null): void {
      psd2 = nextPsd2;
      psd2Settled = true;
      render();
    },
    setFirstRunVisible(visible: boolean): void {
      firstRunVisible = visible;
      render();
    },
    clearOnError(): void {
      company = null;
      show(el('#overview-hub'), false);
    },
  };
}

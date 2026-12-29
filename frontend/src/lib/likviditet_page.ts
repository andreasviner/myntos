/** Page controller and DOM renderers for `/likviditet/`. */

import {
  API_BASE_URL,
  ApiError,
  cashForecastCsvUrl,
  getCashForecast,
  requestBlob,
  type CashForecast,
  type CashForecastCategory,
  type CashForecastEvent,
  type Company,
} from './api';
import { createRequestSequence, runLatest } from './async_guards';
import { localIsoDate } from './betalinger_dates';
import { renderChart } from './charts';
import { currentCompany, loadCompanies } from './company';
import { el, setStatus, show, triggerBlobDownload } from './dom';
import { companyOrgnrLabel, isoDate, kroner } from './format';
import { t } from './i18n';
import {
  HORIZON_OPTIONS,
  buildBalanceLineChart,
  buildCashFlowBarChart,
  cashForecastCsvFilename,
  cashForecastCsvPath,
  categoryTone,
  filterEventsByCategory,
  formatOre,
  formatSignedKroner,
  isNegativeAmount,
  isPositiveAmount,
  parseOre,
  sourceRouteLabel,
  type ForecastGranularity,
  type HorizonOption,
} from './likviditet';
import { loadSession, redirectToLogin, safeNext, setActiveCompany } from './session';

/**
 * Pick the most recent timestamp or calendar date across connected accounts
 * and format it in local calendar time so balances synced after midnight in
 * Norway never display yesterday's UTC date.
 */
export function formatLatestBankTimestamp(
  timestamps: ReadonlyArray<string | null | undefined>,
): string | null {
  let latestRaw: string | null = null;
  let latestMs = Number.NEGATIVE_INFINITY;
  for (const raw of timestamps) {
    if (!raw) continue;
    const trimmed = raw.trim();
    if (!trimmed) continue;
    const parsedMs = /^\d{4}-\d{2}-\d{2}$/.test(trimmed)
      ? Date.parse(`${trimmed}T00:00:00`)
      : Date.parse(trimmed);
    const sortMs = Number.isNaN(parsedMs) ? Number.NEGATIVE_INFINITY : parsedMs;
    if (latestRaw === null || sortMs > latestMs || (sortMs === latestMs && trimmed > latestRaw)) {
      latestRaw = trimmed;
      latestMs = sortMs;
    }
  }
  if (latestRaw === null) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(latestRaw)) {
    return isoDate(latestRaw);
  }
  const dt = new Date(latestRaw);
  if (!Number.isNaN(dt.getTime())) {
    return isoDate(localIsoDate(dt));
  }
  return isoDate(latestRaw);
}

export function renderLiveBankPanel(forecast: CashForecast): void {
  const panel = el<HTMLElement>('#psd2-live-panel');
  const liveAccounts = forecast.live_bank_accounts ?? [];
  if (liveAccounts.length === 0) {
    show(panel, false);
    return;
  }

  // The day the balance is true for comes first; a sync can be newer than the balance.
  const latestFormatted = formatLatestBankTimestamp(
    liveAccounts.map((a) => a.balance_date ?? a.last_synced_at),
  );
  const countLabel =
    liveAccounts.length === 1
      ? '1 tilkoblet bankkonto'
      : `${liveAccounts.length} tilkoblede bankkontoer`;
  el('#psd2-live-sub').textContent =
    latestFormatted !== null ? `${countLabel} · Oppdatert ${latestFormatted}` : countLabel;

  el('#psd2-booked').textContent =
    forecast.live_booked_total !== null && forecast.live_booked_total !== undefined
      ? kroner(forecast.live_booked_total)
      : '–';
  el('#psd2-available').textContent =
    forecast.live_available_total !== null && forecast.live_available_total !== undefined
      ? kroner(forecast.live_available_total)
      : '–';

  const diffEl = el('#psd2-diff');
  const diff = forecast.gl_vs_live_bank_diff ?? null;
  const hasNotableDiff = diff !== null && parseOre(diff) !== 0n;
  diffEl.textContent = diff !== null ? formatSignedKroner(diff) : '–';
  diffEl.classList.toggle('is-warn', hasNotableDiff);
  show(el('#psd2-reconcile-link'), hasNotableDiff);

  // PSD2 accounts are managed in one place, direct bank connections in another.
  const hasPsd2 = liveAccounts.some((a) => a.connected_account_id !== null);
  const link = el<HTMLAnchorElement>('#psd2-live-link');
  link.href = hasPsd2 ? '/organisasjon/#bankintegrasjon' : '/organisasjon/#tilkoblinger';
  link.textContent = hasPsd2 ? 'Bankintegrasjon →' : 'Administrer tilkoblinger →';

  const pendingCount = forecast.pending_psd2_payments_count ?? 0;
  show(el('#psd2-pending-metric'), hasPsd2 || pendingCount > 0);
  const pendingTotal = forecast.pending_psd2_payments_total ?? '0.00';
  el('#psd2-pending').textContent =
    pendingCount > 0 ? `${pendingCount} (${kroner(pendingTotal)})` : 'Ingen';

  show(panel, true);
}

export function renderWarnings(forecast: CashForecast): void {
  const card = el<HTMLElement>('#warnings-card');
  const list = el<HTMLUListElement>('#warnings-list');
  const title = el<HTMLHeadingElement>('#warnings-title');
  if (forecast.warnings.length === 0) {
    show(card, false);
    return;
  }
  card.dataset.tone = forecast.goes_negative ? 'danger' : 'warn';
  title.textContent = forecast.goes_negative
    ? 'Varsel: forventet banksaldo går i minus'
    : 'Merknader til likviditeten';
  list.replaceChildren(
    ...forecast.warnings.map((msg) => {
      const li = document.createElement('li');
      li.textContent = msg;
      return li;
    }),
  );
  show(card, true);
}

function buildKpiTile(
  title: string,
  mainText: string,
  subText: string,
  options: { mainClass?: string; tone?: 'danger' } = {},
): HTMLElement {
  const tile = document.createElement('div');
  tile.className = 'kpi-tile';
  if (options.tone !== undefined) tile.dataset.tone = options.tone;

  const h2 = document.createElement('h2');
  h2.textContent = title;

  const main = document.createElement('p');
  main.className = options.mainClass ? `kpi-main ${options.mainClass}` : 'kpi-main';
  main.textContent = mainText;

  const sub = document.createElement('p');
  sub.className = 'kpi-sub';
  sub.textContent = subText;

  tile.append(h2, main, sub);
  return tile;
}

export function renderKpis(forecast: CashForecast): void {
  const grid = el('#kpi-grid');
  const glAccountsNote =
    forecast.cash_accounts.length > 0
      ? forecast.cash_accounts
          .map((a) => `${a.account_number}: ${kroner(a.balance)}`)
          .join(' · ')
      : `Per ${isoDate(forecast.as_of)}`;
  const accountsNote =
    forecast.opening_balance_source === 'live_bank'
      ? `Saldo fra banken · Hovedbok: ${kroner(forecast.gl_opening_balance ?? forecast.opening_balance)}`
      : glAccountsNote;

  const endingClass = isNegativeAmount(forecast.ending_balance)
    ? 'is-negative'
    : isPositiveAmount(forecast.ending_balance)
      ? 'is-positive'
      : '';

  const lowestClass = forecast.goes_negative ? 'is-negative' : '';

  grid.replaceChildren(
    buildKpiTile('Nåværende banksaldo', kroner(forecast.opening_balance), accountsNote, {
      mainClass: isNegativeAmount(forecast.opening_balance) ? 'is-negative' : undefined,
    }),
    buildKpiTile(
      'Forventet sluttsaldo',
      kroner(forecast.ending_balance),
      `Per ${isoDate(forecast.horizon_end)} (netto ${formatSignedKroner(forecast.net_change)})`,
      { mainClass: endingClass || undefined },
    ),
    buildKpiTile(
      'Laveste saldo',
      kroner(forecast.lowest_balance),
      `Forventet ${isoDate(forecast.lowest_balance_date)}`,
      {
        mainClass: lowestClass || undefined,
        tone: forecast.goes_negative ? 'danger' : undefined,
      },
    ),
    buildKpiTile(
      'Inn / ut i perioden',
      `${formatSignedKroner(forecast.total_inflows)}`,
      `Ut: ${kroner(forecast.total_outflows)} · ${forecast.events.length} ${forecast.events.length === 1 ? 'bevegelse' : 'bevegelser'}`,
    ),
  );
}

function buildEventRow(ev: CashForecastEvent, runningBalance: string | null): HTMLTableRowElement {
  const tr = document.createElement('tr');

  const dateTd = document.createElement('td');
  dateTd.className = 'ev-date';
  dateTd.textContent = isoDate(ev.event_date);

  const catTd = document.createElement('td');
  const badge = document.createElement('span');
  badge.className = 'cat-badge';
  badge.dataset.tone = categoryTone(ev.category, ev.amount);
  badge.textContent = ev.category_label;
  catTd.append(badge);

  const descTd = document.createElement('td');
  const descWrap = document.createElement('div');
  descWrap.className = 'ev-desc';

  const titleLine = document.createElement('span');
  titleLine.textContent = ev.description;
  const tag = document.createElement('span');
  tag.className = 'proj-tag';
  tag.textContent = ev.is_projected ? 'Beregnet' : 'Bokført';
  titleLine.append(tag);
  descWrap.append(titleLine);

  const subParts: string[] = [];
  if (ev.counterparty !== null && ev.counterparty !== '') subParts.push(ev.counterparty);
  if (ev.currency_note !== null && ev.currency_note !== '') subParts.push(ev.currency_note);
  if (subParts.length > 0) {
    const sub = document.createElement('span');
    sub.className = 'ev-sub';
    sub.textContent = subParts.join(' · ');
    descWrap.append(sub);
  }
  descTd.append(descWrap);

  const amountTd = document.createElement('td');
  amountTd.className = `num ${isNegativeAmount(ev.amount) ? 'amount-out' : 'amount-in'}`;
  amountTd.textContent = formatSignedKroner(ev.amount);

  const linkTd = document.createElement('td');
  const link = document.createElement('a');
  link.className = 'source-link';
  link.href = safeNext(ev.source_route);
  link.textContent = `${sourceRouteLabel(ev.source_route)} →`;
  linkTd.append(link);

  if (runningBalance !== null) {
    const balTd = document.createElement('td');
    balTd.className = `num ${isNegativeAmount(runningBalance) ? 'amount-out' : ''}`;
    balTd.textContent = kroner(runningBalance);
    tr.append(dateTd, catTd, descTd, amountTd, balTd, linkTd);
  } else {
    tr.append(dateTd, catTd, descTd, amountTd, linkTd);
  }
  return tr;
}

export function mountLikviditetPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const loading = el<HTMLDivElement>('#loading');
  const forecastBody = el<HTMLDivElement>('#forecast-body');
  const exportCsv = el<HTMLButtonElement>('#export-csv');
  const toggleFaste = el<HTMLInputElement>('#toggle-faste');
  const toggleLonn = el<HTMLInputElement>('#toggle-lonn');
  const toggleMva = el<HTMLInputElement>('#toggle-mva');
  const toggleLiveBank = el<HTMLInputElement>('#toggle-live-bank');
  const categoryFilter = el<HTMLSelectElement>('#category-filter');

  let company: Company | null = null;
  let currentForecast: CashForecast | null = null;
  let selectedDays: HorizonOption = 90;
  let selectedGranularity: ForecastGranularity = 'uke';
  let selectedCategory: CashForecastCategory | 'alle' = 'alle';
  let isDownloadingCsv = false;

  function currentOptions() {
    return {
      dager: selectedDays,
      inkluder_faste: toggleFaste.checked,
      inkluder_lonn: toggleLonn.checked,
      inkluder_mva: toggleMva.checked,
      bruk_banksaldo: toggleLiveBank.checked,
    };
  }

  async function handleCsvDownload(): Promise<void> {
    if (company === null || isDownloadingCsv) return;
    const activeCompany = company;
    isDownloadingCsv = true;
    setStatus(pageStatus, '');
    exportCsv.disabled = true;
    exportCsv.textContent = t('Laster ned …', 'Downloading …');
    try {
      const path = cashForecastCsvPath(
        cashForecastCsvUrl(activeCompany.id, currentOptions()),
        API_BASE_URL,
      );
      const blob = await requestBlob(path);
      triggerBlobDownload(blob, cashForecastCsvFilename(activeCompany, currentForecast?.as_of));
    } catch (error: unknown) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t(
              'Vi fikk ikke lastet ned CSV-filen akkurat nå.',
              'Could not download the CSV file right now.',
            ),
      );
    } finally {
      isDownloadingCsv = false;
      exportCsv.disabled = false;
      exportCsv.textContent = t('Last ned CSV', 'Download CSV');
    }
  }

  function renderCharts(forecast: CashForecast): void {
    const grid = el('#charts-grid');
    const balanceCard = document.createElement('div');
    balanceCard.className = 'forecast-chart-card';
    balanceCard.append(renderChart(buildBalanceLineChart(forecast, selectedGranularity)));

    const flowCard = document.createElement('div');
    flowCard.className = 'forecast-chart-card';
    flowCard.append(renderChart(buildCashFlowBarChart(forecast, selectedGranularity)));

    grid.replaceChildren(balanceCard, flowCard);
  }

  function renderOverdue(forecast: CashForecast): void {
    const section = el<HTMLDetailsElement>('#overdue-section');
    if (forecast.overdue_items.length === 0) {
      show(section, false);
      return;
    }

    el('#overdue-summary-title').textContent = `Forfalte poster (${forecast.overdue_items.length})`;

    const parts: string[] = [];
    if (isPositiveAmount(forecast.overdue_receivables_total)) {
      parts.push(`Inn til gode: ${kroner(forecast.overdue_receivables_total)}`);
    }
    if (isPositiveAmount(forecast.overdue_payables_total)) {
      parts.push(`Ut å betale: ${kroner(forecast.overdue_payables_total)}`);
    }
    el('#overdue-summary-totals').textContent = parts.join(' · ');

    el('#overdue-rows').replaceChildren(
      ...forecast.overdue_items.map((ev) => buildEventRow(ev, null)),
    );
    show(section, true);
  }

  function renderEvents(forecast: CashForecast): void {
    const filtered = filterEventsByCategory(forecast.events, selectedCategory);
    const showRunning = selectedCategory === 'alle';
    show(el('#running-col-head'), showRunning);

    el('#events-hint').textContent =
      filtered.length === forecast.events.length
        ? `${filtered.length} forventede ${filtered.length === 1 ? 'bevegelse' : 'bevegelser'} mellom ${isoDate(forecast.as_of)} og ${isoDate(forecast.horizon_end)}.`
        : `Viser ${filtered.length} av ${forecast.events.length} bevegelser for valgt kategori.`;

    show(el('#events-empty'), filtered.length === 0);
    show(el('#events-table-wrap'), filtered.length > 0);

    let runningOre = parseOre(forecast.opening_balance);
    el('#events-rows').replaceChildren(
      ...filtered.map((ev) => {
        if (showRunning) {
          runningOre += parseOre(ev.amount);
          return buildEventRow(ev, formatOre(runningOre));
        }
        return buildEventRow(ev, null);
      }),
    );
  }

  function renderForecast(forecast: CashForecast): void {
    currentForecast = forecast;
    el('#period-meta').textContent =
      `Periode: ${isoDate(forecast.as_of)} til ${isoDate(forecast.horizon_end)} (${forecast.horizon_days} dager).`;
    renderLiveBankPanel(forecast);
    renderWarnings(forecast);
    renderKpis(forecast);
    renderCharts(forecast);
    renderOverdue(forecast);
    renderEvents(forecast);
    show(el('#head-actions'), true);
    show(forecastBody, true);
  }

  const forecastSeq = createRequestSequence();

  async function refreshForecast(): Promise<void> {
    if (company === null) return;
    const activeCompany = company;
    setStatus(pageStatus, '');
    await runLatest(
      forecastSeq,
      () => getCashForecast(activeCompany.id, currentOptions()),
      renderForecast,
      (error) =>
        setStatus(
          pageStatus,
          error instanceof ApiError
            ? error.message
            : 'Vi fikk ikke beregnet likviditetsprognosen akkurat nå.',
        ),
    );
  }

  exportCsv.addEventListener('click', () => {
    void handleCsvDownload();
  });

  // Horisontknapper (30 / 60 / 90 / 180 dager)
  for (const btn of document.querySelectorAll<HTMLButtonElement>('#horizon-buttons [data-days]')) {
    btn.addEventListener('click', () => {
      const parsed = Number(btn.dataset.days);
      if (!(HORIZON_OPTIONS as readonly number[]).includes(parsed)) return;
      const days = parsed as HorizonOption;
      if (days === selectedDays) return;
      selectedDays = days;
      for (const other of document.querySelectorAll<HTMLButtonElement>(
        '#horizon-buttons [data-days]',
      )) {
        const isActive = Number(other.dataset.days) === selectedDays;
        other.classList.toggle('active', isActive);
        other.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      }
      void refreshForecast();
    });
  }

  // Avkrysningsbokser for kilder
  for (const box of [toggleFaste, toggleLonn, toggleMva, toggleLiveBank]) {
    box.addEventListener('change', () => {
      void refreshForecast();
    });
  }

  // Tidsoppløsning for diagrammer (uke / måned)
  for (const btn of document.querySelectorAll<HTMLButtonElement>(
    '#granularity-buttons [data-granularity]',
  )) {
    btn.addEventListener('click', () => {
      const gran = btn.dataset.granularity as ForecastGranularity;
      if (gran === selectedGranularity) return;
      selectedGranularity = gran;
      for (const other of document.querySelectorAll<HTMLButtonElement>(
        '#granularity-buttons [data-granularity]',
      )) {
        const isActive = other.dataset.granularity === selectedGranularity;
        other.classList.toggle('active', isActive);
        other.setAttribute('aria-pressed', isActive ? 'true' : 'false');
      }
      if (currentForecast !== null) renderCharts(currentForecast);
    });
  }

  categoryFilter.addEventListener('change', () => {
    selectedCategory = categoryFilter.value as CashForecastCategory | 'alle';
    if (currentForecast !== null) renderEvents(currentForecast);
  });

  async function init(): Promise<void> {
    try {
      const session = await loadSession();
      if (session === null) {
        redirectToLogin();
        return;
      }
      const companies = await loadCompanies();
      const found = currentCompany(companies);
      if (found === undefined) {
        setStatus(pageStatus, 'Du må sette opp et selskap før du kan se likviditetsprognosen.');
        return;
      }
      company = found;
      setActiveCompany(company);
      el('#orgnr').textContent = companyOrgnrLabel(company.orgnr);
      await refreshForecast();
    } catch (error: unknown) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      setStatus(
        pageStatus,
        error instanceof ApiError ? error.message : 'Vi fikk ikke lastet siden.',
      );
    } finally {
      loading.hidden = true;
    }
  }

  void init();
}

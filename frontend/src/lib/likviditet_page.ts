/** The parts of /likviditet/ above the charts: bank balance, warnings and key figures. */

import type { CashForecast } from './api';
import { el, show } from './dom';
import { isoDate, kroner } from './format';
import { formatSignedKroner, isNegativeAmount, isPositiveAmount, parseOre } from './likviditet';

export function renderLiveBankPanel(forecast: CashForecast): void {
  const panel = el<HTMLElement>('#psd2-live-panel');
  const liveAccounts = forecast.live_bank_accounts ?? [];
  if (liveAccounts.length === 0) {
    show(panel, false);
    return;
  }

  // The day the balance is true for comes first; a sync can be newer than the balance.
  const latestTs =
    liveAccounts
      .map((a) => a.balance_date ?? a.last_synced_at)
      .filter((ts): ts is string => ts !== null && ts !== '')
      .sort()
      .at(-1) ?? null;
  const countLabel =
    liveAccounts.length === 1
      ? '1 tilkoblet bankkonto'
      : `${liveAccounts.length} tilkoblede bankkontoer`;
  el('#psd2-live-sub').textContent =
    latestTs !== null ? `${countLabel} · Oppdatert ${isoDate(latestTs)}` : countLabel;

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
    pendingCount > 0
      ? `${pendingCount} (${kroner(pendingTotal)})`
      : 'Ingen';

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

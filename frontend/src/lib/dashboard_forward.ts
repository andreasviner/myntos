/**
 * Forward-looking overview cards for `/`: upcoming statutory deadlines and
 * 90-day liquidity forecast tile.
 */

import type { CashForecast, Frister } from './api';
import { el, show } from './dom';
import { isoDate, kroner } from './format';
import { distance, nextUp, placeFor, shiftText } from './frister';
import { formatSignedKroner, isNegativeAmount, summariseForecastStatus } from './likviditet';
import { safeInternalPath } from './links';

const DEADLINE_LIMIT = 3;

function createDeadlineArrow(): SVGSVGElement {
  const svgNs = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNs, 'svg');
  svg.setAttribute('class', 'deadline-arrow');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.75');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const shaft = document.createElementNS(svgNs, 'path');
  shaft.setAttribute('d', 'M3 8h9.5');
  const head = document.createElementNS(svgNs, 'path');
  head.setAttribute('d', 'M8.75 4.25 12.5 8l-3.75 3.75');
  svg.append(shaft, head);
  return svg;
}

export function renderDeadlines(found: Frister): void {
  const rows = nextUp(found.frister, DEADLINE_LIMIT).map((frist) => {
    const item = document.createElement('li');
    const when = document.createElement('span');
    when.className = 'deadline-when';
    when.textContent = isoDate(frist.deadline);
    const label = document.createElement('span');
    label.className = 'deadline-label';
    label.append(frist.label);
    const shift = shiftText(frist);
    if (shift !== null) {
      const detail = document.createElement('span');
      detail.className = 'deadline-shift';
      detail.textContent = shift;
      label.append(detail);
    }
    const afterWrap = document.createElement('span');
    afterWrap.className = 'deadline-after';
    const after = document.createElement('span');
    if (frist.is_overdue) {
      after.className = 'badge';
      after.dataset.tone = 'over';
      after.textContent = 'Over fristen';
    } else {
      after.className = 'deadline-distance';
      after.textContent = distance(frist.deadline, found.today);
    }
    afterWrap.append(after);

    const place = placeFor(frist);
    const safeHref = place !== null ? safeInternalPath(place.href) : null;
    if (place !== null && safeHref !== null) {
      afterWrap.append(createDeadlineArrow());
      const link = document.createElement('a');
      link.className = 'deadline-link';
      link.href = safeHref;
      link.title = place.text;
      link.append(when, label, afterWrap);
      item.append(link);
    } else {
      const row = document.createElement('div');
      row.className = 'deadline-row';
      row.append(when, label, afterWrap);
      item.append(row);
    }
    return item;
  });
  el('#deadlines').replaceChildren(...rows);
  show(el('#deadlines-empty'), rows.length === 0);
  const missed = found.frister.filter((frist) => frist.is_overdue).length;
  el('#deadlines-all').textContent =
    missed > DEADLINE_LIMIT ? `Alle frister, ${missed} over fristen →` : 'Alle frister →';
}

export function populateForecastTile(forecast: CashForecast): void {
  const tile = el<HTMLDivElement>('#forecast-tile');
  const summary = summariseForecastStatus(forecast);
  tile.dataset.tone = summary.tone;
  el('#forecast-tile-detail').textContent =
    `Fra ${isoDate(forecast.as_of)} til ${isoDate(forecast.horizon_end)}.`;

  const metrics: Array<{ label: string; value: string; cls?: string; sub?: string }> = [
    { label: 'Nåværende banksaldo', value: kroner(forecast.opening_balance) },
    {
      label: 'Forventet sluttsaldo',
      value: kroner(forecast.ending_balance),
      cls: isNegativeAmount(forecast.ending_balance) ? 'amount-out' : 'amount-in',
    },
    {
      label: `Laveste saldo (${isoDate(forecast.lowest_balance_date)})`,
      value: kroner(forecast.lowest_balance),
      cls: forecast.goes_negative ? 'amount-out' : undefined,
    },
    {
      label: 'Forventet inn / ut',
      value: formatSignedKroner(forecast.total_inflows),
      sub: `Ut: ${kroner(forecast.total_outflows)}`,
    },
  ];
  el('#forecast-tile-metrics').replaceChildren(
    ...metrics.map(({ label, value, cls, sub }) => {
      const group = document.createElement('div');
      const dt = document.createElement('dt');
      dt.textContent = label;
      const dd = document.createElement('dd');
      if (cls !== undefined) dd.className = cls;
      dd.textContent = value;
      group.append(dt, dd);
      if (sub !== undefined) {
        const subEl = document.createElement('dd');
        subEl.className = 'forecast-tile-sub';
        subEl.textContent = sub;
        group.append(subEl);
      }
      return group;
    }),
  );

  const warn = el<HTMLParagraphElement>('#forecast-tile-warn');
  if (forecast.warnings.length > 0) {
    warn.textContent = forecast.warnings[0] ?? '';
    show(warn, true);
  } else {
    show(warn, false);
  }
}

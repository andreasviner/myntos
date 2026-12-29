/**
 * The chart kit: one `Chart` spec from the backend in, one `<figure>` out.
 *
 * No external chart library: six SVG/table views matching
 * `backend/src/myntos/domain/analyse/charts.py`, styled in `styles/charts.css`.
 *
 * Three rules hold everywhere here:
 * - Every figure shown is the backend's decimal string (`chart_format.ts`).
 * - Nothing is parsed as markup: every string goes in through `textContent`.
 * - Every figure in the SVG is also in the `<details>` table under it.
 */

import type { Chart, ChartSeries, ChartUnit, ChartView } from './api';
import { axisSpan, dateLong, dateShort, monthLong, monthShort } from './chart_dates';
import { NO_BOOKS, NOTHING_TO_SHOW, columnTexts, niceTicks, percentTexts, tickTexts, valueText } from './chart_format';
import {
  BAR_ROW,
  BAR_THICKNESS,
  BAR_TOP,
  DEFAULT_WIDTH,
  type SeriesLayout,
  amount,
  barPath,
  crisp,
  donutAngles,
  layoutBars,
  layoutSeries,
  px,
  seriesColours,
  sliceColour,
  xName,
} from './chart_layout';
import { t } from './i18n';

export {
  dateLong,
  dateShort,
  donutAngles,
  layoutBars,
  layoutSeries,
  monthLong,
  monthShort,
  niceTicks,
  percentTexts,
  tickTexts,
  valueText,
};

const SVG_NS = 'http://www.w3.org/2000/svg';
let gradientSeq = 0;

// --- DOM helpers --------------------------------------------------------------------

function svgNode<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attributes: Record<string, string | number> = {},
  parent?: Element,
): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes)) {
    node.setAttribute(name, typeof value === 'number' ? px(value) : value);
  }
  parent?.appendChild(node);
  return node;
}

function svgText(parent: Element, text: string, attributes: Record<string, string | number>): SVGTextElement {
  const node = svgNode('text', attributes, parent);
  node.textContent = text;
  return node;
}

function svgTitle(parent: Element, text: string): void {
  svgNode('title', {}, parent).textContent = text;
}

function htmlNode<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = '',
  text?: string,
  parent?: Element,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className !== '') node.className = className;
  if (text !== undefined) node.textContent = text;
  parent?.appendChild(node);
  return node;
}

function svgRoot(width: number, height: number, label: string): SVGSVGElement {
  return svgNode('svg', {
    viewBox: `0 0 ${px(width)} ${px(height)}`,
    role: 'img',
    'aria-label': label,
    class: 'chart-svg',
  });
}

// --- Line & column rendering --------------------------------------------------------

function areaSegments(points: Array<{ x: number; y: number } | null>, zeroY: number): string {
  const segments: Array<Array<{ x: number; y: number }>> = [];
  let current: Array<{ x: number; y: number }> = [];
  for (const pt of points) {
    if (pt === null) {
      if (current.length >= 2) segments.push(current);
      current = [];
    } else {
      current.push(pt);
    }
  }
  if (current.length >= 2) segments.push(current);
  return segments
    .map((seg) => {
      const first = seg[0];
      const last = seg[seg.length - 1];
      if (first === undefined || last === undefined) return '';
      const line = seg.map((pt, idx) => `${idx === 0 ? 'M' : 'L'}${px(pt.x)} ${px(pt.y)}`).join('');
      return `${line}L${px(last.x)} ${px(zeroY)}L${px(first.x)} ${px(zeroY)}Z`;
    })
    .join('');
}

function mountSeriesInteraction(
  holder: HTMLElement,
  root: SVGSVGElement,
  layout: SeriesLayout,
  slots: SVGGElement[],
  chart: Chart,
  colours: string[],
): void {
  if (typeof root.addEventListener !== 'function') return;

  let tooltip = holder.querySelector<HTMLDivElement>(':scope > .chart-tooltip');
  if (tooltip === null) {
    tooltip = htmlNode('div', 'chart-tooltip', undefined, holder);
    tooltip.setAttribute('aria-hidden', 'true');
  }
  tooltip.hidden = true;

  const guide =
    chart.view === 'linje'
      ? svgNode(
          'line',
          {
            class: 'chart-guide',
            x1: 0,
            x2: 0,
            y1: layout.plotTop,
            y2: layout.plotBottom,
            visibility: 'hidden',
          },
          root,
        )
      : null;

  const activeLayer = svgNode('g', { class: 'chart-active-layer' }, root);

  let activeSlot = -1;

  const hide = (): void => {
    activeSlot = -1;
    if (guide !== null) guide.setAttribute('visibility', 'hidden');
    activeLayer.replaceChildren();
    tooltip.hidden = true;
  };

  const reveal = (slotIndex: number): void => {
    if (slotIndex === activeSlot) return;
    const slot = layout.slots[slotIndex];
    if (slot === undefined) return;
    activeSlot = slotIndex;
    if (guide !== null) {
      guide.setAttribute('x1', px(crisp(slot.cx)));
      guide.setAttribute('x2', px(crisp(slot.cx)));
      guide.setAttribute('visibility', 'visible');
    }
    activeLayer.replaceChildren();
    if (chart.view === 'linje') {
      layout.points.forEach((pts, s) => {
        const pt = pts[slotIndex] ?? null;
        if (pt === null) return;
        const colour = colours[s] ?? 'chart-c1';
        svgNode('circle', { class: `chart-active-halo ${colour}`, cx: pt.x, cy: pt.y, r: 7 }, activeLayer);
        svgNode('circle', { class: `chart-active-dot ${colour}`, cx: pt.x, cy: pt.y, r: 4.5 }, activeLayer);
      });
    }

    const head = htmlNode('div', 'chart-tooltip-head', slot.name);
    const list = htmlNode('ul', 'chart-tooltip-list');
    for (const row of slot.rows) {
      const li = htmlNode('li', row.empty ? 'chart-tooltip-empty' : '', undefined, list);
      htmlNode('span', `chart-tooltip-dot ${row.colour}`, undefined, li);
      if (slot.rows.length > 1) {
        htmlNode('span', 'chart-tooltip-label', row.label, li);
      }
      htmlNode('span', 'chart-tooltip-value', row.value, li);
    }
    tooltip.replaceChildren(head, list);
    tooltip.hidden = false;

    const flipLeft = slot.cx > layout.width * 0.58;
    const pctX = (slot.cx / Math.max(1, layout.width)) * 100;
    tooltip.dataset.align = flipLeft ? 'left' : 'right';
    tooltip.style.left = `${Math.max(4, Math.min(96, pctX)).toFixed(1)}%`;
  };

  slots.forEach((group, index) => {
    group.addEventListener('pointerenter', () => reveal(index));
    group.addEventListener('pointermove', () => reveal(index));
  });
  root.addEventListener('pointerleave', hide);
  root.addEventListener('pointercancel', hide);
}

function drawSeries(chart: Chart, width: number, label: string, holder?: HTMLElement): SVGSVGElement {
  const layout = layoutSeries(chart, width);
  const root = svgRoot(layout.width, layout.height, label);
  const colours = seriesColours(chart.series);

  const grid = svgNode('g', { class: 'chart-grid' }, root);
  for (const tick of layout.ticks) {
    if (tick.value !== 0) {
      svgNode('line', { x1: layout.plotLeft, x2: layout.plotRight, y1: crisp(tick.y), y2: crisp(tick.y) }, grid);
    }
    svgText(root, tick.text, { x: layout.plotLeft - 8, y: tick.y + 4, 'text-anchor': 'end', class: 'chart-tick' });
  }

  const slots = layout.slots.map((slot) => {
    const group = svgNode('g', { class: 'chart-slot' }, root);
    svgTitle(group, slot.title);
    svgNode(
      'rect',
      {
        class: 'chart-hit',
        x: slot.x,
        y: layout.plotTop,
        width: slot.width,
        height: layout.plotBottom - layout.plotTop,
      },
      group,
    );
    return group;
  });

  const axis = (): void => {
    svgNode(
      'line',
      {
        class: 'chart-axis',
        x1: layout.plotLeft,
        x2: layout.plotRight,
        y1: crisp(layout.zeroY),
        y2: crisp(layout.zeroY),
      },
      root,
    );
  };

  if (chart.view === 'kolonner') {
    for (const column of layout.columns) {
      const parent = slots[column.slot] ?? root;
      const d = column.rounded
        ? barPath(true, column.x, column.width, column.base, column.end)
        : `M${px(column.x)} ${px(column.base)}V${px(column.end)}H${px(column.x + column.width)}V${px(column.base)}Z`;
      svgNode(
        'path',
        {
          class: `chart-mark ${colours[column.series] ?? 'chart-c1'}${column.front ? ' chart-front' : ''}`,
          d,
        },
        parent,
      );
    }
    axis();
  } else {
    axis();
    const order = chart.series.map((_, index) => index).sort((a, b) => {
      const rank = (index: number): number => (chart.series[index]?.role === 'sammenligning' ? 0 : 1);
      return rank(a) - rank(b);
    });
    const activeSeriesCount = chart.series.filter((one) => one.role !== 'sammenligning').length;
    const drawAreas = activeSeriesCount >= 1 && activeSeriesCount <= 2;
    const defs = drawAreas ? svgNode('defs', {}, root) : null;
    const showVertices = layout.slots.length <= 14;

    if (drawAreas && defs !== null) {
      for (const s of order) {
        if (chart.series[s]?.role === 'sammenligning') continue;
        const points = layout.points[s] ?? [];
        const areaD = areaSegments(points, layout.zeroY);
        if (areaD === '') continue;
        const colour = colours[s] ?? 'chart-c1';
        const gradId = `chart-grad-${++gradientSeq}`;
        const grad = svgNode('linearGradient', { id: gradId, x1: '0', y1: '0', x2: '0', y2: '1' }, defs);
        svgNode(
          'stop',
          {
            offset: '0%',
            class: `chart-area-stop ${colour}`,
            'stop-opacity': activeSeriesCount === 1 ? '0.16' : '0.11',
          },
          grad,
        );
        svgNode('stop', { offset: '100%', class: `chart-area-stop ${colour}`, 'stop-opacity': '0' }, grad);
        svgNode('path', { class: `chart-area ${colour}`, d: areaD, fill: `url(#${gradId})` }, root);
      }
    }

    for (const s of order) {
      const points = layout.points[s] ?? [];
      const colour = colours[s] ?? 'chart-c1';
      let d = '';
      let pen = false;
      points.forEach((point) => {
        if (point === null) {
          pen = false;
          return;
        }
        d += `${pen ? 'L' : 'M'}${px(point.x)} ${px(point.y)}`;
        pen = true;
      });
      if (d !== '') svgNode('path', { class: `chart-line ${colour}`, d }, root);

      const isCompare = chart.series[s]?.role === 'sammenligning';
      const last = points.reduce((found, point, index) => (point === null ? found : index), -1);
      points.forEach((point, index) => {
        if (point === null) return;
        const alone = (points[index - 1] ?? null) === null && (points[index + 1] ?? null) === null;
        if (alone || index === last) {
          svgNode('circle', { class: `chart-dot ${colour}`, cx: point.x, cy: point.y, r: 4.5 }, root);
        } else if (showVertices && !isCompare) {
          svgNode('circle', { class: `chart-vertex ${colour}`, cx: point.x, cy: point.y, r: 3 }, root);
        }
      });
    }
  }

  const labels = svgNode('g', { class: 'chart-xlabels' }, root);
  for (const slot of layout.slots) {
    if (slot.label === null) continue;
    slot.label.forEach((line, index) => {
      svgText(labels, line, {
        x: slot.labelX,
        y: layout.plotBottom + 18 + index * 15,
        'text-anchor': 'middle',
        class: index === 0 ? 'chart-tick' : 'chart-tick chart-year',
      });
    });
  }

  if (holder !== undefined) {
    mountSeriesInteraction(holder, root, layout, slots, chart, colours);
  }
  return root;
}

function drawBars(chart: Chart, width: number, label: string): SVGSVGElement {
  const layout = layoutBars(chart, width);
  const root = svgRoot(layout.width, layout.height, label);
  for (const row of layout.rows) {
    const group = svgNode('g', { class: 'chart-slot' }, root);
    svgTitle(group, row.title);
    svgNode('rect', { class: 'chart-hit', x: 0, y: row.top, width: layout.width, height: BAR_ROW - 6 }, group);
    svgText(group, row.label, { x: 0, y: row.top + 13, class: 'chart-label' });
    svgText(group, row.value, { x: layout.width, y: row.top + 13, 'text-anchor': 'end', class: 'chart-label chart-value' });
    if (row.bar !== null) {
      svgNode(
        'path',
        {
          class: 'chart-mark chart-c1',
          d: barPath(false, row.top + BAR_TOP, BAR_THICKNESS, row.bar.from, row.bar.end),
        },
        group,
      );
    }
    if (layout.zeroX > 0.5) {
      svgNode(
        'line',
        {
          class: 'chart-axis',
          x1: crisp(layout.zeroX),
          x2: crisp(layout.zeroX),
          y1: row.top + BAR_TOP - 2,
          y2: row.top + BAR_TOP + BAR_THICKNESS + 2,
        },
        group,
      );
    }
  }
  return root;
}

function point(radius: number, angle: number): string {
  return `${px(100 + radius * Math.sin(angle))} ${px(100 - radius * Math.cos(angle))}`;
}

function arcPath(start: number, end: number): string {
  const outer = 96;
  const inner = 60;
  if (end - start >= Math.PI * 2 - 1e-6) {
    return arcPath(start, start + Math.PI) + arcPath(start + Math.PI, end - 1e-6);
  }
  const large = end - start > Math.PI ? 1 : 0;
  return [
    `M${point(outer, start)}`,
    `A${outer} ${outer} 0 ${large} 1 ${point(outer, end)}`,
    `L${point(inner, end)}`,
    `A${inner} ${inner} 0 ${large} 0 ${point(inner, start)}Z`,
  ].join('');
}

function drawDonut(chart: Chart, label: string): SVGSVGElement {
  const slices = chart.slices ?? [];
  const root = svgRoot(200, 200, label);
  const texts = columnTexts(chart.unit, slices.map((slice) => slice.value), true);
  const shares = percentTexts(slices.map((slice) => slice.share));
  donutAngles(slices).forEach((angles, index) => {
    const slice = slices[index];
    if (angles === null || slice === undefined) return;
    const path = svgNode('path', { class: `chart-slice ${sliceColour(index)}`, d: arcPath(angles.start, angles.end) }, root);
    svgTitle(path, `${slice.label}: ${texts[index] ?? slice.value} (${shares[index] ?? ''})`);
  });
  return root;
}

function swatch(colour: string, parent: Element): void {
  const node = htmlNode('span', `chart-swatch ${colour}`, undefined, parent);
  node.setAttribute('aria-hidden', 'true');
}

function seriesKey(chart: Chart): HTMLUListElement {
  const list = htmlNode('ul', 'chart-key');
  const colours = seriesColours(chart.series);
  chart.series.forEach((series, index) => {
    const item = htmlNode('li', '', undefined, list);
    swatch(colours[index] ?? 'chart-c1', item);
    htmlNode('span', '', series.label, item);
  });
  return list;
}

function donutLegend(chart: Chart): HTMLUListElement {
  const slices = chart.slices ?? [];
  const texts = columnTexts(chart.unit, slices.map((slice) => slice.value), true);
  const shares = percentTexts(slices.map((slice) => slice.share));
  const list = htmlNode('ul', 'chart-legend');
  slices.forEach((slice, index) => {
    const item = htmlNode('li', '', undefined, list);
    swatch(sliceColour(index), item);
    htmlNode('span', 'chart-legend-label', slice.label, item);
    htmlNode('span', 'chart-legend-value', texts[index] ?? slice.value, item);
    htmlNode('span', 'chart-legend-share', shares[index] ?? '', item);
  });
  if (chart.total !== null) {
    const item = htmlNode('li', 'chart-legend-sum', undefined, list);
    htmlNode('span', 'chart-legend-label', 'Sum', item);
    htmlNode('span', 'chart-legend-value', valueText(chart.unit, chart.total, true), item);
  }
  return list;
}

// --- The table ----------------------------------------------------------------------

function headerCell(row: HTMLTableRowElement, text: string, numeric = false): void {
  const cell = htmlNode('th', numeric ? 'num' : '', text, row);
  cell.setAttribute('scope', 'col');
}

function unitHeading(unit: ChartUnit): string {
  return unit === 'kr' ? 'Beløp' : unit === 'prosent' ? 'Prosent' : 'Antall';
}

export function dataTable(chart: Chart, caption = true): HTMLTableElement {
  const table = htmlNode('table', 'data');
  if (caption) htmlNode('caption', 'visually-hidden', chart.title, table);
  const head = htmlNode('tr', '', undefined, htmlNode('thead', '', undefined, table));
  const body = htmlNode('tbody', '', undefined, table);

  if (chart.slices !== null) {
    const texts = columnTexts(chart.unit, chart.slices.map((slice) => slice.value));
    const shares = percentTexts(chart.slices.map((slice) => slice.share));
    headerCell(head, 'Navn');
    headerCell(head, unitHeading(chart.unit), true);
    headerCell(head, 'Andel', true);
    chart.slices.forEach((slice, index) => {
      const row = htmlNode('tr', '', undefined, body);
      htmlNode('th', '', slice.label, row).setAttribute('scope', 'row');
      htmlNode('td', 'num', texts[index] ?? slice.value, row);
      htmlNode('td', 'num', shares[index] ?? '', row);
    });
    if (chart.total !== null) {
      const row = htmlNode('tr', '', undefined, htmlNode('tfoot', '', undefined, table));
      htmlNode('th', '', 'Sum', row).setAttribute('scope', 'row');
      htmlNode('td', 'num', valueText(chart.unit, chart.total), row);
      htmlNode('td', 'num', '', row);
    }
    return table;
  }

  const axis = chart.x;
  headerCell(head, axis?.kind === 'maned' ? 'Måned' : axis?.kind === 'dato' ? 'Dato' : 'Navn');
  for (const series of chart.series) headerCell(head, series.label, true);
  const texts = chart.series.map((series) => columnTexts(chart.unit, series.values));
  const rows = axis?.labels.length ?? Math.max(0, ...chart.series.map((series) => series.values.length));
  for (let index = 0; index < rows; index++) {
    const row = htmlNode('tr', '', undefined, body);
    const nowrap = axis?.kind === 'maned' || axis?.kind === 'dato' ? 'chart-month' : '';
    htmlNode('th', nowrap, axis === null ? String(index + 1) : xName(axis, index), row).setAttribute('scope', 'row');
    texts.forEach((column) => {
      const text = column[index] ?? null;
      htmlNode('td', text === null ? 'num chart-none' : 'num', text ?? NO_BOOKS, row);
    });
  }
  return table;
}

function scrolling(table: HTMLTableElement): HTMLDivElement {
  const wrap = htmlNode('div', 'table-scroll');
  wrap.appendChild(table);
  return wrap;
}

// --- The gist -----------------------------------------------------------------------

function extreme(series: ChartSeries, pick: (a: number, b: number) => boolean): number {
  let found = -1;
  series.values.forEach((value, index) => {
    const number = amount(value);
    if (number === null) return;
    const best = found < 0 ? null : amount(series.values[found] ?? null);
    if (best === null || pick(number, best)) found = index;
  });
  return found;
}

export function gist(chart: Chart): string {
  const view = drawnView(chart);
  if ((view === 'kolonner' || view === 'linje') && chart.x !== null) {
    const axis = chart.x;
    const main = chart.series.find((series) => series.role !== 'sammenligning') ?? chart.series[0];
    const span = axisSpan(axis);
    const parts = [span === '' ? `${chart.title}.` : `${chart.title}, ${span}.`];
    if (main !== undefined) {
      const high = extreme(main, (a, b) => a > b);
      const low = extreme(main, (a, b) => a < b);
      const highValue = main.values[high] ?? null;
      const lowValue = main.values[low] ?? null;
      const allZero = main.values.every((value) => value === null || amount(value) === 0);
      if (high < 0) {
        parts.push(t('Ingen bilag i perioden.', 'No vouchers in the period.'));
      } else if (allZero) {
        const zero = valueText(chart.unit, '0', true);
        parts.push(t(`Alle er ${zero}.`, `All are ${zero}.`));
      } else if (highValue !== null) {
        const top = `${xName(axis, high)}: ${valueText(chart.unit, highValue, true)}.`;
        parts.push(t(`Høyest ${top}`, `Highest ${top}`));
        if (lowValue !== null && (amount(lowValue) ?? 0) < 0) {
          const bottom = `${xName(axis, low)}: ${valueText(chart.unit, lowValue, true)}.`;
          parts.push(t(`Lavest ${bottom}`, `Lowest ${bottom}`));
        }
      }
    }
    return parts.join(' ');
  }
  const slices = chart.slices ?? [];
  if (view === 'smultring') {
    const shares = percentTexts(slices.map((slice) => slice.share));
    return `${chart.title}: ${slices.map((slice, index) => `${slice.label} ${shares[index] ?? ''}`).join(', ')}.`;
  }
  if (view === 'stolper') {
    const texts = columnTexts(chart.unit, slices.map((slice) => slice.value), true);
    const top = slices.slice(0, 3).map((slice, index) => `${slice.label} ${texts[index] ?? slice.value}`);
    const more = slices.length > 3 ? `, og ${slices.length - 3} til` : '';
    return `${chart.title}. Størst: ${top.join(', ')}${more}.`;
  }
  return chart.title;
}

// --- The figure ---------------------------------------------------------------------

function drawnView(chart: Chart): ChartView {
  switch (chart.view) {
    case 'kolonner':
    case 'linje': {
      const x = chart.x;
      return x !== null && chart.series.length > 0 && chart.series.every((s) => s.values.length === x.labels.length)
        ? chart.view
        : 'tabell';
    }
    case 'smultring':
    case 'stolper':
      return chart.slices !== null && chart.slices.length > 0 ? chart.view : 'tabell';
    case 'tall':
      return chart.total !== null ? 'tall' : 'tabell';
    default:
      return 'tabell';
  }
}

function hasFigures(chart: Chart): boolean {
  if (drawnView(chart) === 'tall') return true;
  if (chart.slices !== null) return chart.slices.length > 0;
  const rows = chart.x?.labels.length ?? Math.max(0, ...chart.series.map((series) => series.values.length));
  return chart.series.length > 0 && rows > 0;
}

function emptyChart(chart: Chart): HTMLElement {
  const figure = htmlNode('figure', 'chart chart-empty');
  figure.dataset.chart = chart.id;
  htmlNode('figcaption', 'chart-title', chart.title, figure);
  htmlNode('p', 'chart-nothing', NOTHING_TO_SHOW, figure);
  if (chart.caption !== null && chart.caption !== '') {
    htmlNode('p', 'chart-caption', chart.caption, figure);
  }
  return figure;
}

function drawToWidth(holder: HTMLElement, draw: (width: number) => SVGSVGElement): void {
  let width = DEFAULT_WIDTH;
  let svg = draw(width);
  holder.appendChild(svg);
  if (typeof ResizeObserver === 'undefined') return;
  let seenConnected = 'isConnected' in holder && holder.isConnected === true;
  const observer = new ResizeObserver((entries) => {
    if ('isConnected' in holder) {
      if (holder.isConnected) {
        seenConnected = true;
      } else {
        if (seenConnected) observer.disconnect();
        return;
      }
    }
    const measured = Math.round(entries[0]?.contentRect.width ?? 0);
    if (measured <= 0 || measured === width) return;
    width = measured;
    const next = draw(width);
    svg.replaceWith(next);
    svg = next;
  });
  observer.observe(holder);
}

/** One chart spec as a `<figure class="chart">` with legend, SVG, caption, and table. */
export function renderChart(chart: Chart): HTMLElement {
  if (!hasFigures(chart)) return emptyChart(chart);
  const view = drawnView(chart);
  const figure = htmlNode('figure', `chart chart-${view}`);
  figure.dataset.chart = chart.id;
  htmlNode('figcaption', 'chart-title', chart.title, figure);

  const label = gist(chart);
  if (view === 'kolonner' || view === 'linje') {
    if (chart.series.length > 1) figure.appendChild(seriesKey(chart));
    const plot = htmlNode('div', 'chart-plot', undefined, figure);
    drawToWidth(plot, (width) => drawSeries(chart, width, label, plot));
  } else if (view === 'stolper') {
    const plot = htmlNode('div', 'chart-plot', undefined, figure);
    drawToWidth(plot, (width) => drawBars(chart, width, label));
  } else if (view === 'smultring') {
    const plot = htmlNode('div', 'chart-donut', undefined, figure);
    plot.appendChild(drawDonut(chart, label));
    plot.appendChild(donutLegend(chart));
  } else if (view === 'tall') {
    htmlNode('p', 'chart-figure', valueText(chart.unit, chart.total ?? '0', true), figure);
  } else {
    figure.appendChild(scrolling(dataTable(chart, false)));
  }

  if (chart.caption !== null && chart.caption !== '') {
    htmlNode('p', 'chart-caption', chart.caption, figure);
  }

  if (view !== 'tabell' && view !== 'tall') {
    const details = htmlNode('details', 'chart-numbers', undefined, figure);
    htmlNode('summary', '', 'Vis tallene', details);
    details.appendChild(scrolling(dataTable(chart)));
  }
  return figure;
}

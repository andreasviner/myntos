/**
 * Pure geometry and colour-slot assignment for the Myntos SVG chart kit.
 *
 * Computes coordinates without touching the DOM so tests can verify layout
 * invariants directly and the renderer only has to emit SVG nodes.
 */

import type { Chart, ChartAxis, ChartSeries, ChartSlice } from './api';
import { dateLong, dateShort, monthLong, monthShort, parseDate, parseMonth } from './chart_dates';
import { NO_BOOKS, columnTexts, niceTicks, percentTexts, tickTexts } from './chart_format';

/** Default width used before ResizeObserver measures the box and in unit tests. */
export const DEFAULT_WIDTH = 480;

const CHAR = 6.8;
const MIN_LABEL_SPACING = 36;
const MIN_DATE_LABEL_SPACING = 72;

export const SERIES_HEIGHT = 252;
const PLOT_TOP = 16;
const X_BAND = 38;

export const BAR_ROW = 40;
export const BAR_THICKNESS = 12;
export const BAR_TOP = 20;
const BAR_CHAR = 7.4;

export function xName(axis: ChartAxis, index: number): string {
  const label = axis.labels[index] ?? '';
  if (axis.kind === 'maned') return monthLong(label);
  if (axis.kind === 'dato') return dateLong(label);
  return label;
}

/**
 * `hoved` takes `--chart-1`, `sammenligning` takes `--chart-compare`, and
 * every other series takes the next unused colour slot. If two series ever
 * arrive both marked `hoved`, the second moves to the next free slot so two
 * lines on the same chart never collide on the same green.
 */
export function seriesColours(series: ChartSeries[]): string[] {
  const taken = new Set<number>(series.some((one) => one.role === 'hoved') ? [1] : []);
  let mainUsed = false;
  return series.map((one) => {
    if (one.role === 'sammenligning') return 'chart-cc';
    if (one.role === 'hoved' && !mainUsed) {
      mainUsed = true;
      return 'chart-c1';
    }
    let slot = 1;
    while (taken.has(slot) && slot < 6) slot++;
    taken.add(slot);
    return `chart-c${slot}`;
  });
}

export function sliceColour(index: number): string {
  return `chart-c${(index % 6) + 1}`;
}

export function amount(value: string | null): number | null {
  if (value === null) return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export function px(value: number): string {
  if (!Number.isFinite(value)) return '0';
  return String(Math.round(value * 10) / 10);
}

/** Hairlines on whole pixels plus a half so a 1px stroke stays sharp. */
export function crisp(value: number): number {
  return Math.round(value) + 0.5;
}

/**
 * A column or bar with its data end rounded (4px, or less when thin) and its
 * baseline end square so it reads as standing on the axis.
 */
export function barPath(vertical: boolean, from: number, size: number, base: number, end: number): string {
  const safeSize = Number.isFinite(size) && size > 0 ? size : 0;
  const length = Math.abs(end - base);
  const r = Math.max(0, Math.min(4, safeSize / 2, length));
  const toward = end < base ? -1 : 1;
  const sweep = vertical ? (toward < 0 ? 1 : 0) : toward > 0 ? 1 : 0;
  const corner = end - toward * r;
  if (vertical) {
    return [
      `M${px(from)} ${px(base)}`,
      `V${px(corner)}`,
      `A${px(r)} ${px(r)} 0 0 ${sweep} ${px(from + r)} ${px(end)}`,
      `H${px(from + safeSize - r)}`,
      `A${px(r)} ${px(r)} 0 0 ${sweep} ${px(from + safeSize)} ${px(corner)}`,
      `V${px(base)}Z`,
    ].join('');
  }
  return [
    `M${px(base)} ${px(from)}`,
    `H${px(corner)}`,
    `A${px(r)} ${px(r)} 0 0 ${sweep} ${px(end)} ${px(from + r)}`,
    `V${px(from + safeSize - r)}`,
    `A${px(r)} ${px(r)} 0 0 ${sweep} ${px(corner)} ${px(from + safeSize)}`,
    `H${px(base)}Z`,
  ].join('');
}

function truncate(text: string, room: number, char = CHAR): string {
  const chars = Math.max(1, Math.floor(room / char));
  return text.length <= chars ? text : `${text.slice(0, Math.max(1, chars - 1)).trimEnd()}…`;
}

export interface SlotReadoutRow {
  label: string;
  value: string;
  colour: string;
  empty: boolean;
}

export interface SeriesLayout {
  width: number;
  height: number;
  plotLeft: number;
  plotRight: number;
  plotTop: number;
  plotBottom: number;
  /** Where zero is: the axis every column stands on or hangs from. */
  zeroY: number;
  ticks: Array<{ value: number; y: number; text: string }>;
  slots: Array<{
    cx: number;
    x: number;
    width: number;
    label: string[] | null;
    labelX: number;
    name: string;
    title: string;
    rows: SlotReadoutRow[];
  }>;
  /** kolonner: one per drawn column. A `null` or zero value has none. */
  columns: Array<{
    series: number;
    slot: number;
    x: number;
    width: number;
    base: number;
    end: number;
    front: boolean;
    /** Stacked middle segments meet flat; only the outer end of a stack rounds. */
    rounded: boolean;
  }>;
  /** linje: a point per value, `null` where the line breaks. */
  points: Array<Array<{ x: number; y: number } | null>>;
}

function xLabels(axis: ChartAxis, slotWidth: number): Array<string[] | null> {
  const safeSlotWidth = Number.isFinite(slotWidth) && slotWidth > 0 ? slotWidth : 1;
  if (axis.kind === 'kategori') {
    const longest = Math.max(0, ...axis.labels.map((label) => label.length));
    const spacing = Math.max(MIN_LABEL_SPACING, Math.min(64, longest * CHAR + 8));
    const every = Math.max(1, Math.ceil(spacing / safeSlotWidth));
    return axis.labels.map((label, index) =>
      index % every === 0 ? [truncate(label, safeSlotWidth * every - 6)] : null,
    );
  }
  if (axis.kind === 'dato') {
    const every = Math.max(1, Math.ceil(MIN_DATE_LABEL_SPACING / safeSlotWidth));
    let lastYear: string | null = null;
    return axis.labels.map((label, index) => {
      if (index % every !== 0) return null;
      const parsed = parseDate(label);
      const lines = [dateShort(label)];
      if (parsed !== null && parsed.year !== lastYear) {
        lines.push(parsed.year);
        lastYear = parsed.year;
      }
      return lines;
    });
  }
  const every = [1, 2, 3, 6, 12].find((k) => k * safeSlotWidth >= MIN_LABEL_SPACING) ?? 12;
  const months = axis.labels.map(parseMonth);
  const shown = months.map((month, index) => (month === null ? index % every === 0 : month.month % every === 0));
  const next = shown.indexOf(true);
  if (next !== 0 && (next < 0 || next * safeSlotWidth >= MIN_LABEL_SPACING) && shown.length > 0) shown[0] = true;
  let first = true;
  return axis.labels.map((label, index) => {
    if (!shown[index]) return null;
    const month = months[index] ?? null;
    const lines = [monthShort(label)];
    if (month !== null && (first || month.month === 0)) lines.push(month.year);
    first = false;
    return lines;
  });
}

function slotTitle(chart: Chart, axis: ChartAxis, index: number, texts: Array<Array<string | null>>): string {
  const name = xName(axis, index);
  if (chart.series.length === 1) return `${name}: ${texts[0]?.[index] ?? NO_BOOKS.toLowerCase()}`;
  const lines = chart.series.map(
    (series, s) => `${series.label}: ${texts[s]?.[index] ?? NO_BOOKS.toLowerCase()}`,
  );
  return [name, ...lines].join('\n');
}

/** Computes geometry for `kolonner` and `linje` charts without touching the DOM. */
export function layoutSeries(chart: Chart, width = DEFAULT_WIDTH): SeriesLayout {
  const axis = chart.x ?? { kind: 'kategori' as const, labels: [] };
  const values = chart.series.map((series) => series.values.map(amount));
  const colours = seriesColours(chart.series);
  const stacked = chart.stacked === true && chart.view === 'kolonner';
  let minValue = 0;
  let maxValue = 0;
  if (stacked) {
    for (let i = 0; i < axis.labels.length; i++) {
      let pos = 0;
      let neg = 0;
      for (const series of values) {
        const v = series[i] ?? null;
        if (v === null) continue;
        if (v > 0) pos += v;
        else if (v < 0) neg += v;
      }
      if (Number.isFinite(pos) && pos > maxValue) maxValue = pos;
      if (Number.isFinite(neg) && neg < minValue) minValue = neg;
    }
  } else {
    const flat = values.flat().filter((value): value is number => value !== null);
    minValue = Math.min(0, ...flat);
    maxValue = Math.max(0, ...flat);
  }
  const ticks = niceTicks(minValue, maxValue, 5, chart.unit === 'antall');
  const texts = tickTexts(ticks, chart.unit);
  const lo = ticks[0] ?? 0;
  const hi = ticks.length > 1 ? (ticks[ticks.length - 1] ?? 1) : lo + 1;

  const safeWidth = Number.isFinite(width) && width > 0 ? width : DEFAULT_WIDTH;
  const gutter = Math.ceil(Math.max(...texts.map((text) => text.length)) * CHAR) + 12;
  const plotLeft = Math.min(gutter, Math.max(0, safeWidth - 7));
  const plotRight = Math.max(plotLeft + 1, safeWidth - 6);
  const plotTop = PLOT_TOP;
  const plotBottom = SERIES_HEIGHT - X_BAND;
  const y = (value: number): number => {
    const span = hi - lo;
    if (!(span > 0) || !Number.isFinite(span)) return plotBottom;
    return plotBottom - ((value - lo) / span) * (plotBottom - plotTop);
  };
  const zeroY = y(0);

  const count = Math.max(1, axis.labels.length);
  const slotWidth = Math.max(1e-3, (plotRight - plotLeft) / count);
  const labels = xLabels(axis, slotWidth);
  const valueTexts = chart.series.map((series) => columnTexts(chart.unit, series.values, true));
  const slots = axis.labels.map((_, index) => {
    const cx = plotLeft + slotWidth * (index + 0.5);
    const label = labels[index] ?? null;
    const half = (Math.max(0, ...(label ?? []).map((line) => line.length)) * CHAR) / 2;
    const name = xName(axis, index);
    const rows: SlotReadoutRow[] = chart.series.map((series, s) => {
      const text = valueTexts[s]?.[index] ?? null;
      return {
        label: series.label,
        value: text ?? NO_BOOKS,
        colour: colours[s] ?? 'chart-c1',
        empty: text === null,
      };
    });
    return {
      cx,
      x: cx - slotWidth / 2,
      width: slotWidth,
      label,
      labelX: Math.max(half + 1, Math.min(cx, safeWidth - half - 1)),
      name,
      title: slotTitle(chart, axis, index, valueTexts),
      rows,
    };
  });

  const columns: SeriesLayout['columns'] = [];
  if (stacked) {
    const columnWidth = Math.max(1, Math.min(24, slotWidth * 0.6));
    for (let index = 0; index < axis.labels.length; index++) {
      const cx = slots[index]?.cx ?? 0;
      const x = cx - columnWidth / 2;
      let posSum = 0;
      let negSum = 0;
      const posSegments: Array<{ series: number; from: number; to: number }> = [];
      const negSegments: Array<{ series: number; from: number; to: number }> = [];
      for (let s = 0; s < values.length; s++) {
        const v = values[s]?.[index] ?? null;
        if (v === null || v === 0) continue;
        if (v > 0) {
          posSegments.push({ series: s, from: posSum, to: posSum + v });
          posSum += v;
        } else {
          negSegments.push({ series: s, from: negSum, to: negSum + v });
          negSum += v;
        }
      }
      posSegments.forEach((seg, i) => {
        const base = y(seg.from);
        let end = y(seg.to);
        if (Math.abs(end - base) < 1) end = base - 1;
        columns.push({
          series: seg.series,
          slot: index,
          x,
          width: columnWidth,
          base,
          end,
          front: false,
          rounded: i === posSegments.length - 1,
        });
      });
      negSegments.forEach((seg, i) => {
        const base = y(seg.from);
        let end = y(seg.to);
        if (Math.abs(end - base) < 1) end = base + 1;
        columns.push({
          series: seg.series,
          slot: index,
          x,
          width: columnWidth,
          base,
          end,
          front: false,
          rounded: i === negSegments.length - 1,
        });
      });
    }
  } else {
    const compare = chart.series.findIndex((series) => series.role === 'sammenligning');
    const overlap = chart.series.length === 2 && compare >= 0;
    const drawOrder = overlap ? [compare, 1 - compare] : chart.series.map((_, index) => index);
    const n = chart.series.length;
    const gap = n > 1 && slotWidth * 0.8 - 2 * (n - 1) >= n ? 2 : 0;
    const columnWidth = overlap
      ? Math.max(1, Math.min(20, slotWidth * 0.5))
      : Math.max(
          0.5,
          Math.min(
            n === 1 ? 24 : 16,
            n === 1 ? slotWidth * 0.6 : (slotWidth * 0.8 - gap * (n - 1)) / Math.max(1, n),
          ),
        );
    for (const s of drawOrder) {
      values[s]?.forEach((value, index) => {
        if (value === null || value === 0) return;
        const cx = slots[index]?.cx ?? 0;
        let x: number;
        if (overlap) {
          const shift = columnWidth * 0.3;
          x = cx - columnWidth / 2 + (s === compare ? -shift : shift);
        } else {
          x = cx - (n * columnWidth + gap * (n - 1)) / 2 + s * (columnWidth + gap);
        }
        let end = y(value);
        if (Math.abs(end - zeroY) < 1) end = zeroY + (value < 0 ? 1 : -1);
        columns.push({
          series: s,
          slot: index,
          x,
          width: columnWidth,
          base: zeroY,
          end,
          front: overlap && s !== compare,
          rounded: true,
        });
      });
    }
  }

  const points = values.map((series) =>
    series.map((value, index) => (value === null ? null : { x: slots[index]?.cx ?? 0, y: y(value) })),
  );

  return {
    width: safeWidth,
    height: SERIES_HEIGHT,
    plotLeft,
    plotRight,
    plotTop,
    plotBottom,
    zeroY,
    ticks: ticks.map((value, index) => ({ value, y: y(value), text: texts[index] ?? '' })),
    slots,
    columns,
    points,
  };
}

export interface BarsLayout {
  width: number;
  height: number;
  zeroX: number;
  rows: Array<{
    top: number;
    label: string;
    value: string;
    title: string;
    bar: { from: number; end: number } | null;
  }>;
}

/** Computes geometry for horizontal `stolper` bar charts. */
export function layoutBars(chart: Chart, width = DEFAULT_WIDTH): BarsLayout {
  const safeWidth = Number.isFinite(width) && width > 0 ? width : DEFAULT_WIDTH;
  const slices = chart.slices ?? [];
  const values = slices.map((slice) => amount(slice.value) ?? 0);
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const span = hi - lo;
  const x = (value: number): number =>
    span === 0 || !Number.isFinite(span) ? 0 : ((value - lo) / span) * safeWidth;
  const zeroX = x(0);
  const texts = columnTexts(chart.unit, slices.map((slice) => slice.value), true);
  const shares = percentTexts(slices.map((slice) => slice.share));
  const rows = slices.map((slice, index) => {
    const value = texts[index] ?? slice.value;
    const number = values[index] ?? 0;
    const room = safeWidth - value.length * BAR_CHAR - 12;
    let end = x(number);
    if (number !== 0 && Math.abs(end - zeroX) < 1) end = zeroX + (number < 0 ? -1 : 1);
    return {
      top: index * BAR_ROW,
      label: truncate(slice.label, room, BAR_CHAR),
      value,
      title: `${slice.label}: ${value} (${shares[index] ?? ''})`,
      bar: number === 0 ? null : { from: zeroX, end },
    };
  });
  return { width: safeWidth, height: Math.max(BAR_ROW, slices.length * BAR_ROW) - 6, zeroX, rows };
}

/** Each slice's angles, from twelve o'clock clockwise, proportional to share. */
export function donutAngles(slices: ChartSlice[]): Array<{ start: number; end: number } | null> {
  const shares = slices.map((slice) => Math.max(0, amount(slice.share) ?? 0));
  const sum = shares.reduce((a, b) => a + b, 0);
  if (!Number.isFinite(sum) || sum <= 0) return shares.map(() => null);
  let at = 0;
  return shares.map((share) => {
    if (share <= 0) return null;
    const start = at;
    at += (share / sum) * Math.PI * 2;
    return { start, end: at };
  });
}

/**
 * Pure helpers for the /likviditet/ page and dashboard cash-forecast summary tile:
 * formatting, exact øre sign checks, event filtering/grouping, and Chart specs
 * ready for `lib/charts.ts`.
 *
 * Money never undergoes float arithmetic here: every sum uses BigInt øre parsed
 * from backend decimal strings, and chart series pass the backend's decimal
 * strings straight through to `lib/charts.ts`.
 */

import { normaliseAmount } from './amount';
import type {
  CashForecast,
  CashForecastCategory,
  CashForecastEvent,
  CashForecastPoint,
  Chart,
} from './api';
import { isoDate, kroner } from './format';

export const HORIZON_OPTIONS = [30, 60, 90, 180] as const;
export type HorizonOption = (typeof HORIZON_OPTIONS)[number];
export type ForecastGranularity = 'uke' | 'maned';

export const CATEGORY_LABELS: Record<CashForecastCategory, string> = {
  kundefordring: 'Kundefordring',
  leverandorgjeld: 'Leverandørgjeld',
  fast_faktura: 'Fast faktura',
  mva: 'MVA',
  lonn: 'Lønn',
  forskuddstrekk: 'Forskuddstrekk',
  aga: 'Arbeidsgiveravgift',
};

export const CATEGORY_ROUTE_LABELS: Record<string, string> = {
  '/faktura/': 'Faktura',
  '/leverandorfaktura/': 'Leverandørfakturaer',
  '/mva/': 'Mva-melding',
  '/lonn/': 'Lønn',
};

const MONTHS_NB = [
  'Januar',
  'Februar',
  'Mars',
  'April',
  'Mai',
  'Juni',
  'Juli',
  'August',
  'September',
  'Oktober',
  'November',
  'Desember',
] as const;

/** Parse a backend decimal string into exact integer øre (BigInt). */
export function parseOre(raw: string): bigint {
  const norm = normaliseAmount(raw, 2);
  if (norm === null) return 0n;
  const negative = norm.startsWith('-');
  const unsigned = negative ? norm.slice(1) : norm;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const fracPadded = (fracPart + '00').slice(0, 2);
  const magnitude = BigInt(wholePart) * 100n + BigInt(fracPadded);
  return negative && magnitude !== 0n ? -magnitude : magnitude;
}

/** Format integer øre back to a canonical 2-decimal string (e.g. "-1250.50"). */
export function formatOre(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const frac = (abs % 100n).toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${frac}`;
}

/** Format a signed monetary amount with an explicit + prefix when strictly positive. */
export function formatSignedKroner(raw: string): string {
  const ore = parseOre(raw);
  if (ore === 0n) return kroner('0.00');
  if (ore > 0n) return `+${kroner(formatOre(ore))}`;
  return kroner(formatOre(ore));
}

/** Whether a decimal string represents a strictly negative amount. */
export function isNegativeAmount(raw: string): boolean {
  return parseOre(raw) < 0n;
}

/** Whether a decimal string represents a strictly positive amount. */
export function isPositiveAmount(raw: string): boolean {
  return parseOre(raw) > 0n;
}

/** Visual badge tone for an event category and direction. */
export function categoryTone(category: CashForecastCategory, amount: string): 'in' | 'out' | 'tax' {
  if (category === 'mva' || category === 'forskuddstrekk' || category === 'aga') {
    return isPositiveAmount(amount) ? 'in' : 'tax';
  }
  return isNegativeAmount(amount) ? 'out' : 'in';
}

/** Filter events by category (`'alle'` keeps every event). */
export function filterEventsByCategory(
  events: readonly CashForecastEvent[],
  category: CashForecastCategory | 'alle',
): CashForecastEvent[] {
  if (category === 'alle') return [...events];
  return events.filter((ev) => ev.category === category);
}

/** Group chronological events by YYYY-MM month with exact øre subtotals. */
export interface EventMonthBucket {
  period: string;
  label: string;
  inflows: string;
  outflows: string;
  net: string;
  events: CashForecastEvent[];
}

export function monthLabel(period: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(period);
  if (match === null) return period;
  const year = match[1] ?? '';
  const idx = Number(match[2]) - 1;
  const name = MONTHS_NB[idx];
  return name !== undefined ? `${name} ${year}` : period;
}

export function groupEventsByMonth(events: readonly CashForecastEvent[]): EventMonthBucket[] {
  const order: string[] = [];
  const buckets = new Map<
    string,
    { inflows: bigint; outflows: bigint; events: CashForecastEvent[] }
  >();

  for (const ev of events) {
    const period = ev.event_date.slice(0, 7);
    let bucket = buckets.get(period);
    if (bucket === undefined) {
      bucket = { inflows: 0n, outflows: 0n, events: [] };
      buckets.set(period, bucket);
      order.push(period);
    }
    const ore = parseOre(ev.amount);
    if (ore >= 0n) bucket.inflows += ore;
    else bucket.outflows += -ore;
    bucket.events.push(ev);
  }

  return order.map((period) => {
    const bucket = buckets.get(period)!;
    return {
      period,
      label: monthLabel(period),
      inflows: formatOre(bucket.inflows),
      outflows: formatOre(bucket.outflows),
      net: formatOre(bucket.inflows - bucket.outflows),
      events: bucket.events,
    };
  });
}

/** Select the active timeline points for the chosen granularity. */
export function pointsForGranularity(
  forecast: CashForecast,
  granularity: ForecastGranularity,
): CashForecastPoint[] {
  return granularity === 'maned' ? forecast.monthly_points : forecast.weekly_points;
}

/** Build a `linje` Chart spec of projected closing bank balance for `lib/charts.ts`. */
export function buildBalanceLineChart(
  forecast: CashForecast,
  granularity: ForecastGranularity,
): Chart {
  const points = pointsForGranularity(forecast, granularity);
  const isMonth = granularity === 'maned';
  return {
    id: `likviditet-saldo-${granularity}`,
    view: 'linje',
    title: isMonth ? 'Forventet banksaldo per måned' : 'Forventet banksaldo per uke',
    caption: `Utgående saldo fra ${isoDate(forecast.as_of)} til ${isoDate(forecast.horizon_end)}, med utgangspunkt i ${kroner(forecast.opening_balance)}.`,
    unit: 'kr',
    x: {
      kind: isMonth ? 'maned' : 'kategori',
      labels: points.map((pt) => (isMonth ? pt.period : pt.label)),
    },
    series: [
      {
        key: 'closing_balance',
        label: 'Forventet saldo',
        role: 'hoved',
        values: points.map((pt) => pt.closing_balance),
      },
    ],
    slices: null,
    total: null,
    dataset: {
      name: 'likviditetsprognose',
      params: { dager: String(forecast.horizon_days), opplosning: granularity },
    },
  };
}

/** Build a `kolonner` Chart spec comparing expected inflows and outflows per bucket. */
export function buildCashFlowBarChart(
  forecast: CashForecast,
  granularity: ForecastGranularity,
): Chart {
  const points = pointsForGranularity(forecast, granularity);
  const isMonth = granularity === 'maned';
  return {
    id: `likviditet-strom-${granularity}`,
    view: 'kolonner',
    title: isMonth ? 'Inn- og utbetalinger per måned' : 'Inn- og utbetalinger per uke',
    caption: 'Forventede innbetalinger (inn) og utbetalinger (ut) innenfor prognoseperioden.',
    unit: 'kr',
    x: {
      kind: isMonth ? 'maned' : 'kategori',
      labels: points.map((pt) => (isMonth ? pt.period : pt.label)),
    },
    series: [
      {
        key: 'inflows',
        label: 'Inn',
        role: 'hoved',
        values: points.map((pt) => pt.inflows),
      },
      {
        key: 'outflows',
        label: 'Ut',
        role: 'serie',
        values: points.map((pt) => pt.outflows),
      },
    ],
    slices: null,
    total: null,
    dataset: {
      name: 'likviditetsprognose',
      params: { dager: String(forecast.horizon_days), opplosning: granularity },
    },
  };
}

/** Compact summary status for the dashboard tile and page alert header. */
export interface ForecastStatusSummary {
  tone: 'ok' | 'warn' | 'danger';
  headline: string;
  detail: string;
}

export function summariseForecastStatus(forecast: CashForecast): ForecastStatusSummary {
  if (forecast.goes_negative) {
    return {
      tone: 'danger',
      headline: `Laveste saldo: ${kroner(forecast.lowest_balance)} (${isoDate(forecast.lowest_balance_date)})`,
      detail: `Forventet sluttsaldo ${isoDate(forecast.horizon_end)}: ${kroner(forecast.ending_balance)}.`,
    };
  }
  const hasOverdue =
    isPositiveAmount(forecast.overdue_receivables_total) ||
    isPositiveAmount(forecast.overdue_payables_total);
  if (hasOverdue) {
    return {
      tone: 'warn',
      headline: `Forventet sluttsaldo: ${kroner(forecast.ending_balance)}`,
      detail: `Laveste saldo ${kroner(forecast.lowest_balance)} (${isoDate(forecast.lowest_balance_date)}). Du har også forfalte poster å følge opp.`,
    };
  }
  return {
    tone: 'ok',
    headline: `Forventet sluttsaldo: ${kroner(forecast.ending_balance)}`,
    detail: `Laveste saldo i perioden: ${kroner(forecast.lowest_balance)} (${isoDate(forecast.lowest_balance_date)}).`,
  };
}

/** Human-readable link label for an event's source route. */
export function sourceRouteLabel(route: string): string {
  return CATEGORY_ROUTE_LABELS[route] ?? 'Åpne';
}

/**
 * Pure helpers for the /likviditet/ page and dashboard cash-forecast summary tile:
 * formatting, exact øre sign checks, event filtering/grouping, and Chart specs
 * ready for `lib/charts.ts`.
 *
 * Money never undergoes float arithmetic here: every sum uses BigInt øre parsed
 * from backend decimal strings, and chart series pass the backend's decimal
 * strings straight through to `lib/charts.ts`.
 */

import { formatOreBigInt, parseOreBigInt } from './amount';
import type {
  CashForecast,
  CashForecastCategory,
  CashForecastEvent,
  CashForecastPoint,
  Chart,
} from './api';
import { companyFileSlug, isoDate, kroner } from './format';

export const HORIZON_OPTIONS = [30, 60, 90, 180] as const;
export type HorizonOption = (typeof HORIZON_OPTIONS)[number];
export type ForecastGranularity = 'uke' | 'maned';

export const CATEGORY_ROUTE_LABELS: Record<string, string> = {
  '/faktura/': 'Faktura',
  '/leverandorfaktura/': 'Leverandørfakturaer',
  '/mva/': 'Mva-melding',
  '/lonn/': 'Lønn',
};

/** Parse a backend decimal string into exact integer øre (BigInt). */
export function parseOre(raw: string): bigint {
  return parseOreBigInt(raw);
}

/** Format integer øre back to a canonical 2-decimal string (e.g. "-1250.50"). */
export function formatOre(ore: bigint): string {
  return formatOreBigInt(ore);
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

/**
 * Convert a `cashForecastCsvUrl(...)` string into a relative `/api/v1/...` path
 * so `/likviditet/` downloads CSV through `requestBlob()` (company-scope wall,
 * MIME neutralization, and `Accept-Language`) instead of a raw `<a href>`.
 */
export function cashForecastCsvPath(rawUrl: string, apiBaseUrl = ''): string {
  if (apiBaseUrl !== '' && rawUrl.startsWith(apiBaseUrl)) {
    const stripped = rawUrl.slice(apiBaseUrl.length);
    if (stripped.startsWith('/')) return stripped;
  }
  if (rawUrl.startsWith('/')) return rawUrl;
  const parsed = new URL(rawUrl, 'https://myntos.invalid');
  return `${parsed.pathname}${parsed.search}`;
}

/** Build a safe download filename matching the backend's `likviditetsprognose-<slug>-<date>.csv`. */
export function cashForecastCsvFilename(
  company: { id: number; orgnr: string | null | undefined },
  asOf?: string | null,
): string {
  const slug = companyFileSlug(company);
  const datePart = asOf && /^\d{4}-\d{2}-\d{2}$/.test(asOf) ? `-${asOf}` : '';
  return `likviditetsprognose-${slug}${datePart}.csv`;
}

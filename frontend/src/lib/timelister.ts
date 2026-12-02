/**
 * Pure helpers for employee timesheets (timelister), live clock-in/out
 * (stempling), flexitime, and project profitability (/timelister/ & /timer/).
 *
 * Kept free of DOM and network calls so formatting, weekly matrix aggregation,
 * elapsed stopwatch display, and portfolio profitability sums are directly
 * verified under Vitest.
 */

import type {
  ProjectBillingType,
  ProjectProfitability,
  TimeEntryKind,
  TimesheetStatus,
  WeeklyDaySummary,
} from './api_timelister';

const WEEKDAY_SHORT = ['Man', 'Tir', 'Ons', 'Tor', 'Fre', 'Lør', 'Søn'] as const;

const ENTRY_KIND_LABELS: Record<TimeEntryKind, string> = {
  normal: 'Normaltid',
  overtid_50: 'Overtid 50 %',
  overtid_100: 'Overtid 100 %',
  kveld_helg: 'Kveld/helg',
  avspasering: 'Avspasering',
};

const TIMESHEET_STATUS_LABELS: Record<TimesheetStatus, string> = {
  utkast: 'Utkast',
  innsendt: 'Innsendt',
  godkjent: 'Godkjent',
  avvist: 'Avvist',
  overfort_lonn: 'Overført til lønn',
};

export type StatusTone = 'muted' | 'warn' | 'ok' | 'danger';

const TIMESHEET_STATUS_TONES: Record<TimesheetStatus, StatusTone> = {
  utkast: 'muted',
  innsendt: 'warn',
  godkjent: 'ok',
  avvist: 'danger',
  overfort_lonn: 'ok',
};

/** Parse a backend decimal string (e.g. "-7.50") into exact integer hundredths. */
function toHundredths(value: string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const cleaned = value.trim().replace(',', '.');
  if (!/^-?\d+(?:\.\d{1,2})?$/.test(cleaned)) return null;
  const negative = cleaned.startsWith('-');
  const unsigned = negative ? cleaned.slice(1) : cleaned;
  const [wholePart, fracPart = ''] = unsigned.split('.');
  const cents = Number(wholePart) * 100 + Number(fracPart.padEnd(2, '0'));
  return negative ? -cents : cents;
}

/** Format integer hundredths back to canonical dot-decimal string ("123.45"). */
function fromHundredths(hundredths: number): string {
  const sign = hundredths < 0 ? '-' : '';
  const abs = Math.abs(hundredths);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, '0');
  return `${sign}${whole}.${frac}`;
}

/** Return Norwegian short weekday label for 0=Monday..6=Sunday. */
export function weekdayShortLabel(index: number): string {
  return WEEKDAY_SHORT[index] ?? '';
}

/** Human-readable bokmål label for a TimeEntryKind value. */
export function entryKindLabel(kind: TimeEntryKind | string): string {
  return ENTRY_KIND_LABELS[kind as TimeEntryKind] ?? kind;
}

/** Human-readable bokmål label for a TimesheetStatus value. */
export function timesheetStatusLabel(status: TimesheetStatus | string): string {
  return TIMESHEET_STATUS_LABELS[status as TimesheetStatus] ?? status;
}

/** Visual badge tone for a TimesheetStatus value. */
export function timesheetStatusTone(status: TimesheetStatus | string): StatusTone {
  return TIMESHEET_STATUS_TONES[status as TimesheetStatus] ?? 'muted';
}

/** Human-readable bokmål label for a ProjectBillingType value. */
export function billingTypeLabel(billingType: ProjectBillingType | string): string {
  return billingType === 'fastpris' ? 'Fastpris' : 'Timepris';
}

/** Format a live stopwatch elapsed duration ("01:23:45"), clamped at 00:00:00. */
export function formatElapsed(startedAtIso: string, nowMs: number = Date.now()): string {
  const startMs = Date.parse(startedAtIso);
  if (Number.isNaN(startMs)) return '00:00:00';
  const totalSeconds = Math.max(0, Math.floor((nowMs - startMs) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

/** Format a signed hour delta in Norwegian locale ("+1,50 t", "-2,00 t", "0,00 t"). */
export function formatSignedHours(hours: string): string {
  const hundredths = toHundredths(hours);
  if (hundredths === null) return `${hours} t`;
  const sign = hundredths > 0 ? '+' : hundredths < 0 ? '-' : '';
  const absFormatted = (Math.abs(hundredths) / 100).toLocaleString('nb-NO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${sign}${absFormatted} t`;
}

/** Format a gross margin percentage ("42,5 %") or em-dash when revenue is zero. */
export function formatMarginPercent(percent: string | null): string {
  if (percent === null) return '—';
  const hundredths = toHundredths(percent);
  if (hundredths === null) return `${percent} %`;
  const formatted = (hundredths / 100).toLocaleString('nb-NO', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
  return `${formatted} %`;
}

/** Shift an ISO date ("YYYY-MM-DD") by `deltaWeeks` weeks without local-DST drift. */
export function shiftWeekIso(isoDate: string, deltaWeeks: number): string {
  const parts = isoDate.split('-').map(Number);
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return isoDate;
  const [year, month, day] = parts;
  const dt = new Date(Date.UTC(year, month - 1, day + deltaWeeks * 7));
  const y = dt.getUTCFullYear();
  const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
  const d = String(dt.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

export interface WeeklyMatrixRow {
  key: string;
  project_id: number;
  project_code: string;
  project_name: string;
  activity: string;
  entry_kind: TimeEntryKind;
  /** Exact decimal strings for Monday (0) through Sunday (6). */
  dailyHours: [string, string, string, string, string, string, string];
  totalHours: string;
}

/**
 * Pivot Monday-Sunday day entries into matrix rows grouped by
 * `(project_id, activity, entry_kind)` using exact integer hundredths.
 */
export function buildWeeklyMatrix(days: readonly WeeklyDaySummary[]): WeeklyMatrixRow[] {
  interface MutableRow {
    key: string;
    project_id: number;
    project_code: string;
    project_name: string;
    activity: string;
    entry_kind: TimeEntryKind;
    dailyHundredths: [number, number, number, number, number, number, number];
  }

  const map = new Map<string, MutableRow>();
  for (const day of days) {
    const idx = day.weekday_index;
    if (idx < 0 || idx > 6) continue;
    for (const entry of day.entries) {
      const key = `${entry.project_id}|${entry.activity}|${entry.entry_kind}`;
      let row = map.get(key);
      if (!row) {
        row = {
          key,
          project_id: entry.project_id,
          project_code: entry.project_code,
          project_name: entry.project_name,
          activity: entry.activity,
          entry_kind: entry.entry_kind,
          dailyHundredths: [0, 0, 0, 0, 0, 0, 0],
        };
        map.set(key, row);
      }
      row.dailyHundredths[idx] += toHundredths(entry.hours) ?? 0;
    }
  }

  return Array.from(map.values())
    .sort((a, b) =>
      `${a.project_code} ${a.activity} ${a.entry_kind}`.localeCompare(
        `${b.project_code} ${b.activity} ${b.entry_kind}`,
        'nb-NO',
      ),
    )
    .map((row) => {
      const total = row.dailyHundredths.reduce((acc, v) => acc + v, 0);
      return {
        key: row.key,
        project_id: row.project_id,
        project_code: row.project_code,
        project_name: row.project_name,
        activity: row.activity,
        entry_kind: row.entry_kind,
        dailyHours: [
          fromHundredths(row.dailyHundredths[0]),
          fromHundredths(row.dailyHundredths[1]),
          fromHundredths(row.dailyHundredths[2]),
          fromHundredths(row.dailyHundredths[3]),
          fromHundredths(row.dailyHundredths[4]),
          fromHundredths(row.dailyHundredths[5]),
          fromHundredths(row.dailyHundredths[6]),
        ],
        totalHours: fromHundredths(total),
      };
    });
}

export interface ProfitabilityPortfolioSummary {
  totalRevenueNok: string;
  totalWipNok: string;
  totalCostNok: string;
  totalGrossMarginNok: string;
  grossMarginPercent: string | null;
}

/** Aggregate revenue, WIP, cost, and gross margin across projects in exact øre. */
export function summarizeProfitabilityPortfolio(
  rows: readonly ProjectProfitability[],
): ProfitabilityPortfolioSummary {
  let revenueOre = 0;
  let wipOre = 0;
  let costOre = 0;
  let marginOre = 0;
  for (const row of rows) {
    revenueOre += toHundredths(row.total_revenue_nok) ?? 0;
    wipOre += toHundredths(row.unbilled_wip_nok) ?? 0;
    costOre += toHundredths(row.total_cost_nok) ?? 0;
    marginOre += toHundredths(row.gross_margin_nok) ?? 0;
  }
  const marginPct =
    revenueOre > 0 ? fromHundredths(Math.round((marginOre * 10000) / revenueOre)) : null;
  return {
    totalRevenueNok: fromHundredths(revenueOre),
    totalWipNok: fromHundredths(wipOre),
    totalCostNok: fromHundredths(costOre),
    totalGrossMarginNok: fromHundredths(marginOre),
    grossMarginPercent: marginPct,
  };
}

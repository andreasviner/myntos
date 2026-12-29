/**
 * Pure helpers for time tracking, projects, exact durations, and re-invoicing (/timer/).
 *
 * Kept free of DOM and network calls so duration parsing, formatting, budget
 * calculations, filtering, and markup previews can be verified under Vitest.
 */

import type { TimeEntry, TimeProject } from './api';
import { currentLocale, isEnglish } from './i18n';
import { parseNorwegianAmount } from './number_parse';

export const SECONDS_PER_MINUTE = 60;
export const SECONDS_PER_HOUR = 3600;
export const MAX_DURATION_MINUTES = 24 * 60;

export type DurationLocale = 'nb' | 'en';

export type ParsedDurationErrorReason =
  | 'empty'
  | 'format'
  | 'minutes_range'
  | 'range'
  | 'too_many_decimals';

export type ParsedDurationResult =
  | {
      ok: true;
      kind: 'hhmm';
      durationMinutes: number;
      durationSeconds: number;
      display: string;
    }
  | {
      ok: true;
      kind: 'decimal';
      hours: string;
      durationSeconds: number;
      display: string;
    }
  | {
      ok: false;
      reason: ParsedDurationErrorReason;
    };

export interface BudgetProgress {
  percent: number;
  clampedPercent: number;
  overBudget: boolean;
  remaining: number;
}

/**
 * Parse a backend decimal string (e.g. "7.50" or PostgreSQL-padded "7.5000")
 * into exact integer hundredths, normalizing `-0` to `0`.
 */
export function toHundredths(value: string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const cleaned = value.trim().replace(/\s+/g, '').replace(',', '.');
  if (!/^-?\d+(?:\.\d+)?$/.test(cleaned)) return null;
  const negative = cleaned.startsWith('-');
  const unsigned = negative ? cleaned.slice(1) : cleaned;
  const [wholePart, rawFrac = ''] = unsigned.split('.');
  const trimmedFrac = rawFrac.replace(/0+$/, '');
  if (trimmedFrac.length > 2) return null;
  const cents = Number(wholePart) * 100 + Number(trimmedFrac.padEnd(2, '0'));
  if (!Number.isSafeInteger(cents)) return null;
  return negative && cents !== 0 ? -cents : cents;
}

/** Format integer hundredths back to a canonical dot-decimal string ("123.45"). */
export function fromHundredths(hundredths: number): string {
  const sign = hundredths < 0 ? '-' : '';
  const abs = Math.abs(hundredths);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, '0');
  return `${sign}${whole}.${frac}`;
}

/** Convert a 2-decimal hour string (e.g. "1.50") to exact integer seconds (0.01 h = 36 s). */
export function durationSecondsFromHours(hours: string | null | undefined): number | null {
  const hundredths = toHundredths(hours);
  return hundredths === null ? null : hundredths * 36;
}

/**
 * Format an exact duration in seconds using Norwegian (`4 t 00 min`) or English
 * (`4 h 00 min`) when whole minutes, falling back to clean 2-decimal hours
 * (`1,33 t` / `1.33 h`) when not divisible by 60 seconds.
 *
 * Matches `backend/src/myntos/domain/timer/duration.py` verbatim.
 */
export function formatDuration(seconds: number, locale?: DurationLocale): string {
  const lang: DurationLocale = locale ?? (isEnglish() ? 'en' : 'nb');
  const safe = Number.isFinite(seconds) ? Math.round(seconds) : 0;
  const sign = safe < 0 ? '-' : '';
  const abs = Math.abs(safe);
  const unit = lang === 'en' ? 'h' : 't';

  if (abs % SECONDS_PER_MINUTE === 0) {
    const totalMinutes = abs / SECONDS_PER_MINUTE;
    const hoursPart = Math.floor(totalMinutes / 60);
    const minutesPart = totalMinutes % 60;
    return `${sign}${hoursPart} ${unit} ${String(minutesPart).padStart(2, '0')} min`;
  }

  let roundedHundredths = Math.floor((abs * 100 + 1800) / SECONDS_PER_HOUR);
  if (abs > 0 && roundedHundredths === 0) {
    roundedHundredths = 1;
  }
  const dec = fromHundredths(roundedHundredths);
  return `${sign}${lang === 'en' ? dec : dec.replace('.', ',')} ${unit}`;
}

/** Resolve exact duration in seconds from a TimeEntry (preferring `duration_seconds`). */
export function durationSecondsFromEntry(
  entry: Pick<TimeEntry, 'hours' | 'duration_seconds'>,
): number {
  if (typeof entry.duration_seconds === 'number' && Number.isFinite(entry.duration_seconds)) {
    return entry.duration_seconds;
  }
  return durationSecondsFromHours(entry.hours) ?? 0;
}

/** Format a TimeEntry's duration using exact seconds when available. */
export function formatEntryDuration(
  entry: Pick<TimeEntry, 'hours' | 'duration_seconds'>,
  locale?: DurationLocale,
): string {
  return formatDuration(durationSecondsFromEntry(entry), locale);
}

/**
 * Parse user time input accepting BOTH `H:MM` / `HH:MM` (e.g. `"1:20"`, `"0:45"`,
 * `"24:00"`) and decimal hours (e.g. `"7,5"`, `"1.25"`, `"1,33"`).
 *
 * Rejects invalid formats, minutes >= 60, <= 0, > 24 hours, and > 2 decimal places.
 */
export function parseDurationInput(raw: string, locale?: DurationLocale): ParsedDurationResult {
  const text = raw.trim();
  if (!text) return { ok: false, reason: 'empty' };

  if (text.includes(':')) {
    const match = /^(\d{1,2}):(\d{2})$/.exec(text);
    if (!match) return { ok: false, reason: 'format' };
    const hoursPart = Number(match[1]);
    const minutesPart = Number(match[2]);
    if (minutesPart >= 60) return { ok: false, reason: 'minutes_range' };
    const totalMinutes = hoursPart * 60 + minutesPart;
    if (totalMinutes <= 0 || totalMinutes > MAX_DURATION_MINUTES) {
      return { ok: false, reason: 'range' };
    }
    const durationSeconds = totalMinutes * SECONDS_PER_MINUTE;
    return {
      ok: true,
      kind: 'hhmm',
      durationMinutes: totalMinutes,
      durationSeconds,
      display: formatDuration(durationSeconds, locale),
    };
  }

  const normalized = text.replace(/\s+/g, '').replace(',', '.');
  if (!/^-?\d+(?:\.\d+)?$/.test(normalized)) {
    return { ok: false, reason: 'format' };
  }
  if (normalized.startsWith('-')) {
    return { ok: false, reason: 'range' };
  }
  const [wholePart, fracPart = ''] = normalized.split('.');
  if (fracPart.length > 2) {
    return { ok: false, reason: 'too_many_decimals' };
  }
  const hundredths = Number(wholePart) * 100 + Number(fracPart.padEnd(2, '0'));
  if (!Number.isFinite(hundredths) || hundredths <= 0 || hundredths > 2400) {
    return { ok: false, reason: 'range' };
  }
  const durationSeconds = hundredths * 36;
  return {
    ok: true,
    kind: 'decimal',
    hours: fromHundredths(hundredths),
    durationSeconds,
    display: formatDuration(durationSeconds, locale),
  };
}

/**
 * Compute budget progress for a project card progress bar, or null when unbudgeted.
 * Prefers exact `totalDurationSeconds` when supplied so 1:20 entries match whole-hour budgets.
 */
export function budgetProgress(
  totalHours: string,
  budgetHours: string | null,
  totalDurationSeconds?: number,
): BudgetProgress | null {
  const budgetSeconds = durationSecondsFromHours(budgetHours);
  const totalSeconds =
    typeof totalDurationSeconds === 'number' && Number.isFinite(totalDurationSeconds)
      ? totalDurationSeconds
      : durationSecondsFromHours(totalHours);
  if (totalSeconds === null || budgetSeconds === null || budgetSeconds <= 0) return null;
  const rawPercent = Math.round((totalSeconds / budgetSeconds) * 1000) / 10;
  const rawRemaining = Math.round(((budgetSeconds - totalSeconds) / SECONDS_PER_HOUR) * 100) / 100;
  const remainingHours = rawRemaining === 0 ? 0 : rawRemaining;
  return {
    percent: rawPercent,
    clampedPercent: Math.min(100, Math.max(0, rawPercent)),
    overBudget: totalSeconds > budgetSeconds,
    remaining: remainingHours,
  };
}

/** Format a decimal hour string in the active locale ("7.50" -> "7,50 t" / "7.50 t"). */
export function formatHours(hours: string): string {
  const hundredths = toHundredths(hours);
  if (hundredths === null) return `${hours} t`;
  const formatted = (hundredths / 100).toLocaleString(currentLocale(), {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${formatted} t`;
}

/**
 * Compute re-invoiced net NOK amount from cost and markup percentage using
 * exact BigInt scaled arithmetic so preview totals match backend Decimal rounding.
 */
export function computeRebillPreview(costAmount: string, markupPercent: string): string | null {
  const normCost = parseNorwegianAmount(costAmount, {
    decimals: 2,
    emptyAsZero: false,
    allowThousandsDot: true,
    stripCurrency: true,
  });
  const markupTrim = markupPercent.trim();
  const normMarkup =
    markupTrim === ''
      ? '0'
      : parseNorwegianAmount(markupTrim, {
          decimals: 2,
          emptyAsZero: false,
          allowThousandsDot: false,
          stripCurrency: false,
        });
  const costOre = toHundredths(normCost);
  const markupBp = toHundredths(normMarkup);
  if (costOre === null || costOre <= 0 || markupBp === null || markupBp < 0) return null;
  // costOre * (10000 + markupBp) / 10000, half-up in BigInt.
  const scaled = BigInt(costOre) * BigInt(10000 + markupBp);
  const roundedOre = Number((scaled + 5000n) / 10000n);
  if (!Number.isSafeInteger(roundedOre)) return null;
  return fromHundredths(roundedOre);
}

/** Filter projects by active state and optional search substring. */
export function filterProjects(
  projects: readonly TimeProject[],
  query: string,
  showInactive: boolean,
): TimeProject[] {
  const needle = query.trim().toLowerCase();
  return projects.filter((project) => {
    if (!showInactive && !project.active) return false;
    if (!needle) return true;
    const haystack = `${project.code} ${project.name} ${project.party_name ?? ''}`.toLowerCase();
    return haystack.includes(needle);
  });
}

/** Filter time entries by optional project and unbilled-only flag. */
export function filterTimeEntries(
  entries: readonly TimeEntry[],
  options: { projectId?: number | null; unbilledOnly?: boolean },
): TimeEntry[] {
  return entries.filter((entry) => {
    if (options.projectId && entry.project_id !== options.projectId) return false;
    if (options.unbilledOnly && entry.invoiced_document_id !== null) return false;
    return true;
  });
}

export interface PortfolioTotals {
  activeProjects: number;
  unbilledHours: string;
  unbilledDurationSeconds: number;
  unbilledAmount: string;
  billedHours: string;
  billedDurationSeconds: number;
}

/** Aggregate unbilled hours, exact duration seconds, and amounts across all projects. */
export function summarizePortfolio(projects: readonly TimeProject[]): PortfolioTotals {
  let activeProjects = 0;
  let unbilledHours = 0;
  let unbilledDurationSeconds = 0;
  let unbilledAmount = 0;
  let billedHours = 0;
  let billedDurationSeconds = 0;
  for (const project of projects) {
    if (project.active) activeProjects += 1;
    unbilledHours += toHundredths(project.summary.unbilled_hours) ?? 0;
    unbilledDurationSeconds +=
      typeof project.summary.unbilled_duration_seconds === 'number'
        ? project.summary.unbilled_duration_seconds
        : (durationSecondsFromHours(project.summary.unbilled_hours) ?? 0);
    unbilledAmount += toHundredths(project.summary.unbilled_amount) ?? 0;
    billedHours += toHundredths(project.summary.billed_hours) ?? 0;
    billedDurationSeconds +=
      typeof project.summary.billed_duration_seconds === 'number'
        ? project.summary.billed_duration_seconds
        : (durationSecondsFromHours(project.summary.billed_hours) ?? 0);
  }
  return {
    activeProjects,
    unbilledHours: fromHundredths(unbilledHours),
    unbilledDurationSeconds,
    unbilledAmount: fromHundredths(unbilledAmount),
    billedHours: fromHundredths(billedHours),
    billedDurationSeconds,
  };
}

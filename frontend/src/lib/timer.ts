/**
 * Pure helpers for time tracking, projects, and re-invoicing (/timer/).
 *
 * Kept free of DOM and network calls so budget calculations, filtering,
 * formatting, and markup previews can be verified directly under Vitest.
 */

import type { TimeEntry, TimeProject } from './api';

export interface BudgetProgress {
  percent: number;
  clampedPercent: number;
  overBudget: boolean;
  remaining: number;
}

/** Parse a backend decimal string (e.g. "7.50") to exact integer hundredths. */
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

/** Format integer hundredths back to a canonical dot-decimal string ("123.45"). */
function fromHundredths(hundredths: number): string {
  const sign = hundredths < 0 ? '-' : '';
  const abs = Math.abs(hundredths);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, '0');
  return `${sign}${whole}.${frac}`;
}

/** Compute budget progress for a project card progress bar, or null when unbudgeted. */
export function budgetProgress(
  totalHours: string,
  budgetHours: string | null,
): BudgetProgress | null {
  const total = toHundredths(totalHours);
  const budget = toHundredths(budgetHours);
  if (total === null || budget === null || budget <= 0) return null;
  const rawPercent = Math.round((total / budget) * 1000) / 10;
  return {
    percent: rawPercent,
    clampedPercent: Math.min(100, Math.max(0, rawPercent)),
    overBudget: total > budget,
    remaining: Math.round((budget - total) * 100) / 10000,
  };
}

/** Format a decimal hour string in Norwegian locale ("7.50" -> "7,50 t"). */
export function formatHours(hours: string): string {
  const hundredths = toHundredths(hours);
  if (hundredths === null) return `${hours} t`;
  const formatted = (hundredths / 100).toLocaleString('nb-NO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${formatted} t`;
}

/**
 * Compute re-invoiced net NOK amount from cost and markup percentage using
 * scaled integer arithmetic so preview totals match backend Decimal rounding.
 */
export function computeRebillPreview(costAmount: string, markupPercent: string): string | null {
  const costOre = toHundredths(costAmount);
  const markupBp = toHundredths(markupPercent || '0');
  if (costOre === null || costOre <= 0 || markupBp === null || markupBp < 0) return null;
  // costOre * (10000 + markupBp) / 10000, half-up.
  const scaled = costOre * (10000 + markupBp);
  const roundedOre = Math.floor((scaled + 5000) / 10000);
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
  unbilledAmount: string;
  billedHours: string;
}

/** Aggregate unbilled hours and amounts across all projects using exact hundredths. */
export function summarizePortfolio(projects: readonly TimeProject[]): PortfolioTotals {
  let activeProjects = 0;
  let unbilledHours = 0;
  let unbilledAmount = 0;
  let billedHours = 0;
  for (const project of projects) {
    if (project.active) activeProjects += 1;
    unbilledHours += toHundredths(project.summary.unbilled_hours) ?? 0;
    unbilledAmount += toHundredths(project.summary.unbilled_amount) ?? 0;
    billedHours += toHundredths(project.summary.billed_hours) ?? 0;
  }
  return {
    activeProjects,
    unbilledHours: fromHundredths(unbilledHours),
    unbilledAmount: fromHundredths(unbilledAmount),
    billedHours: fromHundredths(billedHours),
  };
}

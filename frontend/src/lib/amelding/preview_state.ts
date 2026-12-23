/**
 * Period-bound preview and submission state machine for `/amelding/`.
 *
 * Prevents filing an A-melding for a month nobody previewed:
 * - Changing the selected year or month immediately invalidates the active
 *   preview and bumps the request generation so any slow in-flight preview
 *   response for an older period is discarded.
 * - Sending is strictly bound to the committed preview's `(year, month)` and
 *   refused if no matching preview is currently loaded.
 * - Formats the send button label with the exact previewed month and year
 *   (e.g. "Send a-melding for desember 2026" / "Submit a-melding for December 2026").
 */

import type { AmeldingPreview } from '../api';
import { MONTH_NAMES, formatPeriodLabelEn } from '../lonn';

export interface AmeldingPeriod {
  readonly year: number;
  readonly month: number;
}

export interface AmeldingPreviewToken {
  readonly gen: number;
  readonly year: number;
  readonly month: number;
}

export interface AmeldingSendContext {
  readonly writable: boolean;
  readonly systembrukerReady: boolean;
  readonly markedElsewhere: boolean;
}

export const AMELDING_DEFAULT_SEND_LABEL = 'Send a-melding til Skatteetaten';

/**
 * Format the period-specific A-melding submit button label in Norwegian Bokmål
 * (default, translated live via `payroll_hr.ts` patterns in EN mode) or English.
 */
export function formatAmeldingSendLabel(
  year: number,
  month: number,
  lang: 'nb' | 'en' = 'nb',
): string {
  if (lang === 'en') {
    return `Submit a-melding for ${formatPeriodLabelEn(year, month)}`;
  }
  const monthName = (MONTH_NAMES[month - 1] ?? `måned ${month}`).toLowerCase();
  return `Send a-melding for ${monthName} ${year}`;
}

export class AmeldingPreviewState {
  private preview: AmeldingPreview | null = null;
  private generation = 0;
  private submitting = false;

  /**
   * Clear any loaded preview and supersede all in-flight preview requests.
   * Call immediately whenever the user changes the year or month selector.
   */
  invalidate(): void {
    this.generation += 1;
    this.preview = null;
  }

  /** Start a preview request for `(year, month)`, clearing any older preview. */
  beginPreview(year: number, month: number): AmeldingPreviewToken {
    this.generation += 1;
    this.preview = null;
    return { gen: this.generation, year, month };
  }

  /** True iff `token` has not been superseded by a newer request or period change. */
  isCurrent(token: AmeldingPreviewToken): boolean {
    return token.gen === this.generation;
  }

  /**
   * Commit a preview response only if its token is still current and its
   * returned `(year, month)` matches what was requested.
   */
  commitPreview(token: AmeldingPreviewToken, preview: AmeldingPreview): boolean {
    if (!this.isCurrent(token)) return false;
    if (preview.year !== token.year || preview.month !== token.month) return false;
    this.preview = preview;
    return true;
  }

  currentPreview(): AmeldingPreview | null {
    return this.preview;
  }

  setSubmitting(active: boolean): void {
    this.submitting = active;
  }

  isSubmitting(): boolean {
    return this.submitting;
  }

  /** True iff a preview is loaded and matches the currently selected inputs. */
  matchesSelected(selectedYear: number | null, selectedMonth: number | null): boolean {
    return (
      this.preview !== null &&
      selectedYear !== null &&
      selectedMonth !== null &&
      this.preview.year === selectedYear &&
      this.preview.month === selectedMonth
    );
  }

  /** True iff the send button should be enabled for the selected period. */
  canSubmit(
    selectedYear: number | null,
    selectedMonth: number | null,
    ctx: AmeldingSendContext,
  ): boolean {
    if (this.submitting) return false;
    if (!this.matchesSelected(selectedYear, selectedMonth)) return false;
    if (this.preview === null || !this.preview.submittable) return false;
    return ctx.writable && ctx.systembrukerReady && !ctx.markedElsewhere;
  }

  /**
   * Return the exact `(year, month)` bound to the loaded preview if sending is
   * allowed for the selected inputs, or `null` when sending must be refused.
   */
  targetForSubmit(
    selectedYear: number | null,
    selectedMonth: number | null,
    ctx: AmeldingSendContext,
  ): AmeldingPeriod | null {
    if (!this.canSubmit(selectedYear, selectedMonth, ctx) || this.preview === null) {
      return null;
    }
    return { year: this.preview.year, month: this.preview.month };
  }
}

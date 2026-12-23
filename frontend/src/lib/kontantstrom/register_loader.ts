/**
 * Race-guarded loader and error formatter for the `/kontantstrom/` register.
 *
 * Rapid filter changes (year, period, direction, party, search, reset) and
 * "Load more" clicks can overlap on slow connections. A monotonic request
 * sequence guarantees that out-of-order responses or late failures from a
 * superseded filter never overwrite newer rows or flash stale errors, while
 * current filter/load failures surface clearly via `setStatus(...)`.
 */

import { ApiError } from '../api';
import { t } from '../i18n';

export function registerLoadErrorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : t(
        'Klarte ikke å laste betalingene. Prøv igjen.',
        'Could not load payments. Please try again.',
      );
}

export interface RegisterPageLoaderDeps<TEntry, TRow> {
  fetchEntries: (offset: number) => Promise<TEntry[]>;
  getLoadedEntries: () => readonly TEntry[];
  onLoaded: (entries: TEntry[], append: boolean, freshId?: number) => TRow[];
  getCurrentRows: () => TRow[];
  onError: (message: string) => void;
  onClearError?: () => void;
}

export interface RegisterLoadOptions {
  freshId?: number;
  /**
   * When true (interactive filter changes / "Load more"), current failures are
   * reported via `onError` instead of rejecting unhandled. When false (initial
   * page load or post-submit refresh), errors propagate to the caller.
   */
  surfaceError?: boolean;
}

export interface RegisterPageLoader<TRow> {
  load(append: boolean, options?: RegisterLoadOptions): Promise<TRow[]>;
}

export function createRegisterPageLoader<TEntry, TRow>(
  deps: RegisterPageLoaderDeps<TEntry, TRow>,
): RegisterPageLoader<TRow> {
  let requestSeq = 0;
  let hasActiveError = false;

  async function load(append: boolean, options: RegisterLoadOptions = {}): Promise<TRow[]> {
    const seq = ++requestSeq;
    const offset = append ? deps.getLoadedEntries().length : 0;
    const surfaceError = options.surfaceError === true;

    if (surfaceError && hasActiveError) {
      hasActiveError = false;
      deps.onClearError?.();
    }

    try {
      const entries = await deps.fetchEntries(offset);
      if (seq !== requestSeq) {
        return deps.getCurrentRows();
      }
      if (hasActiveError) {
        hasActiveError = false;
        deps.onClearError?.();
      }
      return deps.onLoaded(entries, append, options.freshId);
    } catch (error: unknown) {
      if (seq !== requestSeq) {
        return deps.getCurrentRows();
      }
      if (surfaceError) {
        hasActiveError = true;
        deps.onError(registerLoadErrorMessage(error));
        return deps.getCurrentRows();
      }
      throw error;
    }
  }

  return { load };
}

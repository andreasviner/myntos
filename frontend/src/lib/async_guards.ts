/**
 * Reusable client-side async safety helpers:
 * - `createRequestSequence`: guards year/filter switches against out-of-order
 *   responses overwriting newer selections.
 * - `refreshAfterWrite` / `refreshSafely`: keeps post-write list reloads in a
 *   separate error boundary so a committed posting is never reported as failed
 *   when a follow-up GET fails (`docs/frontend-conventions.md`).
 * - `createVisibilityPollController`: pauses background polling while the tab
 *   is hidden, resumes on `visibilitychange`, and applies exponential backoff
 *   with a consecutive-error stop limit so background tabs never keep Neon
 *   awake or hammer a failing endpoint.
 */

import { setStatus } from './dom';
import { t } from './i18n';

export interface RequestSequence {
  next(): number;
  isCurrent(ticket: number): boolean;
  invalidate(): void;
}

export function createRequestSequence(): RequestSequence {
  let current = 0;
  return {
    next() {
      current += 1;
      return current;
    },
    isCurrent(ticket: number) {
      return ticket === current;
    },
    invalidate() {
      current += 1;
    },
  };
}

export function refreshFailedNotice(successMessage?: string): string {
  const suffix = t(
    'Oversikten kunne ikke oppdateres automatisk. Last siden på nytt for å se endringen.',
    'The overview could not refresh automatically. Reload the page to see the change.',
  );
  return successMessage ? `${successMessage} ${suffix}` : suffix;
}

/**
 * Run a post-write refresh without ever throwing into the caller's write error
 * handler. Returns `true` if the refresh succeeded, `false` if it failed.
 */
export async function refreshSafely(
  refresh: () => Promise<unknown>,
  onRefreshError?: (error: unknown) => void,
): Promise<boolean> {
  try {
    await refresh();
    return true;
  } catch (error: unknown) {
    onRefreshError?.(error);
    return false;
  }
}

/**
 * Report a committed write immediately and run the follow-up refresh in an
 * isolated try/catch so a refresh error never masquerades as a failed posting.
 */
export async function refreshAfterWrite(
  refresh: () => Promise<unknown>,
  statusEl: HTMLElement | null,
  successMessage: string,
): Promise<boolean> {
  if (statusEl) setStatus(statusEl, successMessage, 'ok');
  return refreshSafely(refresh, () => {
    if (statusEl) setStatus(statusEl, refreshFailedNotice(successMessage), 'ok');
  });
}

export interface VisibilityPollOptions {
  baseIntervalMs: number;
  maxIntervalMs?: number;
  maxConsecutiveErrors?: number;
  hasWork: () => boolean;
  poll: () => Promise<void>;
  onError?: (error: unknown, consecutiveErrors: number) => void;
  onStopped?: (error: unknown) => void;
}

export interface VisibilityPollController {
  schedule(): void;
  stop(): void;
  triggerNow(): void;
  destroy(): void;
}

export function createVisibilityPollController(
  options: VisibilityPollOptions,
): VisibilityPollController {
  const maxIntervalMs = options.maxIntervalMs ?? Math.max(options.baseIntervalMs * 16, 30_000);
  const maxConsecutiveErrors = options.maxConsecutiveErrors ?? 5;

  let timer: number | null = null;
  let inFlight = false;
  let consecutiveErrors = 0;
  let stoppedOnErrors = false;
  let active = false;
  let destroyed = false;

  const clearTimer = (): void => {
    if (timer !== null) {
      window.clearTimeout(timer);
      timer = null;
    }
  };

  const nextDelayMs = (): number => {
    if (consecutiveErrors <= 0) return options.baseIntervalMs;
    const factor = 2 ** Math.min(consecutiveErrors, 10);
    return Math.min(maxIntervalMs, options.baseIntervalMs * factor);
  };

  const isDocumentHidden = (): boolean =>
    typeof document !== 'undefined' && Boolean(document.hidden);

  const armNext = (): void => {
    clearTimer();
    if (destroyed || !active || stoppedOnErrors || inFlight) return;
    if (!options.hasWork()) {
      active = false;
      return;
    }
    if (isDocumentHidden()) return;
    timer = window.setTimeout(() => {
      timer = null;
      void runTick();
    }, nextDelayMs());
  };

  const runTick = async (): Promise<void> => {
    if (destroyed || inFlight || !active) return;
    if (!options.hasWork()) {
      active = false;
      clearTimer();
      return;
    }
    if (isDocumentHidden()) return;

    inFlight = true;
    try {
      await options.poll();
      consecutiveErrors = 0;
      stoppedOnErrors = false;
    } catch (error: unknown) {
      consecutiveErrors += 1;
      options.onError?.(error, consecutiveErrors);
      if (consecutiveErrors >= maxConsecutiveErrors) {
        stoppedOnErrors = true;
        active = false;
        clearTimer();
        options.onStopped?.(error);
        return;
      }
    } finally {
      inFlight = false;
    }
    armNext();
  };

  const onVisibilityChange = (): void => {
    if (destroyed || !active || stoppedOnErrors) return;
    if (isDocumentHidden()) {
      clearTimer();
    } else if (options.hasWork() && !inFlight) {
      void runTick();
    }
  };

  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', onVisibilityChange);
  }

  return {
    schedule() {
      if (destroyed) return;
      if (!options.hasWork()) {
        active = false;
        clearTimer();
        return;
      }
      stoppedOnErrors = false;
      active = true;
      armNext();
    },
    stop() {
      active = false;
      consecutiveErrors = 0;
      stoppedOnErrors = false;
      clearTimer();
    },
    triggerNow() {
      if (destroyed) return;
      consecutiveErrors = 0;
      stoppedOnErrors = false;
      active = options.hasWork();
      clearTimer();
      if (active) void runTick();
    },
    destroy() {
      destroyed = true;
      active = false;
      clearTimer();
      if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
        document.removeEventListener('visibilitychange', onVisibilityChange);
      }
    },
  };
}

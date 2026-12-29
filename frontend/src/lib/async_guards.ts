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

/**
 * Execute an async refresh under a monotonic `RequestSequence`.
 * Stale resolutions and stale rejections are silently discarded so rapid
 * filter or week switches cannot overwrite newer UI state. Unless
 * `throwOnError` is true (e.g. initial mount / `refreshAfterWrite`), latest
 * errors are forwarded to `onError` and swallowed to prevent unhandled
 * rejections from `void refresh()` event handlers.
 */
export async function runLatest<T>(
  seq: RequestSequence,
  load: () => Promise<T>,
  onResult: (value: T) => void,
  onError?: (error: unknown) => void,
  throwOnError = false,
): Promise<void> {
  const ticket = seq.next();
  try {
    const value = await load();
    if (seq.isCurrent(ticket)) onResult(value);
  } catch (error: unknown) {
    if (!seq.isCurrent(ticket)) return;
    if (throwOnError) throw error;
    onError?.(error);
  }
}

/**
 * Return the latest government filing (MVA return / skattemelding) that should
 * auto-poll for Skatteetaten's receipt/answer on load, or null when polling
 * must not start automatically.
 */
export function latestSentFilingToAutoPoll<T extends { status: string }>(
  filings: readonly T[],
  governmentLoggedIn: boolean,
  mayWrite: boolean,
): T | null {
  if (!mayWrite || !governmentLoggedIn) return null;
  const latest = filings[0];
  if (latest === undefined || latest.status !== 'sendt') return null;
  return latest;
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
  let generation = 0;
  let inFlightGeneration: number | null = null;
  let consecutiveErrors = 0;
  let stoppedOnErrors = false;
  let active = false;
  let destroyed = false;

  const isInFlight = (): boolean => inFlightGeneration !== null && inFlightGeneration === generation;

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
    if (destroyed || !active || stoppedOnErrors || isInFlight()) return;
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
    if (destroyed || isInFlight() || !active) return;
    if (!options.hasWork()) {
      active = false;
      clearTimer();
      return;
    }
    if (isDocumentHidden()) return;

    const runGen = generation;
    inFlightGeneration = runGen;
    try {
      await options.poll();
      if (destroyed || runGen !== generation || !active) return;
      consecutiveErrors = 0;
      stoppedOnErrors = false;
    } catch (error: unknown) {
      if (destroyed || runGen !== generation || !active) return;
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
      if (inFlightGeneration === runGen) inFlightGeneration = null;
    }
    if (destroyed || runGen !== generation || !active) return;
    armNext();
  };

  const onVisibilityChange = (): void => {
    if (destroyed || !active || stoppedOnErrors) return;
    if (isDocumentHidden()) {
      clearTimer();
    } else if (options.hasWork() && !isInFlight()) {
      if (consecutiveErrors > 0) armNext();
      else void runTick();
    }
  };

  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', onVisibilityChange);
  }

  return {
    schedule() {
      if (destroyed) return;
      if (!options.hasWork()) {
        generation += 1;
        active = false;
        clearTimer();
        return;
      }
      if (stoppedOnErrors) {
        consecutiveErrors = 0;
        stoppedOnErrors = false;
      }
      active = true;
      armNext();
    },
    stop() {
      generation += 1;
      active = false;
      consecutiveErrors = 0;
      stoppedOnErrors = false;
      clearTimer();
    },
    triggerNow() {
      if (destroyed) return;
      generation += 1;
      consecutiveErrors = 0;
      stoppedOnErrors = false;
      active = options.hasWork();
      clearTimer();
      if (active) void runTick();
    },
    destroy() {
      destroyed = true;
      generation += 1;
      active = false;
      clearTimer();
      if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
        document.removeEventListener('visibilitychange', onVisibilityChange);
      }
    },
  };
}

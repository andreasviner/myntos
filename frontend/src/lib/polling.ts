/**
 * Reusable cancellable status poller for asynchronous government receipts and
 * status updates (MVA kvittering, Skattemelding tilbakemelding, Årsregnskap
 * receipt, A-melding A03).
 *
 * Polls on a fixed interval up to a bounded number of attempts, stopping
 * immediately when `isDone(result)` returns true, when a terminal auth or
 * tenant error arrives (401, 403, 409, or `WrongCompanyError`), or when
 * `stop()` is called (for example on period/year change or `pagehide`).
 *
 * A monotonically increasing generation counter ensures that an in-flight
 * promise resolving after `stop()` or a newer `start()` can never invoke
 * callbacks or schedule further timers.
 */

import { ApiError, WrongCompanyError } from './api';
import { reportUnexpectedError } from './clienterrors';

export const DEFAULT_POLL_INTERVAL_MS = 3500;
export const DEFAULT_POLL_MAX_ATTEMPTS = 9;

export interface StatusPollOptions<T> {
  /** Async function invoked on each poll attempt. */
  poll: () => Promise<T>;
  /** Return true once the polled record has reached a resolved state. */
  isDone: (result: T) => boolean;
  /** Called once when `isDone(result)` returns true (never after `stop()`). */
  onDone?: (result: T) => void | Promise<void>;
  /** Called after each intermediate (not-yet-done) poll response. */
  onProgress?: (result: T, attempt: number, maxAttempts: number) => void;
  /** Called if `maxAttempts` finish without `isDone` returning true. */
  onTimeout?: () => void;
  /** Called when polling stops immediately due to a terminal error. */
  onError?: (error: unknown) => void;
  /** Delay between attempts in milliseconds (default 3500 ms). */
  intervalMs?: number;
  /** Delay before the first attempt in milliseconds (default `intervalMs`). */
  initialDelayMs?: number;
  /** Maximum number of attempts before timing out (default 9, ~31.5 s). */
  maxAttempts?: number;
  /** Custom terminal-error predicate. Defaults to `isTerminalPollError`. */
  isTerminalError?: (error: unknown) => boolean;
}

export interface StatusPoller {
  /** Start a new polling loop, automatically cancelling any previous run. */
  start: <T>(options: StatusPollOptions<T>) => void;
  /** Cancel any scheduled timer and invalidate any in-flight attempt. */
  stop: () => void;
  /** True while actively waiting or polling. */
  readonly active: boolean;
}

/**
 * Auth, permission, conflict, or tenant-mismatch errors mean further polling
 * will keep failing until the user acts, so stop immediately instead of
 * hammering the API. Transient 5xx / network errors return false so polling
 * retries up to `maxAttempts`.
 */
export function isTerminalPollError(error: unknown): boolean {
  if (error instanceof WrongCompanyError) return true;
  if (error instanceof ApiError) {
    return error.status === 401 || error.status === 403 || error.status === 409;
  }
  return false;
}

/** Create a reusable controller for cancellable status polling. */
export function createStatusPoller(): StatusPoller {
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let visibilityHandler: (() => void) | null = null;
  let running = false;

  const isDocumentHidden = (): boolean =>
    typeof document !== 'undefined' && Boolean(document.hidden);

  const clearTimer = (): void => {
    if (timer !== null) {
      globalThis.clearTimeout(timer);
      timer = null;
    }
  };

  const clearVisibility = (): void => {
    if (
      visibilityHandler !== null &&
      typeof document !== 'undefined' &&
      typeof document.removeEventListener === 'function'
    ) {
      document.removeEventListener('visibilitychange', visibilityHandler);
    }
    visibilityHandler = null;
  };

  const stop = (): void => {
    generation += 1;
    running = false;
    clearTimer();
    clearVisibility();
  };

  const start = <T>(options: StatusPollOptions<T>): void => {
    stop();
    const maxAttempts = options.maxAttempts ?? DEFAULT_POLL_MAX_ATTEMPTS;
    if (maxAttempts <= 0) return;

    const intervalMs = options.intervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    const initialDelayMs = options.initialDelayMs ?? intervalMs;
    const terminalCheck = options.isTerminalError ?? isTerminalPollError;
    const runId = generation;
    let attempt = 0;
    running = true;

    const waitForVisible = (): void => {
      if (runId !== generation || !running) return;
      clearTimer();
      clearVisibility();
      if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') {
        void tick();
        return;
      }
      visibilityHandler = () => {
        if (runId !== generation || !running) {
          clearVisibility();
          return;
        }
        if (!isDocumentHidden()) {
          clearVisibility();
          void tick();
        }
      };
      document.addEventListener('visibilitychange', visibilityHandler);
    };

    const schedule = (delayMs: number): void => {
      if (runId !== generation || !running) return;
      clearTimer();
      clearVisibility();
      if (isDocumentHidden()) {
        waitForVisible();
        return;
      }
      const safeDelay = Number.isFinite(delayMs) ? Math.max(0, delayMs) : 0;
      timer = globalThis.setTimeout(() => {
        timer = null;
        if (runId !== generation || !running) return;
        if (isDocumentHidden()) {
          waitForVisible();
          return;
        }
        void tick();
      }, safeDelay);
    };

    const tick = async (): Promise<void> => {
      if (runId !== generation || !running) return;
      if (isDocumentHidden()) {
        waitForVisible();
        return;
      }
      attempt += 1;
      let result: T;
      let succeeded = false;
      try {
        result = await options.poll();
        succeeded = true;
      } catch (error: unknown) {
        if (runId !== generation || !running) return;
        if (terminalCheck(error)) {
          running = false;
          clearTimer();
          clearVisibility();
          try {
            options.onError?.(error);
          } catch (callbackError: unknown) {
            reportUnexpectedError(callbackError);
          }
          return;
        }
      }
      if (runId !== generation || !running) return;
      if (succeeded) {
        if (options.isDone(result!)) {
          running = false;
          clearTimer();
          clearVisibility();
          try {
            await options.onDone?.(result!);
          } catch (callbackError: unknown) {
            reportUnexpectedError(callbackError);
          }
          return;
        }
        try {
          options.onProgress?.(result!, attempt, maxAttempts);
        } catch (callbackError: unknown) {
          reportUnexpectedError(callbackError);
        }
      }
      if (runId !== generation || !running) return;
      if (attempt >= maxAttempts) {
        running = false;
        clearTimer();
        clearVisibility();
        try {
          options.onTimeout?.();
        } catch (callbackError: unknown) {
          reportUnexpectedError(callbackError);
        }
        return;
      }
      schedule(intervalMs);
    };

    schedule(initialDelayMs);
  };

  return {
    start,
    stop,
    get active(): boolean {
      return running;
    },
  };
}

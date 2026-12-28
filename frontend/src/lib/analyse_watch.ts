/**
 * Following a piece of KI's background work: asked every few seconds while it
 * goes, never while the page is hidden, and never after it has ended. The
 * database sleeps when nobody asks it anything, so nothing here may keep on.
 */

import type { AnalysisRun } from './api';

/** How often the page asks how far the reading has come: a few seconds, as the contract says. */
export const READING_POLL_MS = 3000;

/** A long job is asked about more seldom: every `ms` after that many answers. */
const SLOWER: ReadonlyArray<{ after: number; ms: number }> = [
  { after: 120, ms: 6000 },
  { after: 40, ms: READING_POLL_MS },
];

/** The pause before the next question, when `answers` have come already. */
export function pollPause(interval: number, answers: number): number {
  const slower = SLOWER.find(({ after }) => answers >= after);
  return Math.max(interval, slower?.ms ?? 0);
}

/**
 * Consecutive failed polls before the page stops asking. A network that is
 * gone, or a run that is suddenly not there, is no reason to keep a timer
 * going for as long as the tab is open, and nothing about it is alarming
 * enough to say: the figures on the page are still right.
 */
export const READING_POLL_GIVE_UP = 5;

export function isGoing(status: AnalysisRun['status']): boolean {
  return status === 'queued' || status === 'running';
}

export interface Visibility {
  hidden(): boolean;
  /** Calls `listener` whenever the page is hidden or shown again; returns how to stop. */
  onChange(listener: () => void): () => void;
}

export interface Timers {
  set(callback: () => void, ms: number): unknown;
  clear(handle: unknown): void;
}

export function documentVisibility(doc: Document = document): Visibility {
  return {
    hidden: () => doc.visibilityState === 'hidden',
    onChange: (listener) => {
      doc.addEventListener('visibilitychange', listener);
      return () => doc.removeEventListener('visibilitychange', listener);
    },
  };
}

const windowTimers: Timers = {
  set: (callback, ms) => window.setTimeout(callback, ms),
  clear: (handle) => window.clearTimeout(handle as number),
};

export interface WatchOptions<
  TRun extends Pick<AnalysisRun, 'status' | 'done' | 'total'> = Pick<
    AnalysisRun,
    'status' | 'done' | 'total'
  >,
> {
  /** `GET …/analyse/kjoringer/{id}` for the run being watched. */
  fetchRun: () => Promise<TRun>;
  /** Each answer while the run is still going. */
  onProgress: (run: TRun) => void;
  /**
   * Once, when the run has ended: its status (or null when the page gave up
   * asking) and the final run payload if one arrived.
   */
  onEnd: (status: AnalysisRun['status'] | null, run?: TRun) => void;
  interval?: number;
  timers?: Timers;
  visibility?: Visibility;
}

/**
 * Polls a KI run every few seconds until it ends, and returns how to stop.
 * Reading a thousand documents takes hours, so a long run is asked about less.
 *
 * Paused while the page is hidden, because a tab left open in the background
 * for a day should not ask the server every three seconds for it; asked at
 * once when the page is shown again, since that is when someone looks. One
 * request at a time: a slow answer is waited for, never overtaken.
 */
export function watchReading<
  TRun extends Pick<AnalysisRun, 'status' | 'done' | 'total'> = Pick<
    AnalysisRun,
    'status' | 'done' | 'total'
  >,
>(options: WatchOptions<TRun>): () => void {
  const interval = options.interval ?? READING_POLL_MS;
  const timers = options.timers ?? windowTimers;
  const visibility = options.visibility ?? documentVisibility();
  let timer: unknown = null;
  let stopped = false;
  let inFlight = false;
  let errors = 0;
  let answers = 0;

  function clearTimer(): void {
    if (timer !== null) timers.clear(timer);
    timer = null;
  }

  function schedule(): void {
    clearTimer();
    if (stopped || visibility.hidden()) return;
    timer = timers.set(() => void tick(), pollPause(interval, answers));
  }

  function end(status: AnalysisRun['status'] | null, run?: TRun): void {
    stop();
    options.onEnd(status, run);
  }

  async function tick(): Promise<void> {
    timer = null;
    // Hidden: the visibility listener asks again when the page is shown.
    if (stopped || inFlight || visibility.hidden()) return;
    inFlight = true;
    try {
      const run = await options.fetchRun();
      errors = 0;
      answers += 1;
      if (stopped) return;
      if (!isGoing(run.status)) {
        end(run.status, run);
        return;
      }
      options.onProgress(run);
    } catch {
      if (stopped) return;
      errors += 1;
      if (errors >= READING_POLL_GIVE_UP) {
        end(null);
        return;
      }
    } finally {
      inFlight = false;
    }
    schedule();
  }

  const unsubscribe = visibility.onChange(() => {
    if (stopped) return;
    clearTimer();
    if (!visibility.hidden()) void tick();
  });

  function stop(): void {
    stopped = true;
    clearTimer();
    unsubscribe();
  }

  schedule();
  return stop;
}

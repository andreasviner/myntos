import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, WrongCompanyError } from './api';
import {
  createStatusPoller,
  DEFAULT_POLL_INTERVAL_MS,
  DEFAULT_POLL_MAX_ATTEMPTS,
  isTerminalPollError,
} from './polling';

describe('isTerminalPollError', () => {
  it('treats 401, 403, 409 and WrongCompanyError as terminal', () => {
    expect(isTerminalPollError(new ApiError(401, 'ikke innlogget', null))).toBe(true);
    expect(isTerminalPollError(new ApiError(403, 'ingen tilgang', null))).toBe(true);
    expect(isTerminalPollError(new ApiError(409, 'logg inn med ID-porten', null))).toBe(true);
    expect(isTerminalPollError(new ApiError(409, 'konflikt', 'already_done'))).toBe(true);
    expect(isTerminalPollError(new WrongCompanyError('feil selskap', 1, 2))).toBe(true);
  });

  it('treats 5xx, network errors, and generic errors as transient', () => {
    expect(isTerminalPollError(new ApiError(502, 'Altinn svarte ikke', null))).toBe(false);
    expect(isTerminalPollError(new ApiError(503, 'utilgjengelig', null))).toBe(false);
    expect(isTerminalPollError(new ApiError(0, 'nettverk', 'network'))).toBe(false);
    expect(isTerminalPollError(new Error('timeout'))).toBe(false);
  });
});

describe('createStatusPoller', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('polls on interval until isDone returns true, invoking onProgress and onDone', async () => {
    const poller = createStatusPoller();
    const statuses = ['sendt', 'sendt', 'mottatt'];
    let idx = 0;
    const poll = vi.fn(async () => ({ status: statuses[idx++] ?? 'mottatt' }));
    const onProgress = vi.fn();
    const onDone = vi.fn();
    const onTimeout = vi.fn();
    const onError = vi.fn();

    poller.start({
      poll,
      isDone: (r) => r.status === 'mottatt',
      onProgress,
      onDone,
      onTimeout,
      onError,
    });

    expect(poller.active).toBe(true);
    expect(poll).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(DEFAULT_POLL_INTERVAL_MS);
    expect(poll).toHaveBeenCalledTimes(1);
    expect(onProgress).toHaveBeenCalledWith({ status: 'sendt' }, 1, DEFAULT_POLL_MAX_ATTEMPTS);
    expect(onDone).not.toHaveBeenCalled();
    expect(poller.active).toBe(true);

    await vi.advanceTimersByTimeAsync(DEFAULT_POLL_INTERVAL_MS);
    expect(poll).toHaveBeenCalledTimes(2);
    expect(onProgress).toHaveBeenCalledWith({ status: 'sendt' }, 2, DEFAULT_POLL_MAX_ATTEMPTS);

    await vi.advanceTimersByTimeAsync(DEFAULT_POLL_INTERVAL_MS);
    expect(poll).toHaveBeenCalledTimes(3);
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onDone).toHaveBeenCalledWith({ status: 'mottatt' });
    expect(onTimeout).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
    expect(poller.active).toBe(false);

    // No further polls after completion.
    await vi.advanceTimersByTimeAsync(DEFAULT_POLL_INTERVAL_MS * 5);
    expect(poll).toHaveBeenCalledTimes(3);
  });

  it('stops after maxAttempts and invokes onTimeout', async () => {
    const poller = createStatusPoller();
    const poll = vi.fn(async () => ({ status: 'sendt' }));
    const onDone = vi.fn();
    const onTimeout = vi.fn();

    poller.start({
      poll,
      isDone: (r) => r.status === 'mottatt',
      onDone,
      onTimeout,
      intervalMs: 1000,
      maxAttempts: 3,
    });

    await vi.advanceTimersByTimeAsync(3000);
    expect(poll).toHaveBeenCalledTimes(3);
    expect(onDone).not.toHaveBeenCalled();
    expect(onTimeout).toHaveBeenCalledTimes(1);
    expect(poller.active).toBe(false);

    await vi.advanceTimersByTimeAsync(5000);
    expect(poll).toHaveBeenCalledTimes(3);
  });

  it('stops immediately on terminal 401/403/409 errors and notifies onError', async () => {
    for (const status of [401, 403, 409]) {
      const poller = createStatusPoller();
      const err = new ApiError(status, 'stopp', null);
      const poll = vi.fn(async () => {
        throw err;
      });
      const onError = vi.fn();
      const onTimeout = vi.fn();

      poller.start({
        poll,
        isDone: () => false,
        onError,
        onTimeout,
        intervalMs: 500,
        maxAttempts: 5,
      });

      await vi.advanceTimersByTimeAsync(500);
      expect(poll).toHaveBeenCalledTimes(1);
      expect(onError).toHaveBeenCalledWith(err);
      expect(onTimeout).not.toHaveBeenCalled();
      expect(poller.active).toBe(false);

      await vi.advanceTimersByTimeAsync(5000);
      expect(poll).toHaveBeenCalledTimes(1);
    }
  });

  it('retries across transient 502/network errors until success or maxAttempts', async () => {
    const poller = createStatusPoller();
    let count = 0;
    const poll = vi.fn(async () => {
      count += 1;
      if (count === 1) throw new ApiError(502, 'Altinn svarte ikke', null);
      if (count === 2) throw new ApiError(0, 'nettverk', 'network');
      return { status: 'mottatt' };
    });
    const onDone = vi.fn();
    const onError = vi.fn();

    poller.start({
      poll,
      isDone: (r) => r.status === 'mottatt',
      onDone,
      onError,
      intervalMs: 1000,
      maxAttempts: 4,
    });

    await vi.advanceTimersByTimeAsync(3000);
    expect(poll).toHaveBeenCalledTimes(3);
    expect(onError).not.toHaveBeenCalled();
    expect(onDone).toHaveBeenCalledWith({ status: 'mottatt' });
    expect(poller.active).toBe(false);
  });

  it('ignores stale in-flight resolution when stop() is called before promise settles', async () => {
    const poller = createStatusPoller();
    const deferred: { resolve?: (value: { status: string }) => void } = {};
    const poll = vi.fn(
      () =>
        new Promise<{ status: string }>((resolve) => {
          deferred.resolve = resolve;
        }),
    );
    const onDone = vi.fn();
    const onProgress = vi.fn();
    const onTimeout = vi.fn();

    poller.start({
      poll,
      isDone: (r) => r.status === 'mottatt',
      onDone,
      onProgress,
      onTimeout,
      initialDelayMs: 0,
      intervalMs: 1000,
      maxAttempts: 5,
    });

    await vi.advanceTimersByTimeAsync(0);
    expect(poll).toHaveBeenCalledTimes(1);
    expect(poller.active).toBe(true);

    // Cancel while request is still in flight (e.g. user switched period/year).
    poller.stop();
    expect(poller.active).toBe(false);

    // Late resolution must be ignored completely.
    deferred.resolve?.({ status: 'mottatt' });
    await Promise.resolve();
    await Promise.resolve();

    expect(onDone).not.toHaveBeenCalled();
    expect(onProgress).not.toHaveBeenCalled();
    expect(onTimeout).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(5000);
    expect(poll).toHaveBeenCalledTimes(1);
  });

  it('ignores stale in-flight rejection after stop()', async () => {
    const poller = createStatusPoller();
    const deferred: { reject?: (reason: unknown) => void } = {};
    const poll = vi.fn(
      () =>
        new Promise<{ status: string }>((_resolve, reject) => {
          deferred.reject = reject;
        }),
    );
    const onError = vi.fn();

    poller.start({
      poll,
      isDone: () => false,
      onError,
      initialDelayMs: 0,
      intervalMs: 1000,
    });

    await vi.advanceTimersByTimeAsync(0);
    poller.stop();
    deferred.reject?.(new ApiError(409, 'utløpt', null));
    await Promise.resolve();
    await Promise.resolve();

    expect(onError).not.toHaveBeenCalled();
  });

  it('cancels an earlier run automatically when start() is called again', async () => {
    const poller = createStatusPoller();
    const deferred: { resolve?: (value: { id: number }) => void } = {};
    const firstDone = vi.fn();
    const secondDone = vi.fn();

    poller.start({
      poll: () =>
        new Promise<{ id: number }>((resolve) => {
          deferred.resolve = resolve;
        }),
      isDone: () => true,
      onDone: firstDone,
      initialDelayMs: 0,
    });

    await vi.advanceTimersByTimeAsync(0);

    poller.start({
      poll: async () => ({ id: 2 }),
      isDone: () => true,
      onDone: secondDone,
      initialDelayMs: 500,
    });

    // First run finishes late and must be dropped.
    deferred.resolve?.({ id: 1 });
    await Promise.resolve();
    expect(firstDone).not.toHaveBeenCalled();

    // Second run completes cleanly.
    await vi.advanceTimersByTimeAsync(500);
    expect(secondDone).toHaveBeenCalledWith({ id: 2 });
    expect(poller.active).toBe(false);
  });

  it('pauses while document.hidden is true and resumes on visibilitychange, cleaning up on stop()', async () => {
    const listeners = new Map<string, Set<() => void>>();
    const mockDoc = {
      hidden: true,
      addEventListener(type: string, fn: () => void) {
        if (!listeners.has(type)) listeners.set(type, new Set());
        listeners.get(type)!.add(fn);
      },
      removeEventListener(type: string, fn: () => void) {
        listeners.get(type)?.delete(fn);
      },
      dispatchVisibility(hidden: boolean) {
        this.hidden = hidden;
        for (const fn of [...(listeners.get('visibilitychange') ?? [])]) fn();
      },
    };
    vi.stubGlobal('document', mockDoc);

    try {
      const poller = createStatusPoller();
      const poll = vi.fn(async () => ({ status: 'mottatt' }));
      const onDone = vi.fn();

      poller.start({
        poll,
        isDone: (r) => r.status === 'mottatt',
        onDone,
        initialDelayMs: 500,
        intervalMs: 1000,
      });

      await vi.advanceTimersByTimeAsync(5000);
      expect(poll).not.toHaveBeenCalled();

      mockDoc.dispatchVisibility(false);
      await Promise.resolve();
      await Promise.resolve();
      expect(poll).toHaveBeenCalledTimes(1);
      expect(onDone).toHaveBeenCalledTimes(1);
      expect(listeners.get('visibilitychange')?.size ?? 0).toBe(0);

      // Starting while hidden and stopping cleans up the visibilitychange listener.
      mockDoc.hidden = true;
      poller.start({ poll, isDone: () => false, initialDelayMs: 500 });
      expect(listeners.get('visibilitychange')?.size).toBe(1);
      poller.stop();
      expect(listeners.get('visibilitychange')?.size).toBe(0);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('catches throwing onError and onTimeout callbacks without leaking unhandled rejections', async () => {
    const poller = createStatusPoller();
    poller.start({
      poll: async () => {
        throw new ApiError(401, 'expired', null);
      },
      isDone: () => false,
      onError: () => {
        throw new Error('boom in onError');
      },
      initialDelayMs: 0,
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(poller.active).toBe(false);

    poller.start({
      poll: async () => ({ status: 'sendt' }),
      isDone: () => false,
      onTimeout: () => {
        throw new Error('boom in onTimeout');
      },
      initialDelayMs: 0,
      intervalMs: 100,
      maxAttempts: 1,
    });
    await vi.advanceTimersByTimeAsync(0);
    expect(poller.active).toBe(false);
  });
});

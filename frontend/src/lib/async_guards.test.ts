import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  createRequestSequence,
  createVisibilityPollController,
  refreshAfterWrite,
} from './async_guards';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('createRequestSequence', () => {
  it('marks older tickets stale once a newer request starts or sequence is invalidated', () => {
    const seq = createRequestSequence();
    const t2026 = seq.next();
    expect(seq.isCurrent(t2026)).toBe(true);

    const t2027 = seq.next();
    expect(seq.isCurrent(t2026)).toBe(false);
    expect(seq.isCurrent(t2027)).toBe(true);

    seq.invalidate();
    expect(seq.isCurrent(t2027)).toBe(false);
  });
});

describe('refreshAfterWrite', () => {
  it('keeps the committed write as ok and appends a gentle refresh notice when list refresh fails', async () => {
    const statusEl = {
      textContent: '',
      className: '',
      dataset: {} as Record<string, string>,
      hidden: true,
    } as unknown as HTMLElement;

    const ok = await refreshAfterWrite(
      async () => {
        throw new Error('503 temporary outage');
      },
      statusEl,
      'Bilaget ble bokført.',
    );

    expect(ok).toBe(false);
    expect(statusEl.hidden).toBe(false);
    expect(statusEl.dataset.tone).toBe('ok');
    expect(statusEl.textContent).toContain('Bilaget ble bokført.');
    expect(statusEl.textContent).toContain('Last siden på nytt');
  });
});

describe('createVisibilityPollController', () => {
  it('pauses while document.hidden is true, resumes on visibilitychange, backs off on error, and stops after max errors', async () => {
    vi.useFakeTimers();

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
        for (const fn of listeners.get('visibilitychange') ?? []) fn();
      },
    };
    vi.stubGlobal('document', mockDoc);
    vi.stubGlobal('window', {
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });

    let shouldFail = false;
    const poll = vi.fn(async () => {
      if (shouldFail) throw new Error('network down');
    });
    const onError = vi.fn();
    const onStopped = vi.fn();

    const ctrl = createVisibilityPollController({
      baseIntervalMs: 1000,
      maxIntervalMs: 8000,
      maxConsecutiveErrors: 3,
      hasWork: () => true,
      poll,
      onError,
      onStopped,
    });

    // Hidden tab: schedule() must NOT fire any requests while hidden.
    ctrl.schedule();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(poll).not.toHaveBeenCalled();

    // Tab becomes visible -> triggers immediate poll, then polls at baseIntervalMs (1000 ms).
    mockDoc.dispatchVisibility(false);
    await Promise.resolve();
    expect(poll).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);
    expect(poll).toHaveBeenCalledTimes(2);

    // Tab hidden again -> pauses immediately.
    mockDoc.dispatchVisibility(true);
    await vi.advanceTimersByTimeAsync(5000);
    expect(poll).toHaveBeenCalledTimes(2);

    // Errors apply exponential backoff (2000ms, 4000ms) and stop permanently at 3 consecutive errors.
    shouldFail = true;
    mockDoc.dispatchVisibility(false); // immediate tick -> error #1
    await Promise.resolve();
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onStopped).not.toHaveBeenCalled();

    // At +1000ms nothing fires (backoff is 2000ms)
    await vi.advanceTimersByTimeAsync(1000);
    expect(onError).toHaveBeenCalledTimes(1);

    // At +2000ms total -> error #2 (next backoff 4000ms)
    await vi.advanceTimersByTimeAsync(1000);
    expect(onError).toHaveBeenCalledTimes(2);

    // At +4000ms -> error #3 -> stops and invokes onStopped
    await vi.advanceTimersByTimeAsync(4000);
    expect(onError).toHaveBeenCalledTimes(3);
    expect(onStopped).toHaveBeenCalledTimes(1);

    // No further polling after stopping
    await vi.advanceTimersByTimeAsync(30_000);
    expect(onError).toHaveBeenCalledTimes(3);

    ctrl.destroy();
  });
});

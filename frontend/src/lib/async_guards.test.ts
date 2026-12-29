import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  createRequestSequence,
  createVisibilityPollController,
  latestSentFilingToAutoPoll,
  refreshAfterWrite,
  runLatest,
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

describe('runLatest', () => {
  it('discards out-of-order resolutions and stale rejections, while surfacing latest errors', async () => {
    const seq = createRequestSequence();
    let resolveFirst!: (value: string) => void;
    let resolveSecond!: (value: string) => void;
    const applied: string[] = [];
    const errors: unknown[] = [];

    const p1 = runLatest(
      seq,
      () => new Promise<string>((r) => (resolveFirst = r)),
      (v) => applied.push(v),
      (e) => errors.push(e),
    );
    const p2 = runLatest(
      seq,
      () => new Promise<string>((r) => (resolveSecond = r)),
      (v) => applied.push(v),
      (e) => errors.push(e),
    );

    resolveSecond('week-2');
    await p2;
    resolveFirst('week-1');
    await p1;
    expect(applied).toEqual(['week-2']);
    expect(errors).toEqual([]);

    let rejectStale!: (reason: unknown) => void;
    const p3 = runLatest(
      seq,
      () => new Promise<string>((_res, rej) => (rejectStale = rej)),
      (v) => applied.push(v),
      (e) => errors.push(e),
    );
    seq.invalidate();
    rejectStale(new Error('stale failure'));
    await p3;
    expect(errors).toEqual([]);

    await runLatest(
      seq,
      async () => {
        throw new Error('latest failure');
      },
      (v) => applied.push(v),
      (e) => errors.push(e),
    );
    expect(errors).toHaveLength(1);
    expect((errors[0] as Error).message).toBe('latest failure');

    await expect(
      runLatest(
        seq,
        async () => {
          throw new Error('mount failure');
        },
        (v) => applied.push(v),
        (e) => errors.push(e),
        true,
      ),
    ).rejects.toThrow('mount failure');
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

  it('ignores stale in-flight poll errors after stop() and respects backoff on visibility regain', async () => {
    vi.useFakeTimers();

    const listeners = new Map<string, Set<() => void>>();
    const mockDoc = {
      hidden: false,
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

    let rejectStale!: (reason: unknown) => void;
    let call = 0;
    const poll = vi.fn(() => {
      call += 1;
      if (call === 1) {
        return new Promise<void>((_res, rej) => {
          rejectStale = rej;
        });
      }
      return Promise.reject(new Error('failing'));
    });
    const onError = vi.fn();

    const ctrl = createVisibilityPollController({
      baseIntervalMs: 1000,
      maxIntervalMs: 8000,
      maxConsecutiveErrors: 3,
      hasWork: () => true,
      poll,
      onError,
    });

    ctrl.triggerNow();
    expect(poll).toHaveBeenCalledTimes(1);

    // Stop while call #1 is in flight; its late rejection must be dropped.
    ctrl.stop();
    rejectStale(new Error('stale'));
    await Promise.resolve();
    expect(onError).not.toHaveBeenCalled();

    // Start fresh, fail once (backoff -> 2000ms), toggle visibility rapidly:
    // regaining visibility while in backoff must schedule instead of hammering immediately.
    ctrl.triggerNow();
    await Promise.resolve();
    expect(onError).toHaveBeenCalledTimes(1);

    mockDoc.dispatchVisibility(true);
    mockDoc.dispatchVisibility(false);
    await Promise.resolve();
    expect(poll).toHaveBeenCalledTimes(2); // did not fire immediately

    await vi.advanceTimersByTimeAsync(2000);
    expect(poll).toHaveBeenCalledTimes(3);

    ctrl.destroy();
  });

  it('resets consecutive error budget when schedule() restarts after stopping on errors', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('document', {
      hidden: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    });
    vi.stubGlobal('window', {
      setTimeout: globalThis.setTimeout.bind(globalThis),
      clearTimeout: globalThis.clearTimeout.bind(globalThis),
    });

    const onError = vi.fn();
    const onStopped = vi.fn();
    const poll = vi.fn(async () => {
      throw new Error('down');
    });
    const ctrl = createVisibilityPollController({
      baseIntervalMs: 1000,
      maxIntervalMs: 8000,
      maxConsecutiveErrors: 2,
      hasWork: () => true,
      poll,
      onError,
      onStopped,
    });

    ctrl.schedule();
    await vi.advanceTimersByTimeAsync(1000); // error #1 (backoff 2000ms)
    await vi.advanceTimersByTimeAsync(2000); // error #2 -> stopped
    expect(onStopped).toHaveBeenCalledTimes(1);

    // Restart via schedule(): error budget and interval must reset to baseIntervalMs (1000ms)
    ctrl.schedule();
    await vi.advanceTimersByTimeAsync(1000);
    expect(poll).toHaveBeenCalledTimes(3);
    expect(onStopped).toHaveBeenCalledTimes(1); // still has 1 retry left before stopping again

    await vi.advanceTimersByTimeAsync(2000);
    expect(poll).toHaveBeenCalledTimes(4);
    expect(onStopped).toHaveBeenCalledTimes(2);

    ctrl.destroy();
  });
});

describe('latestSentFilingToAutoPoll', () => {
  it('returns the latest sendt filing only when logged into government and writable', () => {
    expect(latestSentFilingToAutoPoll([{ id: 7, status: 'sendt' }], true, true)).toEqual({
      id: 7,
      status: 'sendt',
    });
    expect(latestSentFilingToAutoPoll([{ id: 7, status: 'sendt' }], false, true)).toBeNull();
    expect(latestSentFilingToAutoPoll([{ id: 7, status: 'sendt' }], true, false)).toBeNull();
    expect(latestSentFilingToAutoPoll([{ id: 7, status: 'hos_revisor' }], true, true)).toBeNull();
    expect(latestSentFilingToAutoPoll([], true, true)).toBeNull();
  });
});

import { describe, expect, it, vi } from 'vitest';

import { createLatestGuard, refreshAfterWrite } from './async_guards';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('createLatestGuard', () => {
  it('applies only the newest resolution and discards stale completions', async () => {
    const guard = createLatestGuard();
    const first = deferred<string>();
    const second = deferred<string>();
    const applied: string[] = [];

    const p1 = guard.run(() => first.promise, (v) => applied.push(v));
    const p2 = guard.run(() => second.promise, (v) => applied.push(v));

    second.resolve('week-2');
    await expect(p2).resolves.toBe(true);

    first.resolve('week-1');
    await expect(p1).resolves.toBe(false);

    expect(applied).toEqual(['week-2']);
  });

  it('silently drops stale rejections so an older failed fetch cannot overwrite newer UI', async () => {
    const guard = createLatestGuard();
    const first = deferred<string>();
    const second = deferred<string>();
    const applied: string[] = [];

    const p1 = guard.run(() => first.promise, (v) => applied.push(v));
    const p2 = guard.run(() => second.promise, (v) => applied.push(v));

    second.resolve('week-2');
    await expect(p2).resolves.toBe(true);

    first.reject(new Error('stale timeout'));
    await expect(p1).resolves.toBe(false);
    expect(applied).toEqual(['week-2']);
  });

  it('rethrows rejections for the latest in-flight request', async () => {
    const guard = createLatestGuard();
    const onResult = vi.fn();
    await expect(
      guard.run(() => Promise.reject(new Error('current failure')), onResult),
    ).rejects.toThrow('current failure');
    expect(onResult).not.toHaveBeenCalled();
  });

  it('invalidates in-flight requests cleanly on invalidate()', async () => {
    const guard = createLatestGuard();
    const pending = deferred<string>();
    const onResult = vi.fn();

    const p = guard.run(() => pending.promise, onResult);
    guard.invalidate();
    pending.reject(new Error('late error after invalidate'));

    await expect(p).resolves.toBe(false);
    expect(onResult).not.toHaveBeenCalled();
  });
});

describe('refreshAfterWrite', () => {
  it('emits an ok confirmation banner when the post-write refresh succeeds', async () => {
    const onBanner = vi.fn();
    await expect(
      refreshAfterWrite(() => Promise.resolve(), onBanner, 'Aktiviteten ble lagret.'),
    ).resolves.toBe(true);
    expect(onBanner).toHaveBeenCalledWith('Aktiviteten ble lagret.', 'ok');
  });

  it('preserves a custom successKind (warn/err) when the post-write refresh succeeds', async () => {
    const onBanner = vi.fn();
    await expect(
      refreshAfterWrite(() => Promise.resolve(), onBanner, 'Timelisten ble avvist.', 'warn'),
    ).resolves.toBe(true);
    expect(onBanner).toHaveBeenCalledWith('Timelisten ble avvist.', 'warn');
  });

  it('emits a warn banner with reload guidance when the post-write refresh fails', async () => {
    const onBanner = vi.fn();
    await expect(
      refreshAfterWrite(() => Promise.reject(new Error('network')), onBanner, 'Lagret.'),
    ).resolves.toBe(false);
    expect(onBanner).toHaveBeenCalledWith(expect.stringContaining('Lagret.'), 'warn');
  });
});

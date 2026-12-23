import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api';
import { createRegisterPageLoader } from './register_loader';

interface FakeEntry {
  id: number;
  label: string;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('createRegisterPageLoader', () => {
  it('discards out-of-order responses when filters change quickly', async () => {
    const first = deferred<FakeEntry[]>();
    const second = deferred<FakeEntry[]>();
    let call = 0;
    let loaded: FakeEntry[] = [];
    let currentRows: string[] = [];
    const onError = vi.fn();

    const loader = createRegisterPageLoader<FakeEntry, string>({
      fetchEntries: () => {
        call += 1;
        return call === 1 ? first.promise : second.promise;
      },
      getLoadedEntries: () => loaded,
      onLoaded: (entries, append) => {
        loaded = append ? [...loaded, ...entries] : entries;
        currentRows = loaded.map((e) => e.label);
        return currentRows;
      },
      getCurrentRows: () => currentRows,
      onError,
    });

    const p1 = loader.load(false, { surfaceError: true });
    const p2 = loader.load(false, { surfaceError: true });

    // Second filter resolves first.
    second.resolve([{ id: 2, label: 'new-filter' }]);
    await expect(p2).resolves.toEqual(['new-filter']);

    // Slow first filter resolves afterwards and must be ignored.
    first.resolve([{ id: 1, label: 'stale-filter' }]);
    await expect(p1).resolves.toEqual(['new-filter']);

    expect(currentRows).toEqual(['new-filter']);
    expect(onError).not.toHaveBeenCalled();
  });

  it('ignores late errors from superseded requests', async () => {
    const first = deferred<FakeEntry[]>();
    const second = deferred<FakeEntry[]>();
    let call = 0;
    let loaded: FakeEntry[] = [];
    let currentRows: string[] = [];
    const onError = vi.fn();

    const loader = createRegisterPageLoader<FakeEntry, string>({
      fetchEntries: () => {
        call += 1;
        return call === 1 ? first.promise : second.promise;
      },
      getLoadedEntries: () => loaded,
      onLoaded: (entries) => {
        loaded = entries;
        currentRows = entries.map((e) => e.label);
        return currentRows;
      },
      getCurrentRows: () => currentRows,
      onError,
    });

    const p1 = loader.load(false, { surfaceError: true });
    const p2 = loader.load(false, { surfaceError: true });

    second.resolve([{ id: 10, label: 'ok-row' }]);
    await p2;

    first.reject(new ApiError(500, 'Gammel feil', 'server_error'));
    await p1;

    expect(currentRows).toEqual(['ok-row']);
    expect(onError).not.toHaveBeenCalled();
  });

  it('surfaces ApiError messages and Norwegian fallback for network errors, then clears on recovery', async () => {
    let loaded: FakeEntry[] = [{ id: 1, label: 'existing' }];
    let currentRows: string[] = ['existing'];
    const errors: string[] = [];
    const clears = vi.fn();
    let mode: 'api-error' | 'network-error' | 'ok' = 'api-error';

    const loader = createRegisterPageLoader<FakeEntry, string>({
      fetchEntries: async () => {
        if (mode === 'api-error') {
          throw new ApiError(503, 'Databasen er midlertidig utilgjengelig.', 'unavailable');
        }
        if (mode === 'network-error') {
          throw new TypeError('Failed to fetch');
        }
        return [{ id: 2, label: 'fresh' }];
      },
      getLoadedEntries: () => loaded,
      onLoaded: (entries) => {
        loaded = entries;
        currentRows = entries.map((e) => e.label);
        return currentRows;
      },
      getCurrentRows: () => currentRows,
      onError: (msg) => errors.push(msg),
      onClearError: clears,
    });

    await loader.load(false, { surfaceError: true });
    expect(errors).toEqual(['Databasen er midlertidig utilgjengelig.']);
    expect(currentRows).toEqual(['existing']);

    mode = 'network-error';
    await loader.load(false, { surfaceError: true });
    expect(clears).toHaveBeenCalledTimes(1);
    expect(errors).toEqual([
      'Databasen er midlertidig utilgjengelig.',
      'Klarte ikke å laste betalingene. Prøv igjen.',
    ]);

    mode = 'ok';
    await loader.load(false, { surfaceError: true });
    expect(clears).toHaveBeenCalledTimes(2);
    expect(currentRows).toEqual(['fresh']);
  });

  it('prevents a stale load-more append from contaminating a newly selected filter', async () => {
    const appendReq = deferred<FakeEntry[]>();
    const filterReq = deferred<FakeEntry[]>();
    let call = 0;
    let loaded: FakeEntry[] = [{ id: 1, label: 'page-1' }];
    let currentRows: string[] = ['page-1'];

    const loader = createRegisterPageLoader<FakeEntry, string>({
      fetchEntries: () => {
        call += 1;
        return call === 1 ? appendReq.promise : filterReq.promise;
      },
      getLoadedEntries: () => loaded,
      onLoaded: (entries, append) => {
        loaded = append ? [...loaded, ...entries] : entries;
        currentRows = loaded.map((e) => e.label);
        return currentRows;
      },
      getCurrentRows: () => currentRows,
      onError: vi.fn(),
    });

    const pAppend = loader.load(true, { surfaceError: true });
    const pFilter = loader.load(false, { surfaceError: true });

    filterReq.resolve([{ id: 99, label: 'filtered-only' }]);
    await pFilter;

    appendReq.resolve([{ id: 2, label: 'stale-page-2' }]);
    await pAppend;

    expect(currentRows).toEqual(['filtered-only']);
  });
});

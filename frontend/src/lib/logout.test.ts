import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from './api';
import {
  isLogoutAlreadyDone,
  logoutErrorMessage,
  performServerLogout,
  runLogoutFlow,
} from './logout';

describe('performServerLogout', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('succeeds when POST /auth/logout returns normally', async () => {
    const result = await performServerLogout(async () => undefined);
    expect(result).toEqual({ ok: true });
  });

  it('treats 401 unauthenticated as already logged out', async () => {
    const err = new ApiError(401, 'Ikke innlogget', 'unauthenticated');
    expect(isLogoutAlreadyDone(err)).toBe(true);
    const result = await performServerLogout(async () => {
      throw err;
    });
    expect(result).toEqual({ ok: true });
  });

  it('returns an honest error on 5xx or network failure instead of pretending logout succeeded', async () => {
    const serverErr = new ApiError(503, 'Tjenesten er utilgjengelig', 'server_error');
    expect(isLogoutAlreadyDone(serverErr)).toBe(false);
    const r1 = await performServerLogout(async () => {
      throw serverErr;
    });
    expect(r1).toEqual({
      ok: false,
      message: 'Kunne ikke logge ut. Økten din kan fortsatt være aktiv på serveren. Prøv igjen.',
    });

    const netErr = new TypeError('Failed to fetch');
    const r2 = await performServerLogout(async () => {
      throw netErr;
    });
    expect(r2.ok).toBe(false);
    if (!r2.ok) {
      expect(r2.message).toContain('Kunne ikke logge ut');
      expect(r2.message).toContain('serveren');
    }
  });

  it('surfaces backend 4xx error messages directly', () => {
    const csrfErr = new ApiError(403, 'Ugyldig opprinnelse for forespørselen.', 'csrf');
    expect(logoutErrorMessage(csrfErr)).toBe('Ugyldig opprinnelse for forespørselen.');
  });

  it('runLogoutFlow keeps local state untouched on failure and runs onSuccess only on confirmed logout', async () => {
    const onSuccess = vi.fn();
    const retry = vi.fn();

    const failed = await runLogoutFlow({
      logoutFn: async () => {
        throw new ApiError(500, 'Serverfeil', 'server_error');
      },
      onSuccess,
      retry,
    });
    expect(failed).toBe(false);
    expect(onSuccess).not.toHaveBeenCalled();

    const succeeded = await runLogoutFlow({
      logoutFn: async () => {
        throw new ApiError(401, 'Ikke innlogget', 'unauthenticated');
      },
      onSuccess,
      retry,
    });
    expect(succeeded).toBe(true);
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it('deduplicates overlapping runLogoutFlow calls into a single server logout request', async () => {
    let resolveLogout!: () => void;
    const logoutFn = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveLogout = resolve;
        }),
    );
    const onSuccess = vi.fn();
    const retry = vi.fn();

    const p1 = runLogoutFlow({ logoutFn, onSuccess, retry });
    const p2 = runLogoutFlow({ logoutFn, onSuccess, retry });
    expect(logoutFn).toHaveBeenCalledTimes(1);

    resolveLogout();
    expect(await Promise.all([p1, p2])).toEqual([true, true]);
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });
});

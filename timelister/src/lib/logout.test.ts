import { describe, expect, it } from 'vitest';

import { ApiError } from './api';
import { isLogoutAlreadyDone, logoutErrorMessage, performPortalLogout } from './logout';

describe('performPortalLogout (timelister)', () => {
  it('succeeds on 2xx and treats 401 as already logged out', async () => {
    await expect(performPortalLogout(async () => undefined)).resolves.toEqual({ ok: true });

    const err401 = new ApiError(401, 'Ikke innlogget', 'unauthenticated');
    expect(isLogoutAlreadyDone(err401)).toBe(true);
    await expect(
      performPortalLogout(async () => {
        throw err401;
      }),
    ).resolves.toEqual({ ok: true });
  });

  it('reports an honest failure on 5xx or network error', async () => {
    const res503 = await performPortalLogout(async () => {
      throw new ApiError(503, 'Service Unavailable', 'server_error');
    });
    expect(res503).toEqual({
      ok: false,
      message: 'Kunne ikke logge ut. Økten din kan fortsatt være aktiv på serveren. Prøv igjen.',
    });

    const resNet = await performPortalLogout(async () => {
      throw new TypeError('Failed to fetch');
    });
    expect(resNet.ok).toBe(false);
    expect(logoutErrorMessage(new ApiError(403, 'Ugyldig opprinnelse.', 'csrf'))).toBe(
      'Ugyldig opprinnelse.',
    );
  });
});

/**
 * Shared async race and post-write refresh helpers for Myntos standalone portals
 * (`ansatt.myntos.no` and `timelister.myntos.no`).
 */

import type { PortalTranslate } from './api_core';

/**
 * Monotonic request sequence guard.
 *
 * Ensures out-of-order resolutions AND out-of-order rejections from superseded
 * requests are silently ignored instead of overwriting newer UI state or
 * leaking stale error banners.
 */
export interface LatestGuard {
  run: <T>(load: () => Promise<T>, onResult: (value: T) => void) => Promise<boolean>;
  invalidate: () => void;
}

export function createLatestGuard(): LatestGuard {
  let current = 0;
  return {
    async run<T>(load: () => Promise<T>, onResult: (value: T) => void): Promise<boolean> {
      const ticket = ++current;
      try {
        const value = await load();
        if (ticket !== current) return false;
        onResult(value);
        return true;
      } catch (err) {
        if (ticket !== current) return false;
        throw err;
      }
    },
    invalidate(): void {
      current += 1;
    },
  };
}

export function createRefreshAfterWrite(
  t: PortalTranslate,
  nbSuffix: string,
  enSuffix: string,
) {
  return async function refreshAfterWrite(
    refresh: () => Promise<unknown>,
    onBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void,
    successMsg?: string,
    successKind: 'ok' | 'warn' | 'err' = 'ok',
  ): Promise<boolean> {
    try {
      await refresh();
      if (successMsg) onBanner(successMsg, successKind);
      return true;
    } catch {
      const suffix = t(nbSuffix, enSuffix);
      onBanner(successMsg ? `${successMsg} ${suffix}` : suffix, 'warn');
      return false;
    }
  };
}

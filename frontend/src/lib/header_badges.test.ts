import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from './api';
import {
  BADGE_IDLE_PAUSE_MS,
  BADGE_POLL_INTERVAL_MS,
  BADGE_VISIBILITY_COOLDOWN_MS,
  startHeaderBadgeWatcher,
} from './header_badges';

function createBrowserEnv() {
  const docListeners = new Map<string, Set<() => void>>();
  const winListeners = new Map<string, Set<() => void>>();
  let visibilityState: 'visible' | 'hidden' = 'visible';
  let intervalCb: (() => void) | null = null;
  let cleared = false;

  vi.stubGlobal('document', {
    get visibilityState() {
      return visibilityState;
    },
    addEventListener(name: string, fn: () => void) {
      const set = docListeners.get(name) ?? new Set();
      set.add(fn);
      docListeners.set(name, set);
    },
    removeEventListener(name: string, fn: () => void) {
      docListeners.get(name)?.delete(fn);
    },
  });

  vi.stubGlobal('window', {
    addEventListener(name: string, fn: () => void) {
      const set = winListeners.get(name) ?? new Set();
      set.add(fn);
      winListeners.set(name, set);
    },
    removeEventListener(name: string, fn: () => void) {
      winListeners.get(name)?.delete(fn);
    },
    setInterval(cb: () => void) {
      intervalCb = cb;
      return 42;
    },
    clearInterval(id: number) {
      if (id === 42) {
        cleared = true;
        intervalCb = null;
      }
    },
  });

  return {
    setVisibility(state: 'visible' | 'hidden') {
      visibilityState = state;
      for (const fn of docListeners.get('visibilitychange') ?? []) fn();
    },
    emitDoc(name: string) {
      for (const fn of docListeners.get(name) ?? []) fn();
    },
    emitWin(name: string) {
      for (const fn of winListeners.get(name) ?? []) fn();
    },
    tick() {
      intervalCb?.();
    },
    isCleared() {
      return cleared;
    },
  };
}

describe('startHeaderBadgeWatcher', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('uses a 6-minute active poll interval so open tabs stay above Neon 5-minute scale-to-zero', () => {
    expect(BADGE_POLL_INTERVAL_MS).toBe(6 * 60_000);
    expect(BADGE_POLL_INTERVAL_MS).toBeGreaterThan(5 * 60_000);
  });

  it('polls while active, pauses after 10 minutes idle, and refreshes immediately on next interaction', async () => {
    const env = createBrowserEnv();
    let clock = 1_000_000;
    const incomingCounts: number[] = [];
    const waitingCounts: number[] = [];
    const fetchIncomingCount = vi.fn(async () => 3);
    const fetchWaitingCount = vi.fn(async () => 1);

    const handle = startHeaderBadgeWatcher({
      companyId: 7,
      agentAccessEnabled: true,
      isSameCompany: () => true,
      fetchIncomingCount,
      fetchWaitingCount,
      onIncomingCount: (c) => incomingCounts.push(c),
      onWaitingCount: (c) => waitingCounts.push(c),
      now: () => clock,
    });

    // Active tick within idle window fires both fetches.
    clock += BADGE_POLL_INTERVAL_MS;
    env.tick();
    await Promise.resolve();
    expect(fetchIncomingCount).toHaveBeenCalledTimes(1);
    expect(fetchWaitingCount).toHaveBeenCalledTimes(1);
    expect(incomingCounts).toEqual([3]);
    expect(waitingCounts).toEqual([1]);

    // After 10 minutes with no interaction, desktop tab stays visible but ticks do nothing.
    clock += BADGE_IDLE_PAUSE_MS;
    env.tick();
    env.tick();
    await Promise.resolve();
    expect(fetchIncomingCount).toHaveBeenCalledTimes(1);
    expect(fetchWaitingCount).toHaveBeenCalledTimes(1);

    // User returns and clicks: wakes from idle and refreshes immediately.
    env.emitDoc('pointerdown');
    await Promise.resolve();
    expect(fetchIncomingCount).toHaveBeenCalledTimes(2);
    expect(fetchWaitingCount).toHaveBeenCalledTimes(2);

    // Subsequent tick while active runs again.
    clock += BADGE_POLL_INTERVAL_MS;
    env.tick();
    await Promise.resolve();
    expect(fetchIncomingCount).toHaveBeenCalledTimes(3);

    handle.stop();
    expect(handle.isStopped()).toBe(true);
    expect(env.isCleared()).toBe(true);
  });

  it('refreshes on tab return respecting cooldown and stops permanently on 401 or company switch', async () => {
    const env = createBrowserEnv();
    let clock = 2_000_000;
    let sameCompany = true;
    const fetchIncomingCount = vi.fn(async () => 0);
    const fetchWaitingCount = vi.fn(async () => 0);

    const handle = startHeaderBadgeWatcher({
      companyId: 9,
      agentAccessEnabled: false,
      isSameCompany: () => sameCompany,
      fetchIncomingCount,
      fetchWaitingCount,
      onIncomingCount: () => {},
      onWaitingCount: () => {},
      now: () => clock,
    });

    // Within cooldown -> no refresh.
    clock += BADGE_VISIBILITY_COOLDOWN_MS - 1;
    env.setVisibility('visible');
    expect(fetchIncomingCount).toHaveBeenCalledTimes(0);

    // Past cooldown -> refreshes once.
    clock += 2;
    env.setVisibility('visible');
    await Promise.resolve();
    expect(fetchIncomingCount).toHaveBeenCalledTimes(1);
    expect(fetchWaitingCount).toHaveBeenCalledTimes(0);

    // Switching company in another tab stops the watcher permanently.
    sameCompany = false;
    clock += BADGE_POLL_INTERVAL_MS;
    env.tick();
    expect(handle.isStopped()).toBe(true);
    expect(env.isCleared()).toBe(true);

    // 401 ApiError also terminates polling without reporting an unexpected JS bug.
    const onError = vi.fn();
    const failingFetch = vi.fn(async () => {
      throw new ApiError(401, 'Ikke innlogget', 'unauthenticated');
    });
    const handle2 = startHeaderBadgeWatcher({
      companyId: 9,
      agentAccessEnabled: false,
      isSameCompany: () => true,
      fetchIncomingCount: failingFetch,
      fetchWaitingCount,
      onIncomingCount: () => {},
      onWaitingCount: () => {},
      onError,
      now: () => clock,
    });
    clock += BADGE_POLL_INTERVAL_MS;
    env.tick();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(handle2.isStopped()).toBe(true);
    expect(onError).not.toHaveBeenCalled();
  });
});

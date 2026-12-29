/**
 * Idle-aware background refresh for the header «Mottatt» and «Godkjenning» badges.
 *
 * Incoming EHF and e-mail invoices arrive in the background, so an active user
 * who leaves Myntos open in a tab should see fresh badge counts without clicking
 * to another page. At the same time, desktop browsers keep
 * `document.visibilityState === 'visible'` indefinitely when a screen is locked
 * or left open overnight: unconditional 1-minute polling both prevented
 * serverless Postgres (Neon) from scaling to zero and kept touching
 * `user_session.last_seen_at` so unattended tabs never hit the 24-hour idle
 * session timeout.
 *
 * Pausing polling after 10 minutes without user interaction, keeping the active
 * poll interval at 6 minutes (above Neon's 5-minute scale-to-zero threshold),
 * and refreshing immediately on the next interaction, window focus, or tab
 * return keeps the header responsive while letting idle databases suspend.
 */

import { ApiError, WrongCompanyError, getIncomingCounts, listApprovals, type Company } from './api';
import { isWaiting } from './approvals';
import { reportUnexpectedError } from './clienterrors';
import { registerSessionClearHook } from './session';
import { activeCompanyId, activeCompanyMovedElsewhere } from './tenant';

export const BADGE_VISIBILITY_COOLDOWN_MS = 15_000;
export const BADGE_POLL_INTERVAL_MS = 6 * 60_000;
export const BADGE_IDLE_PAUSE_MS = 10 * 60_000;

const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'touchstart', 'scroll'] as const;

export interface HeaderBadgeWatcherOptions {
  companyId: number;
  agentAccessEnabled: boolean;
  isSameCompany: () => boolean;
  fetchIncomingCount: (companyId: number) => Promise<number>;
  fetchWaitingCount: (companyId: number) => Promise<number>;
  onIncomingCount: (count: number) => void;
  onWaitingCount: (count: number) => void;
  onError?: (error: unknown) => void;
  pollIntervalMs?: number;
  idlePauseMs?: number;
  visibilityCooldownMs?: number;
  now?: () => number;
}

export interface HeaderBadgeWatcherHandle {
  stop: () => void;
  isStopped: () => boolean;
}

function isTerminalAuthOrTenantError(error: unknown): boolean {
  if (error instanceof WrongCompanyError) return true;
  return (
    error instanceof ApiError &&
    (error.status === 401 ||
      error.status === 403 ||
      error.status === 404 ||
      error.code === 'wrong-company')
  );
}

/**
 * Start a cancellable, idle-aware watcher that refreshes header badges while
 * the user is actively interacting with the tab.
 */
export function startHeaderBadgeWatcher(
  options: HeaderBadgeWatcherOptions,
): HeaderBadgeWatcherHandle {
  const pollIntervalMs = options.pollIntervalMs ?? BADGE_POLL_INTERVAL_MS;
  const idlePauseMs = options.idlePauseMs ?? BADGE_IDLE_PAUSE_MS;
  const visibilityCooldownMs = options.visibilityCooldownMs ?? BADGE_VISIBILITY_COOLDOWN_MS;
  const now = options.now ?? (() => Date.now());
  const reportError = options.onError ?? reportUnexpectedError;

  let stopped = false;
  let lastCheckedAt = now();
  let lastActiveAt = lastCheckedAt;
  let timerId: number | null = null;
  let refreshSeq = 0;

  const stop = (): void => {
    if (stopped) return;
    stopped = true;
    if (timerId !== null) {
      window.clearInterval(timerId);
      timerId = null;
    }
    document.removeEventListener('visibilitychange', onVisibilityChange);
    window.removeEventListener('focus', onWakeEvent);
    for (const eventName of ACTIVITY_EVENTS) {
      document.removeEventListener(eventName, onActivity);
    }
  };

  const handleFetchError = (seq: number, error: unknown): void => {
    if (isTerminalAuthOrTenantError(error)) {
      stop();
      return;
    }
    if (stopped || seq !== refreshSeq) return;
    reportError(error);
  };

  const refresh = (): void => {
    if (stopped) return;
    if (document.visibilityState !== 'visible') return;
    if (!options.isSameCompany()) {
      stop();
      return;
    }
    const seq = ++refreshSeq;
    lastCheckedAt = now();
    void options
      .fetchIncomingCount(options.companyId)
      .then((count) => {
        if (stopped || seq !== refreshSeq) return;
        if (!options.isSameCompany()) {
          stop();
          return;
        }
        options.onIncomingCount(count);
      })
      .catch((error: unknown) => handleFetchError(seq, error));
    if (options.agentAccessEnabled) {
      void options
        .fetchWaitingCount(options.companyId)
        .then((count) => {
          if (stopped || seq !== refreshSeq) return;
          if (!options.isSameCompany()) {
            stop();
            return;
          }
          options.onWaitingCount(count);
        })
        .catch((error: unknown) => handleFetchError(seq, error));
    }
  };

  const refreshIfStale = (): void => {
    if (stopped || document.visibilityState !== 'visible') return;
    if (now() - lastCheckedAt >= visibilityCooldownMs) {
      refresh();
    }
  };

  const onActivity = (): void => {
    if (stopped) return;
    const currentNow = now();
    const wasIdle = currentNow - lastActiveAt >= idlePauseMs;
    lastActiveAt = currentNow;
    if (wasIdle) {
      refreshIfStale();
    }
  };

  const onWakeEvent = (): void => {
    if (stopped) return;
    lastActiveAt = now();
    refreshIfStale();
  };

  const onVisibilityChange = (): void => {
    if (stopped || document.visibilityState !== 'visible') return;
    lastActiveAt = now();
    refreshIfStale();
  };

  const onTick = (): void => {
    if (stopped) return;
    if (document.visibilityState !== 'visible') return;
    if (now() - lastActiveAt >= idlePauseMs) return;
    refresh();
  };

  document.addEventListener('visibilitychange', onVisibilityChange);
  window.addEventListener('focus', onWakeEvent);
  for (const eventName of ACTIVITY_EVENTS) {
    document.addEventListener(eventName, onActivity, { passive: true });
  }
  timerId = window.setInterval(onTick, pollIntervalMs);

  return {
    stop,
    isStopped: () => stopped,
  };
}

let activeWatcher: HeaderBadgeWatcherHandle | null = null;

registerSessionClearHook(() => {
  activeWatcher?.stop();
  activeWatcher = null;
});

/**
 * Mount the singleton page watcher for `current` company's header badges.
 * Safe to call repeatedly; starts at most once per page load.
 */
export function watchCompanyHeaderBadges(
  current: Company | undefined,
  callbacks: {
    hasBooksAccess: (company: Company | undefined) => boolean;
    onIncomingCount: (count: number) => void;
    onWaitingCount: (count: number) => void;
  },
): void {
  if (
    (activeWatcher !== null && !activeWatcher.isStopped()) ||
    current === undefined ||
    !callbacks.hasBooksAccess(current)
  ) {
    return;
  }
  if (document.querySelector('[data-incoming-count]') === null) return;

  activeWatcher = startHeaderBadgeWatcher({
    companyId: current.id,
    agentAccessEnabled: current.agent_access_enabled === true,
    isSameCompany: () => !activeCompanyMovedElsewhere() && activeCompanyId() === current.id,
    fetchIncomingCount: async (companyId) => (await getIncomingCounts(companyId)).total,
    fetchWaitingCount: async (companyId) =>
      (await listApprovals(companyId, 'pending')).filter(isWaiting).length,
    onIncomingCount: callbacks.onIncomingCount,
    onWaitingCount: callbacks.onWaitingCount,
  });
}

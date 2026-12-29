/**
 * Shared honest logout handling for Myntos standalone portals
 * (`ansatt.myntos.no` and `timelister.myntos.no`).
 *
 * Only a 2xx response or HTTP 401 (already signed out) confirms the HttpOnly
 * session cookie is gone on the server. Network errors and 5xx responses keep
 * local state intact and surface a visible alert so the user knows their
 * session may still be active on the server.
 */

import { ApiError, type PortalTranslate } from './api_core';

export type PortalLogoutResult = { ok: true } | { ok: false; message: string };

export function isLogoutAlreadyDone(error: unknown): boolean {
  return error instanceof ApiError && error.isUnauthenticated;
}

export function hidePortalLogoutError(): void {
  if (typeof document === 'undefined') return;
  const banner = document.getElementById('portal-logout-error');
  if (banner !== null) banner.hidden = true;
}

export interface PortalLogoutDeps {
  t: PortalTranslate;
  defaultLogoutFn: () => Promise<void>;
}

export interface PortalLogoutHelpers {
  logoutErrorMessage: (error: unknown) => string;
  showPortalLogoutError: (message: string, onRetry?: () => void) => void;
  performPortalLogout: (logoutFn?: () => Promise<void>) => Promise<PortalLogoutResult>;
}

export function createPortalLogout(deps: PortalLogoutDeps): PortalLogoutHelpers {
  const { t, defaultLogoutFn } = deps;

  function logoutErrorMessage(error: unknown): string {
    if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.message) {
      return error.message;
    }
    return t(
      'Kunne ikke logge ut. Økten din kan fortsatt være aktiv på serveren. Prøv igjen.',
      'Could not sign out. Your session may still be active on the server. Please try again.',
    );
  }

  function showPortalLogoutError(message: string, onRetry?: () => void): void {
    if (typeof document === 'undefined') return;
    let banner = document.getElementById('portal-logout-error');
    if (banner === null) {
      banner = document.createElement('div');
      banner.id = 'portal-logout-error';
      banner.className = 'notice notice-err';
      banner.setAttribute('role', 'alert');

      const text = document.createElement('span');
      text.dataset.logoutErrorText = 'true';
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'btn btn-ghost btn-sm';
      retryBtn.style.marginLeft = '0.75rem';
      retryBtn.dataset.logoutRetry = 'true';
      retryBtn.textContent = t('Prøv igjen', 'Try again');
      banner.append(text, retryBtn);

      const main = document.getElementById('innhold');
      if (main !== null) main.prepend(banner);
      else document.body?.prepend(banner);
    }

    const textEl = banner.querySelector<HTMLElement>('[data-logout-error-text]');
    if (textEl !== null) textEl.textContent = message;

    const retryBtn = banner.querySelector<HTMLButtonElement>('[data-logout-retry]');
    if (retryBtn !== null) {
      retryBtn.textContent = t('Prøv igjen', 'Try again');
      retryBtn.hidden = onRetry === undefined;
      retryBtn.onclick = onRetry ?? null;
    }

    banner.hidden = false;
  }

  async function performPortalLogout(
    logoutFn: () => Promise<void> = defaultLogoutFn,
  ): Promise<PortalLogoutResult> {
    try {
      await logoutFn();
      return { ok: true };
    } catch (error: unknown) {
      if (isLogoutAlreadyDone(error)) {
        return { ok: true };
      }
      return { ok: false, message: logoutErrorMessage(error) };
    }
  }

  return {
    logoutErrorMessage,
    showPortalLogoutError,
    performPortalLogout,
  };
}

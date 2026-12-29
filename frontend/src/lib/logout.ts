/**
 * Honest logout handling for Myntos web app.
 *
 * When `POST /api/v1/auth/logout` fails with a network error or 5xx, the
 * HttpOnly `myntos_session` cookie may still be active on the server. Clearing
 * local hints and redirecting anyway makes logout look successful even though
 * reloading the site would immediately sign the user back in. Only HTTP 401
 * means the server has already ended the session.
 */

import { ApiError, logout } from './api';
import { t } from './i18n';

export function isLogoutAlreadyDone(error: unknown): boolean {
  return error instanceof ApiError && error.isUnauthenticated;
}

export function logoutErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.message) {
    return error.message;
  }
  return t(
    'Kunne ikke logge ut. Økten din kan fortsatt være aktiv på serveren. Prøv igjen.',
    'Could not sign out. Your session may still be active on the server. Please try again.',
  );
}

export function hideLogoutErrorNotice(): void {
  if (typeof document === 'undefined') return;
  const notice = document.querySelector<HTMLElement>('[data-logout-error]');
  if (notice !== null) notice.hidden = true;
}

export function showLogoutErrorNotice(message: string, onRetry?: () => void): void {
  if (typeof document === 'undefined') return;
  let notice = document.querySelector<HTMLElement>('[data-logout-error]');
  if (notice === null) {
    notice = document.createElement('div');
    notice.className = 'tilkobling-feil';
    notice.dataset.logoutError = 'true';
    notice.setAttribute('role', 'alert');

    const inner = document.createElement('div');
    inner.className = 'tilkobling-feil-innhold';
    const textWrap = document.createElement('div');
    textWrap.className = 'tilkobling-feil-tekst';
    const title = document.createElement('p');
    title.className = 'tilkobling-feil-tittel';
    title.dataset.logoutErrorTitle = 'true';
    textWrap.append(title);
    inner.append(textWrap);

    const retryBtn = document.createElement('button');
    retryBtn.type = 'button';
    retryBtn.className = 'btn btn-ghost btn-small tilkobling-feil-btn';
    retryBtn.dataset.logoutRetry = 'true';
    retryBtn.textContent = t('Prøv igjen', 'Try again');

    notice.append(inner, retryBtn);
    const main = document.querySelector('main');
    if (main !== null && main.parentNode !== null) {
      main.parentNode.insertBefore(notice, main);
    } else {
      document.body?.prepend(notice);
    }
  }

  const titleEl = notice.querySelector<HTMLElement>('[data-logout-error-title]');
  if (titleEl !== null) titleEl.textContent = message;

  const retryBtn = notice.querySelector<HTMLButtonElement>('[data-logout-retry]');
  if (retryBtn !== null) {
    retryBtn.disabled = false;
    retryBtn.textContent = t('Prøv igjen', 'Try again');
    retryBtn.hidden = onRetry === undefined;
    retryBtn.onclick = onRetry
      ? () => {
          retryBtn.disabled = true;
          onRetry();
        }
      : null;
  }

  notice.hidden = false;
}

export type LogoutResult = { ok: true } | { ok: false; message: string };

/**
 * Call `POST /api/v1/auth/logout` and distinguish confirmed logout (2xx or 401
 * already-expired session) from failures where the server session may remain
 * active.
 */
export async function performServerLogout(
  logoutFn: () => Promise<void> = logout,
): Promise<LogoutResult> {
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

let activeLogoutFlow: Promise<boolean> | null = null;

export function runLogoutFlow(options: {
  onSuccess: () => void;
  retry: () => void;
  logoutFn?: () => Promise<void>;
}): Promise<boolean> {
  if (activeLogoutFlow !== null) return activeLogoutFlow;
  const run = (async (): Promise<boolean> => {
    hideLogoutErrorNotice();
    const res = await performServerLogout(options.logoutFn);
    if (!res.ok) {
      showLogoutErrorNotice(res.message, options.retry);
      return false;
    }
    options.onSuccess();
    return true;
  })().finally(() => {
    if (activeLogoutFlow === run) activeLogoutFlow = null;
  });
  activeLogoutFlow = run;
  return run;
}

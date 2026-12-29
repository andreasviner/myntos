/**
 * Session, company resolution, permission checks, and theme management for `ansatt.myntos.no`.
 * Delegates to `portal-shared/session.ts`.
 */

import {
  canInCompany,
  createPortalSession,
  isKiAvailable,
  safeLoginContinuePath,
  safeNext,
  safeRedirectPath,
  type PortalContext as SharedPortalContext,
} from '../../../portal-shared/session';
import {
  clearPendingIdempotencyKeys,
  MYNTOS_BASE_URL,
  TIMELISTER_BASE_URL,
  api,
  type Company,
  type Session,
} from './api';
import { setClientErrorReportingEnabled } from './clienterrors';
import { LANG_EVENT, syncLanguageFromSession, t, withLangParam } from './i18n';
import { hidePortalLogoutError, performPortalLogout, showPortalLogoutError } from './logout';
import { tenantStore } from './tenant';

export { canInCompany, isKiAvailable, safeLoginContinuePath, safeNext, safeRedirectPath };
export type PortalContext = SharedPortalContext<Company, Session>;

const LOGO_CACHE_PREFIX = 'myntos.logo.';
const AGENT_INVITE_WARNING_PREFIX = 'myntos_hide_agent_invite_warning:';

function scrubStoragePrefix(storage: Storage | undefined, prefix: string): void {
  if (!storage) return;
  try {
    const keys: string[] = [];
    for (let i = 0; i < storage.length; i += 1) {
      const k = storage.key(i);
      if (k !== null && k.startsWith(prefix)) keys.push(k);
    }
    for (const k of keys) storage.removeItem(k);
  } catch {
    // Ignore storage failures.
  }
}

/**
 * Mirror `portal-shared/session.ts`'s 401 unauthenticated cleanup for pages that
 * hit a mid-load 401 after `requirePortalContext()` has already resolved.
 */
export function handlePortalUnauthenticated(): void {
  tenantStore.forgetActiveCompanyName();
  if (typeof window !== 'undefined') {
    scrubStoragePrefix(window.sessionStorage, LOGO_CACHE_PREFIX);
    scrubStoragePrefix(window.localStorage, AGENT_INVITE_WARNING_PREFIX);
  }
  clearPendingIdempotencyKeys();
  setClientErrorReportingEnabled(false);
  if (typeof document !== 'undefined') {
    delete document.documentElement.dataset.auth;
  }
  if (typeof window !== 'undefined' && window.location) {
    const next = safeLoginContinuePath(`${window.location.pathname}${window.location.search}`);
    window.location.replace(`/logg-inn/?neste=${encodeURIComponent(next)}`);
  }
}

const sessionManager = createPortalSession<Company, Session>({
  preferredPermission: 'employee:self:read',
  myntosBaseUrl: MYNTOS_BASE_URL,
  langEvent: LANG_EVENT,
  t,
  withLangParam,
  syncLanguageFromSession,
  api,
  tenant: tenantStore,
  clearPendingIdempotencyKeys,
  setClientErrorReportingEnabled,
  logout: {
    hidePortalLogoutError,
    performPortalLogout,
    showPortalLogoutError,
  },
  paintExtraChrome: (ctx) => () => {
    const tlLink = document.getElementById('link-timelister') as HTMLAnchorElement | null;
    if (tlLink) {
      if (!TIMELISTER_BASE_URL) {
        tlLink.hidden = true;
      } else {
        tlLink.href = withLangParam(`${TIMELISTER_BASE_URL}/`);
        tlLink.hidden = !canInCompany(ctx.company, 'time:self:read');
      }
    }
  },
});

export const {
  clearPortalSessionState,
  initTheme,
  toggleTheme,
  requirePortalContext,
  myntosReturnUrl,
  showNoPortalAccess,
} = sessionManager;

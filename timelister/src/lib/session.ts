/**
 * Session, company resolution, permission checks, and theme management for `timelister.myntos.no`.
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
  ANSATT_BASE_URL,
  MYNTOS_BASE_URL,
  api,
  clearPendingIdempotencyKeys,
  type Company,
  type Session,
} from './api';
import { setClientErrorReportingEnabled } from './clienterrors';
import { LANG_EVENT, syncLanguageFromSession, t, withLangParam } from './i18n';
import { hidePortalLogoutError, performPortalLogout, showPortalLogoutError } from './logout';
import { tenantStore } from './tenant';

export { canInCompany, isKiAvailable, safeLoginContinuePath, safeNext, safeRedirectPath };
export type PortalContext = SharedPortalContext<Company, Session>;

const sessionManager = createPortalSession<Company, Session>({
  preferredPermission: 'time:self:read',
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
  paintExtraChrome: (ctx) => {
    const mgrNav = document.getElementById('nav-godkjenning');
    if (mgrNav) {
      const canManage =
        canInCompany(ctx.company, 'ledger:close') || canInCompany(ctx.company, 'member:manage');
      mgrNav.hidden = !canManage;
    }

    const ansattLink = document.getElementById('link-ansatt') as HTMLAnchorElement | null;
    if (ansattLink) {
      ansattLink.hidden = !ANSATT_BASE_URL || !canInCompany(ctx.company, 'employee:self:read');
    }

    return () => {
      if (ansattLink && ANSATT_BASE_URL) {
        ansattLink.href = withLangParam(`${ANSATT_BASE_URL}/`);
      }
    };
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

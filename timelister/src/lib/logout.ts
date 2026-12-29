/**
 * Honest logout handling for `timelister.myntos.no`.
 * Delegates to `portal-shared/logout.ts`.
 */

import {
  createPortalLogout,
  hidePortalLogoutError,
  isLogoutAlreadyDone,
  type PortalLogoutResult,
} from '../../../portal-shared/logout';
import { api } from './api';
import { t } from './i18n';

export { hidePortalLogoutError, isLogoutAlreadyDone, type PortalLogoutResult };

const logoutHelpers = createPortalLogout({
  t,
  defaultLogoutFn: () => api.logout(),
});

export const { logoutErrorMessage, showPortalLogoutError, performPortalLogout } = logoutHelpers;

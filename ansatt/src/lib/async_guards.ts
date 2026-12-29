/**
 * Async race and post-write refresh helpers for `ansatt.myntos.no`.
 * Delegates to `portal-shared/async_guards.ts`.
 */

import {
  createLatestGuard,
  createRefreshAfterWrite,
  type LatestGuard,
} from '../../../portal-shared/async_guards';
import { t } from './i18n';

export { createLatestGuard, type LatestGuard };

export const refreshAfterWrite = createRefreshAfterWrite(
  t,
  'Listen kunne ikke oppdateres automatisk. Last siden på nytt.',
  'The list could not refresh automatically. Reload the page.',
);

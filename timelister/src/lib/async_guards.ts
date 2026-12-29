/**
 * Post-write refresh and monotonic request guard helpers for `timelister.myntos.no`.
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
  'Oversikten kunne ikke oppdateres automatisk. Last siden på nytt.',
  'The overview could not refresh automatically. Reload the page.',
);

/**
 * Automatic `Idempotency-Key` management for `timelister.myntos.no`.
 * Delegates to the shared portal implementation in `portal-shared/idempotency.ts`.
 */

import {
  IDEMPOTENCY_HEADER,
  createIdempotencyStore,
  isIdempotencyForbiddenPath,
  resourceKeyForPath,
  type IdempotencyResolution,
} from '../../../portal-shared/idempotency';

export {
  IDEMPOTENCY_HEADER,
  isIdempotencyForbiddenPath,
  resourceKeyForPath,
  type IdempotencyResolution,
};

export const idempotencyStore = createIdempotencyStore();

export const {
  invalidateIdempotencyForResource,
  prepareIdempotency,
  markIdempotencySucceeded,
  markIdempotencyFailed,
  clearPendingIdempotencyKeys,
} = idempotencyStore;

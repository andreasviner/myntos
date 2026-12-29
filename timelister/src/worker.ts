/**
 * Edge Cloudflare Worker for `timelister.myntos.no` static assets.
 * Delegates to the shared portal worker in `portal-shared/worker.ts`.
 */

import {
  IMMUTABLE_CACHE_CONTROL,
  NO_STORE_CACHE_CONTROL,
  SECURITY_HEADERS,
  handleRequest,
  isHashedAssetPath,
  isSafeSameOriginRedirectLocation,
  type AssetsBinding,
  type WorkerEnv,
} from '../../portal-shared/worker';

export {
  IMMUTABLE_CACHE_CONTROL,
  NO_STORE_CACHE_CONTROL,
  SECURITY_HEADERS,
  handleRequest,
  isHashedAssetPath,
  isSafeSameOriginRedirectLocation,
  type AssetsBinding,
  type WorkerEnv,
};

export default {
  fetch: handleRequest,
};

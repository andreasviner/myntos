import { defineConfig } from 'vitest/config';

/**
 * Unit tests for the Cloudflare Workers under `../infra/cloudflare/`.
 *
 * Uses Node 22's built-in Web Crypto, Fetch, Streams, Headers, and Request/Response
 * globals so both workers are verified without extra runtime dependencies.
 */
export default defineConfig({
  test: {
    include: ['../infra/cloudflare/*/src/**/*.test.ts'],
    restoreMocks: true,
  },
});

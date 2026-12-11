/**
 * Guardrails for the `timelister.myntos.no` not-found fallback Worker (`src/worker.ts`).
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  handleRequest,
  isHashedAssetPath,
  NO_STORE_CACHE_CONTROL,
  SECURITY_HEADERS,
  type WorkerEnv,
} from '../worker';

const SAMPLE_404_HTML = `<!doctype html><html lang="nb"><head><title>Ikke funnet</title></head><body><h1>Siden finnes ikke</h1></body></html>`;

function fakeAssets(notFoundOk = true): WorkerEnv {
  return {
    ASSETS: {
      async fetch(request: Request) {
        const pathname = new URL(request.url).pathname;
        if (pathname === '/404' && notFoundOk) {
          return new Response(request.method === 'HEAD' ? null : SAMPLE_404_HTML, {
            status: 200,
            headers: {
              'Content-Type': 'text/html; charset=utf-8',
              ETag: '"404-etag"',
              'Cache-Control': 'public, max-age=0, must-revalidate',
            },
          });
        }
        return new Response(null, { status: 404 });
      },
    },
  };
}

describe('timelister fallback Worker 404 caching protection', () => {
  it('identifies /_astro/ asset paths', () => {
    expect(isHashedAssetPath('/_astro/app.ABC123.js')).toBe(true);
    expect(isHashedAssetPath('/godkjenning/')).toBe(false);
  });

  it('returns plain-text 404 with Cache-Control: no-store for missing /_astro/* chunks', async () => {
    const res = await handleRequest(
      new Request('https://timelister.myntos.no/_astro/stale.1234.js'),
      fakeAssets(),
    );
    expect(res.status).toBe(404);
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(res.headers.get('Content-Type')).toBe('text/plain; charset=utf-8');
    expect(res.headers.get('ETag')).toBeNull();
    expect(await res.text()).toBe('Not Found');
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('serves /404 HTML with status 404 and Cache-Control: no-store for missing pages', async () => {
    const res = await handleRequest(
      new Request('https://timelister.myntos.no/finnes-ikke'),
      fakeAssets(),
    );
    expect(res.status).toBe(404);
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(res.headers.get('ETag')).toBeNull();
    expect(await res.text()).toContain('Siden finnes ikke');
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('falls back to plain 404 when /404 asset is unavailable', async () => {
    const res = await handleRequest(
      new Request('https://timelister.myntos.no/finnes-ikke'),
      fakeAssets(false),
    );
    expect(res.status).toBe(404);
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(await res.text()).toBe('Not Found');
  });

  it('returns 405 with Cache-Control: no-store for non-GET/HEAD requests', async () => {
    const res = await handleRequest(
      new Request('https://timelister.myntos.no/_astro/stale.1234.js', { method: 'POST' }),
      fakeAssets(),
    );
    expect(res.status).toBe(405);
    expect(res.headers.get('Allow')).toBe('GET, HEAD');
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
  });

  it('stays in sync with every header declared in public/_headers', () => {
    const raw = readFileSync(join(process.cwd(), 'public', '_headers'), 'utf8');
    const lines = raw
      .split('\n')
      .map((l) => l.trim())
      .filter((l) => l !== '' && !l.startsWith('#') && !l.startsWith('/*'));
    for (const line of lines) {
      const idx = line.indexOf(':');
      expect(idx).toBeGreaterThan(0);
      const name = line.slice(0, idx).trim();
      const value = line.slice(idx + 1).trim();
      expect(SECURITY_HEADERS[name]).toBe(value);
    }
  });

  it('deploys with not_found_handling: none and asset-first routing', () => {
    const raw = readFileSync(join(process.cwd(), 'wrangler.deploy.jsonc'), 'utf8');
    const parsed = JSON.parse(raw.replace(/^\s*\/\/.*$/gm, '')) as {
      main?: string;
      assets?: { not_found_handling?: string; run_worker_first?: unknown };
    };
    expect(parsed.main).toBe('./src/worker.ts');
    expect(parsed.assets?.not_found_handling).toBe('none');
    expect(parsed.assets?.run_worker_first).toBeUndefined();
  });
});

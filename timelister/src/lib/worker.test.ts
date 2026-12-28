/**
 * Guardrails for the `timelister.myntos.no` edge Worker (`src/worker.ts`).
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  handleRequest,
  IMMUTABLE_CACHE_CONTROL,
  isHashedAssetPath,
  isSafeSameOriginRedirectLocation,
  NO_STORE_CACHE_CONTROL,
  SECURITY_HEADERS,
  type WorkerEnv,
} from '../worker';

const SAMPLE_404_HTML = `<!doctype html><html lang="nb"><head><title>Ikke funnet</title></head><body><h1>Siden finnes ikke</h1></body></html>`;
const SAMPLE_INDEX_HTML = `<!doctype html><html lang="nb"><head><title>Min uke</title></head><body><h1>Min uke</h1></body></html>`;

function fakeAssets(options: {
  notFoundOk?: boolean;
  overrides?: Record<string, Response>;
} = {}): WorkerEnv {
  const notFoundOk = options.notFoundOk ?? true;
  return {
    ASSETS: {
      async fetch(request: Request) {
        const pathname = new URL(request.url).pathname;
        const custom = options.overrides?.[pathname];
        if (custom) return custom.clone();
        if (pathname === '/') {
          return new Response(request.method === 'HEAD' ? null : SAMPLE_INDEX_HTML, {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8' },
          });
        }
        if (pathname === '/_astro/app.ABC123.js') {
          return new Response('console.log("ok");', {
            status: 200,
            headers: { 'Content-Type': 'application/javascript; charset=utf-8' },
          });
        }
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

describe('timelister edge Worker security and caching protection', () => {
  it('identifies /_astro/ asset paths including repeated leading slashes', () => {
    expect(isHashedAssetPath('/_astro/app.ABC123.js')).toBe(true);
    expect(isHashedAssetPath('//_astro/app.ABC123.js')).toBe(true);
    expect(isHashedAssetPath('/godkjenning/')).toBe(false);
  });

  it('validates same-origin redirect locations and rejects protocol-relative or external redirects', () => {
    const reqUrl = 'https://timelister.myntos.no/godkjenning';
    expect(isSafeSameOriginRedirectLocation('/godkjenning/', reqUrl)).toBe(true);
    expect(isSafeSameOriginRedirectLocation('https://timelister.myntos.no/ki/?a=1', reqUrl)).toBe(true);
    expect(isSafeSameOriginRedirectLocation('//evil.example/steal', reqUrl)).toBe(false);
    expect(isSafeSameOriginRedirectLocation('/%2fevil.example/steal', reqUrl)).toBe(false);
    expect(isSafeSameOriginRedirectLocation('/\\evil.example', reqUrl)).toBe(false);
    expect(isSafeSameOriginRedirectLocation('https://evil.example/phish', reqUrl)).toBe(false);
  });

  it('stamps immutable caching on 200 non-HTML /_astro/* chunks and security headers on HTML pages', async () => {
    const jsRes = await handleRequest(
      new Request('https://timelister.myntos.no/_astro/app.ABC123.js'),
      fakeAssets(),
    );
    expect(jsRes.status).toBe(200);
    expect(jsRes.headers.get('Cache-Control')).toBe(IMMUTABLE_CACHE_CONTROL);
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(jsRes.headers.get(header)).toBe(value);
    }

    const htmlRes = await handleRequest(
      new Request('https://timelister.myntos.no/'),
      fakeAssets(),
    );
    expect(htmlRes.status).toBe(200);
    expect(htmlRes.headers.get('Cache-Control')).toBe('public, max-age=0, must-revalidate');

    // HTML accidentally served under /_astro/* must never be marked immutable
    const htmlChunk = await handleRequest(
      new Request('https://timelister.myntos.no/_astro/fallback.html'),
      fakeAssets({
        overrides: {
          '/_astro/fallback.html': new Response(SAMPLE_404_HTML, {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8' },
          }),
        },
      }),
    );
    expect(htmlChunk.headers.get('Cache-Control')).toBe('public, max-age=0, must-revalidate');
  });

  it('blocks double-slash, backslash, control-char paths and unsafe 3xx Location redirects', async () => {
    let assetsCalled = 0;
    const spyEnv: WorkerEnv = {
      ASSETS: {
        async fetch() {
          assetsCalled += 1;
          return new Response(null, { status: 200 });
        },
      },
    };
    for (const bad of [
      new Request('https://timelister.myntos.no//evil.example'),
      new Request('https://timelister.myntos.no/%2fevil.example'),
      new Request('https://timelister.myntos.no/%5cevil.example'),
      { method: 'GET', url: 'https://timelister.myntos.no/foo\\bar' } as Request,
    ]) {
      const res = await handleRequest(bad, spyEnv);
      expect(res.status).toBe(404);
      expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    }
    expect(assetsCalled).toBe(0);

    const unsafeRedirect = await handleRequest(
      new Request('https://timelister.myntos.no/redirect-bad'),
      fakeAssets({
        overrides: {
          '/redirect-bad': new Response(null, {
            status: 308,
            headers: { Location: '//evil.example/steal' },
          }),
        },
      }),
    );
    expect(unsafeRedirect.status).toBe(404);
    expect(unsafeRedirect.headers.get('Location')).toBeNull();
    expect(unsafeRedirect.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);

    const safeRedirect = await handleRequest(
      new Request('https://timelister.myntos.no/godkjenning'),
      fakeAssets({
        overrides: {
          '/godkjenning': new Response(null, {
            status: 308,
            headers: { Location: '/godkjenning/' },
          }),
        },
      }),
    );
    expect(safeRedirect.status).toBe(308);
    expect(safeRedirect.headers.get('Location')).toBe('/godkjenning/');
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

  it('overwrites weaker security headers from /404 asset unconditionally', async () => {
    const env: WorkerEnv = {
      ASSETS: {
        async fetch(request: Request) {
          const pathname = new URL(request.url).pathname;
          if (pathname === '/404') {
            return new Response(SAMPLE_404_HTML, {
              status: 200,
              headers: {
                'Content-Type': 'text/html; charset=utf-8',
                'Content-Security-Policy': 'default-src *',
                'X-Frame-Options': 'ALLOWALL',
              },
            });
          }
          return new Response(null, { status: 404 });
        },
      },
    };
    const res = await handleRequest(
      new Request('https://timelister.myntos.no/finnes-ikke'),
      env,
    );
    expect(res.status).toBe(404);
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('falls back to plain 404 when /404 asset is unavailable', async () => {
    const res = await handleRequest(
      new Request('https://timelister.myntos.no/finnes-ikke'),
      fakeAssets({ notFoundOk: false }),
    );
    expect(res.status).toBe(404);
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(await res.text()).toBe('Not Found');
  });

  it('returns 400 with security headers and no-store when request.url is malformed', async () => {
    const res = await handleRequest({ method: 'GET', url: 'not-a-valid-url' } as Request, fakeAssets());
    expect(res.status).toBe(400);
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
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

  it('deploys with not_found_handling: none and worker-first routing', () => {
    const raw = readFileSync(join(process.cwd(), 'wrangler.deploy.jsonc'), 'utf8');
    const parsed = JSON.parse(raw.replace(/^\s*\/\/.*$/gm, '')) as {
      main?: string;
      assets?: { not_found_handling?: string; run_worker_first?: string[] };
    };
    expect(parsed.main).toBe('./src/worker.ts');
    expect(parsed.assets?.not_found_handling).toBe('none');
    expect(parsed.assets?.run_worker_first).toContain('/*');
  });
});

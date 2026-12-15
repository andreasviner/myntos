/**
 * Guardrails for the Cloudflare edge Worker (`src/worker.ts`).
 *
 * Ensures SEC-31 holds at the edge: signed-in users (`myntos_session` cookie)
 * and visitors arriving on sensitive query URLs (`/registrer/?epost=…`,
 * `?token=…`, `?neste=/invitasjon/?token=…`) never receive the static `<head>`
 * Google tag, while signed-out public marketing visits keep the tag intact
 * with all security headers from `public/_headers`.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  handleRequest,
  hasSensitiveQuery,
  hasSessionCookie,
  IMMUTABLE_CACHE_CONTROL,
  isHashedAssetPath,
  NO_STORE_CACHE_CONTROL,
  SECURITY_HEADERS,
  shouldStripGoogleTag,
  type WorkerEnv,
} from '../worker';

const SAMPLE_HTML = `<!doctype html>
<html lang="nb"><head><meta charset="utf-8"><script data-myntos-google-tag-init>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}gtag('config','AW-847451431');</script><script async src="https://www.googletagmanager.com/gtag/js?id=AW-847451431" data-myntos-google-tag="AW-847451431"></script><title>Myntos</title></head><body><h1>Myntos</h1></body></html>`;

const SAMPLE_404_HTML = `<!doctype html>
<html lang="nb"><head><meta charset="utf-8"><title>Ikke funnet</title></head><body><h1>Siden finnes ikke</h1></body></html>`;

function fakeAssets(body: string, contentType = 'text/html; charset=utf-8'): WorkerEnv {
  return {
    ASSETS: {
      async fetch() {
        return new Response(body, {
          status: 200,
          headers: {
            'Content-Type': contentType,
            ETag: '"abc123"',
          },
        });
      },
    },
  };
}

function fakeRoutedAssets(routes: Record<string, () => Response>): WorkerEnv {
  return {
    ASSETS: {
      async fetch(request: Request) {
        const pathname = new URL(request.url).pathname;
        const handler = routes[pathname];
        if (handler) return handler();
        return new Response(null, {
          status: 404,
          headers: pathname.startsWith('/_astro/')
            ? {
                // Simulate Cloudflare Static Assets applying `_headers` by URL path even on 404.
                'Cache-Control': IMMUTABLE_CACHE_CONTROL,
                ETag: '"stale-404-etag"',
              }
            : {},
        });
      },
    },
  };
}

describe('edge Google tag stripping (SEC-31)', () => {
  it('detects myntos_session cookie without matching unrelated cookie names', () => {
    expect(hasSessionCookie(null)).toBe(false);
    expect(hasSessionCookie('')).toBe(false);
    expect(hasSessionCookie('_gcl_au=1.1.123')).toBe(false);
    expect(hasSessionCookie('other_myntos_session=123')).toBe(false);
    expect(hasSessionCookie('myntos_session=secret')).toBe(true);
    expect(hasSessionCookie('_gcl_au=1.1; myntos_session=secret; theme=dark')).toBe(true);
  });

  it('matches sensitive query parameters and allows gclid/utm parameters', () => {
    expect(hasSensitiveQuery('')).toBe(false);
    expect(hasSensitiveQuery('?gclid=EAIaIQobChMI&utm_source=google')).toBe(false);
    expect(hasSensitiveQuery('?epost=kari@example.no')).toBe(true);
    expect(hasSensitiveQuery('?navn=Kari')).toBe(true);
    expect(hasSensitiveQuery('?token=abc')).toBe(true);
    expect(hasSensitiveQuery('?neste=/invitasjon/?token=xyz')).toBe(true);
  });

  it('keeps the static Google tag intact for signed-out clean public requests', async () => {
    const req = new Request('https://myntos.no/?gclid=test123');
    expect(shouldStripGoogleTag(req)).toBe(false);

    const res = await handleRequest(req, fakeAssets(SAMPLE_HTML));
    const html = await res.text();
    expect(html).toContain('https://www.googletagmanager.com/gtag/js?id=AW-847451431');
    expect(html).toContain('data-myntos-google-tag-init');
    expect(res.headers.get('Vary')).toContain('Cookie');
    expect(res.headers.get('Cache-Control')).toBe('public, max-age=0, must-revalidate');
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('strips both Google tag scripts for signed-in visitors carrying myntos_session', async () => {
    const req = new Request('https://myntos.no/', {
      headers: { Cookie: '_gcl_au=1.1; myntos_session=tok123' },
    });
    expect(shouldStripGoogleTag(req)).toBe(true);

    const res = await handleRequest(req, fakeAssets(SAMPLE_HTML));
    const html = await res.text();
    expect(html).not.toContain('googletagmanager.com');
    expect(html).not.toContain('AW-847451431');
    expect(html).not.toContain('data-myntos-google-tag');
    expect(html).toContain('<h1>Myntos</h1>');
    expect(res.headers.get('Cache-Control')).toBe('private, no-store');
    expect(res.headers.get('Vary')).toContain('Cookie');
    expect(res.headers.get('ETag')).toBeNull();
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('strips both Google tag scripts on sensitive query URLs even without a session cookie', async () => {
    const req = new Request(
      'https://myntos.no/registrer/?epost=kari@example.no&neste=/invitasjon/?token=secret',
    );
    expect(shouldStripGoogleTag(req)).toBe(true);

    const res = await handleRequest(req, fakeAssets(SAMPLE_HTML));
    const html = await res.text();
    expect(html).not.toContain('googletagmanager.com');
    expect(html).not.toContain('AW-847451431');
    expect(res.headers.get('Cache-Control')).toBe('private, no-store');
  });

  it('strips conditional validators so signed-in If-None-Match never returns a stale 304', async () => {
    let seenIfNoneMatch: string | null = 'unset';
    let seenIfModifiedSince: string | null = 'unset';
    const env: WorkerEnv = {
      ASSETS: {
        async fetch(assetReq: Request) {
          seenIfNoneMatch = assetReq.headers.get('if-none-match');
          seenIfModifiedSince = assetReq.headers.get('if-modified-since');
          if (seenIfNoneMatch || seenIfModifiedSince) {
            return new Response(null, { status: 304, headers: { ETag: '"abc123"' } });
          }
          return new Response(SAMPLE_HTML, {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8', ETag: '"abc123"' },
          });
        },
      },
    };
    const req = new Request('https://myntos.no/', {
      headers: {
        Cookie: 'myntos_session=tok123',
        'If-None-Match': '"abc123"',
        'If-Modified-Since': 'Wed, 21 Oct 2026 07:28:00 GMT',
      },
    });
    const res = await handleRequest(req, env);
    expect(seenIfNoneMatch).toBeNull();
    expect(seenIfModifiedSince).toBeNull();
    expect(res.status).toBe(200);
    expect(res.headers.get('ETag')).toBeNull();
    expect(res.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await res.text()).not.toContain('googletagmanager.com');
  });

  it('drops ETag and Content-Length on HEAD requests when stripping applies', async () => {
    const env: WorkerEnv = {
      ASSETS: {
        async fetch() {
          return new Response(null, {
            status: 200,
            headers: {
              'Content-Type': 'text/html; charset=utf-8',
              'Content-Length': '512',
              ETag: '"abc123"',
            },
          });
        },
      },
    };
    const req = new Request('https://myntos.no/', {
      method: 'HEAD',
      headers: { Cookie: 'myntos_session=tok123' },
    });
    const res = await handleRequest(req, env);
    expect(res.status).toBe(200);
    expect(res.headers.get('ETag')).toBeNull();
    expect(res.headers.get('Content-Length')).toBeNull();
    expect(res.headers.get('Cache-Control')).toBe('private, no-store');
  });

  it('leaves non-HTML responses untouched while enforcing security headers', async () => {
    const req = new Request('https://myntos.no/api.json', {
      headers: { Cookie: 'myntos_session=tok123' },
    });
    const res = await handleRequest(req, fakeAssets('{"ok":true}', 'application/json'));
    expect(await res.text()).toBe('{"ok":true}');
    expect(res.headers.get('X-Frame-Options')).toBe('SAMEORIGIN');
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
});

describe('hashed asset caching and 404 protection', () => {
  it('recognizes /_astro/ build artifacts', () => {
    expect(isHashedAssetPath('/_astro/company.C2HJWaP9.js')).toBe(true);
    expect(isHashedAssetPath('/_astro/index.abc.css')).toBe(true);
    expect(isHashedAssetPath('/kontantstrom/')).toBe(false);
    expect(isHashedAssetPath('/favicon-96.png')).toBe(false);
  });

  it('serves existing /_astro/* chunks with immutable Cache-Control and security headers', async () => {
    const env = fakeRoutedAssets({
      '/_astro/company.D5kjh8m6.js': () =>
        new Response('export const ok = true;', {
          status: 200,
          headers: {
            'Content-Type': 'text/javascript; charset=utf-8',
            ETag: '"chunk-etag"',
          },
        }),
    });
    const res = await handleRequest(
      new Request('https://myntos.no/_astro/company.D5kjh8m6.js'),
      env,
    );
    expect(res.status).toBe(200);
    expect(await res.text()).toBe('export const ok = true;');
    expect(res.headers.get('Cache-Control')).toBe(IMMUTABLE_CACHE_CONTROL);
    expect(res.headers.get('ETag')).toBe('"chunk-etag"');
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('preserves immutable Cache-Control on 304 Not Modified for /_astro/* chunks', async () => {
    const env = fakeRoutedAssets({
      '/_astro/company.D5kjh8m6.js': () =>
        new Response(null, {
          status: 304,
          headers: { ETag: '"chunk-etag"' },
        }),
    });
    const res = await handleRequest(
      new Request('https://myntos.no/_astro/company.D5kjh8m6.js', {
        headers: { 'If-None-Match': '"chunk-etag"' },
      }),
      env,
    );
    expect(res.status).toBe(304);
    expect(res.headers.get('Cache-Control')).toBe(IMMUTABLE_CACHE_CONTROL);
    expect(res.headers.get('X-Content-Type-Options')).toBe('nosniff');
  });

  it('never caches 404 responses for missing /_astro/* chunks as immutable', async () => {
    const env = fakeRoutedAssets({
      '/404': () =>
        new Response(SAMPLE_404_HTML, {
          status: 200,
          headers: { 'Content-Type': 'text/html; charset=utf-8', ETag: '"404-etag"' },
        }),
    });
    const res = await handleRequest(
      new Request('https://myntos.no/_astro/company.C2HJWaP9.js'),
      env,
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
    const env = fakeRoutedAssets({
      '/404': () =>
        new Response(SAMPLE_404_HTML, {
          status: 200,
          headers: { 'Content-Type': 'text/html; charset=utf-8', ETag: '"404-etag"' },
        }),
    });
    const res = await handleRequest(new Request('https://myntos.no/finnes-ikke'), env);
    expect(res.status).toBe(404);
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(res.headers.get('ETag')).toBeNull();
    expect(res.headers.get('Vary')).toContain('Cookie');
    expect(await res.text()).toContain('Siden finnes ikke');
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('supports HEAD on missing assets and missing pages without caching', async () => {
    const env = fakeRoutedAssets({
      '/404': () =>
        new Response(null, {
          status: 200,
          headers: { 'Content-Type': 'text/html; charset=utf-8' },
        }),
    });
    const missingAsset = await handleRequest(
      new Request('https://myntos.no/_astro/missing.js', { method: 'HEAD' }),
      env,
    );
    expect(missingAsset.status).toBe(404);
    expect(missingAsset.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(await missingAsset.text()).toBe('');

    const missingPage = await handleRequest(
      new Request('https://myntos.no/finnes-ikke', { method: 'HEAD' }),
      env,
    );
    expect(missingPage.status).toBe(404);
    expect(missingPage.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(await missingPage.text()).toBe('');
  });

  it('returns 405 with Cache-Control: no-store for non-GET/HEAD requests', async () => {
    const res = await handleRequest(
      new Request('https://myntos.no/_astro/company.C2HJWaP9.js', { method: 'POST' }),
      fakeRoutedAssets({}),
    );
    expect(res.status).toBe(405);
    expect(res.headers.get('Allow')).toBe('GET, HEAD');
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
  });

  it('preserves trailing-slash redirects from Cloudflare Static Assets', async () => {
    const env = fakeRoutedAssets({
      '/kontantstrom': () =>
        new Response(null, {
          status: 307,
          headers: { Location: '/kontantstrom/' },
        }),
    });
    const res = await handleRequest(new Request('https://myntos.no/kontantstrom'), env);
    expect(res.status).toBe(307);
    expect(res.headers.get('Location')).toBe('/kontantstrom/');
    expect(res.headers.get('X-Frame-Options')).toBe('SAMEORIGIN');
  });

  it('routes /_astro/* through the Worker in wrangler.deploy.jsonc with not_found_handling: none', () => {
    const raw = readFileSync(join(process.cwd(), 'wrangler.deploy.jsonc'), 'utf8');
    // Strip // line comments before parsing JSONC.
    const parsed = JSON.parse(raw.replace(/^\s*\/\/.*$/gm, '')) as {
      assets?: { not_found_handling?: string; run_worker_first?: string[] };
    };
    expect(parsed.assets?.not_found_handling).toBe('none');
    expect(parsed.assets?.run_worker_first).toContain('/*');
    expect(parsed.assets?.run_worker_first).not.toContain('!/_astro/*');
  });
});

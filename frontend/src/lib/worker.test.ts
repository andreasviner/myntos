/**
 * Guardrails for the Cloudflare edge Worker (`src/worker.ts`).
 *
 * Ensures every proxied response enforces the security headers mirrored from
 * `public/_headers`, hashed `/_astro/*` chunks only receive `immutable` on
 * 2xx/304 responses, and 404/4xx/5xx responses are never cached.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  handleRequest,
  hasNonCanonicalViewQuery,
  IMMUTABLE_CACHE_CONTROL,
  isHashedAssetPath,
  isSafeSameOriginRedirectLocation,
  NO_STORE_CACHE_CONTROL,
  QUERY_VARIANT_ROBOTS_TAG,
  SECURITY_HEADERS,
  type WorkerEnv,
} from '../worker';

const SAMPLE_HTML = `<!doctype html>
<html lang="nb"><head><meta charset="utf-8"><title>Myntos</title></head><body><h1>Myntos</h1></body></html>`;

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

describe('security headers and HTML passthrough', () => {
  it('serves HTML with revalidating Cache-Control and all security headers', async () => {
    const req = new Request('https://myntos.no/');
    const res = await handleRequest(req, fakeAssets(SAMPLE_HTML));
    expect(res.status).toBe(200);
    expect(await res.text()).toContain('<h1>Myntos</h1>');
    expect(res.headers.get('Cache-Control')).toBe('public, max-age=0, must-revalidate');
    expect(res.headers.get('X-Robots-Tag')).toBeNull();
    for (const [header, value] of Object.entries(SECURITY_HEADERS)) {
      expect(res.headers.get(header)).toBe(value);
    }
  });

  it('adds X-Robots-Tag: noindex, follow to HTML view/language query variants', async () => {
    expect(hasNonCanonicalViewQuery(new URLSearchParams('forside=1&lang=en'))).toBe(true);
    expect(hasNonCanonicalViewQuery(new URLSearchParams('lang=en'))).toBe(true);
    expect(hasNonCanonicalViewQuery(new URLSearchParams('app=1&theme=dark'))).toBe(true);
    expect(hasNonCanonicalViewQuery(new URLSearchParams('utm_source=test'))).toBe(false);

    for (const url of [
      'https://myntos.no/?forside=1&lang=en',
      'https://myntos.no/?lang=en',
      'https://myntos.no/personvern/?app=1',
    ]) {
      const res = await handleRequest(new Request(url), fakeAssets(SAMPLE_HTML));
      expect(res.status).toBe(200);
      expect(res.headers.get('X-Robots-Tag')).toBe(QUERY_VARIANT_ROBOTS_TAG);
    }

    const nonHtml = await handleRequest(
      new Request('https://myntos.no/api.json?lang=en'),
      fakeAssets('{"ok":true}', 'application/json'),
    );
    expect(nonHtml.headers.get('X-Robots-Tag')).toBeNull();
  });

  it('leaves non-HTML responses untouched while enforcing security headers', async () => {
    const req = new Request('https://myntos.no/api.json', {
      headers: { Cookie: 'myntos_session=tok123' },
    });
    const res = await handleRequest(req, fakeAssets('{"ok":true}', 'application/json'));
    expect(await res.text()).toBe('{"ok":true}');
    expect(res.headers.get('X-Frame-Options')).toBe('SAMEORIGIN');
  });

  it('stays in sync with every global security header declared in public/_headers', () => {
    const raw = readFileSync(join(process.cwd(), 'public', '_headers'), 'utf8');
    let currentSection = '';
    const globalHeaders: Record<string, string> = {};
    for (const rawLine of raw.split('\n')) {
      const line = rawLine.trim();
      if (line === '' || line.startsWith('#')) continue;
      if (line.startsWith('/')) {
        currentSection = line;
        // Per-file cache rules must use exact paths (never wildcards like `/llms/*`)
        // so Cloudflare Static Assets cannot attach positive caching to 404 responses.
        if (currentSection !== '/*') {
          expect(currentSection).not.toContain('*');
        }
        continue;
      }
      const idx = line.indexOf(':');
      expect(idx).toBeGreaterThan(0);
      const name = line.slice(0, idx).trim();
      const value = line.slice(idx + 1).trim();
      if (currentSection === '/*') {
        globalHeaders[name] = value;
        expect(SECURITY_HEADERS[name]).toBe(value);
      } else {
        expect(name).toBe('Cache-Control');
        expect(value).toMatch(/^public, max-age=\d+$/);
      }
    }
    expect(Object.keys(globalHeaders).sort()).toEqual(Object.keys(SECURITY_HEADERS).sort());
  });
});

describe('hashed asset caching and 404 protection', () => {
  it('recognizes /_astro/ build artifacts', () => {
    expect(isHashedAssetPath('/_astro/company.C2HJWaP9.js')).toBe(true);
    expect(isHashedAssetPath('///_astro/company.C2HJWaP9.js')).toBe(true);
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

  it('does not attach immutable Cache-Control to 3xx redirects under /_astro/*', async () => {
    const env = fakeRoutedAssets({
      '/_astro/dir': () =>
        new Response(null, {
          status: 307,
          headers: { Location: '/_astro/dir/' },
        }),
    });
    const res = await handleRequest(new Request('https://myntos.no/_astro/dir'), env);
    expect(res.status).toBe(307);
    expect(res.headers.get('Cache-Control')).not.toBe(IMMUTABLE_CACHE_CONTROL);
  });

  it('enforces SECURITY_HEADERS unconditionally even if an upstream response sets a weaker value', async () => {
    const env = fakeRoutedAssets({
      '/': () =>
        new Response(SAMPLE_HTML, {
          status: 200,
          headers: {
            'Content-Type': 'text/html; charset=utf-8',
            'X-Frame-Options': 'ALLOWALL',
            'Content-Security-Policy': "frame-ancestors *",
          },
        }),
    });
    const res = await handleRequest(new Request('https://myntos.no/'), env);
    expect(res.headers.get('X-Frame-Options')).toBe(SECURITY_HEADERS['X-Frame-Options']);
    expect(res.headers.get('Content-Security-Policy')).toBe(
      SECURITY_HEADERS['Content-Security-Policy'],
    );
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

  it('blocks double-slash / backslash request paths and unsafe cross-origin 3xx redirects', async () => {
    expect(isSafeSameOriginRedirectLocation('/kontantstrom/', 'https://myntos.no/kontantstrom')).toBe(true);
    expect(isSafeSameOriginRedirectLocation('//evil.example/', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('/\\evil.example/', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('https://evil.example/', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('/%2e/%2f/evil.example', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('https://myntos.no/%2fevil.example', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('https://user@myntos.no/', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('/konto/%0d%0aSet-Cookie:a=1', 'https://myntos.no/x')).toBe(false);
    // Leading/trailing control characters must be rejected BEFORE .trim() strips them.
    expect(isSafeSameOriginRedirectLocation('\r\n/konto/', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('/konto/\r\n', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('\t/konto/', 'https://myntos.no/x')).toBe(false);
    expect(isSafeSameOriginRedirectLocation('/konto/\u0000', 'https://myntos.no/x')).toBe(false);

    const doubleSlash = await handleRequest(
      new Request('https://myntos.no//evil.example'),
      fakeRoutedAssets({
        '//evil.example': () =>
          new Response(null, { status: 307, headers: { Location: '//evil.example/' } }),
      }),
    );
    expect(doubleSlash.status).toBe(404);
    expect(doubleSlash.headers.get('Location')).toBeNull();
    expect(doubleSlash.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);

    const unsafeRedirect = await handleRequest(
      new Request('https://myntos.no/weird'),
      fakeRoutedAssets({
        '/weird': () =>
          new Response(null, { status: 307, headers: { Location: '//evil.example/phish' } }),
      }),
    );
    expect(unsafeRedirect.status).toBe(404);
    expect(unsafeRedirect.headers.get('Location')).toBeNull();
    expect(unsafeRedirect.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);

    let assetsCalled = false;
    const guardEnv: WorkerEnv = {
      ASSETS: {
        async fetch() {
          assetsCalled = true;
          return new Response(SAMPLE_HTML, { status: 200 });
        },
      },
    };
    for (const rawUrl of [
      'https://myntos.no/%2fevil.example',
      'https://myntos.no/%5cevil.example',
      'https://myntos.no/%2Fevil.example',
      'https://myntos.no/\\evil.example',
      'https://myntos.no/konto/%5cevil',
      'https://myntos.no/konto/%0d%0aheader',
      'https://myntos.no/konto/%00null',
      'https://myntos.no/\r\n/konto/',
      'https://myntos.no/\t/evil.example',
    ]) {
      const fakeReq = { method: 'GET', url: rawUrl } as unknown as Request;
      const blocked = await handleRequest(fakeReq, guardEnv);
      expect(blocked.status, `expected 404 for ${rawUrl}`).toBe(404);
      expect(blocked.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
      expect(blocked.headers.get('Location')).toBeNull();
    }
    expect(assetsCalled).toBe(false);
  });

  it('never attaches or preserves immutable Cache-Control when HTML is served under /_astro/*', async () => {
    const env = fakeRoutedAssets({
      '/_astro/fallback.js': () =>
        new Response(SAMPLE_HTML, {
          status: 200,
          headers: {
            'Content-Type': 'text/html; charset=utf-8',
            'Cache-Control': IMMUTABLE_CACHE_CONTROL,
          },
        }),
    });
    const res = await handleRequest(new Request('https://myntos.no/_astro/fallback.js'), env);
    expect(res.status).toBe(200);
    expect(res.headers.get('Cache-Control')).not.toBe(IMMUTABLE_CACHE_CONTROL);
    expect(res.headers.get('Cache-Control')).toBe('public, max-age=0, must-revalidate');

    const xhtmlEnv = fakeRoutedAssets({
      '/_astro/fallback.xhtml': () =>
        new Response('<html xmlns="http://www.w3.org/1999/xhtml"/>', {
          status: 200,
          headers: {
            'Content-Type': 'application/xhtml+xml; charset=utf-8',
            'Cache-Control': IMMUTABLE_CACHE_CONTROL,
          },
        }),
    });
    const xhtmlRes = await handleRequest(
      new Request('https://myntos.no/_astro/fallback.xhtml?lang=en'),
      xhtmlEnv,
    );
    expect(xhtmlRes.status).toBe(200);
    expect(xhtmlRes.headers.get('Cache-Control')).toBe('public, max-age=0, must-revalidate');
    expect(xhtmlRes.headers.get('X-Robots-Tag')).toBe(QUERY_VARIANT_ROBOTS_TAG);
  });

  it('returns 400 Bad Request with no-store on malformed request URLs and enforces connect-src in CSP', async () => {
    let assetsCalled = false;
    const env: WorkerEnv = {
      ASSETS: {
        async fetch() {
          assetsCalled = true;
          return new Response(SAMPLE_HTML, { status: 200 });
        },
      },
    };
    const badReq = { method: 'GET', url: 'not-a-valid-url' } as unknown as Request;
    const res = await handleRequest(badReq, env);
    expect(res.status).toBe(400);
    expect(await res.text()).toBe('Bad Request');
    expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    expect(res.headers.get('X-Content-Type-Options')).toBe('nosniff');
    expect(assetsCalled).toBe(false);

    const csp = SECURITY_HEADERS['Content-Security-Policy'] ?? '';
    expect(csp).toContain("connect-src 'self' https://api.myntos.no https://challenges.cloudflare.com https://status-api.myntos.no");
  });

  it('keeps SECURITY_HEADERS in exact parity with public/_headers /* rules', () => {
    const raw = readFileSync(join(process.cwd(), 'public', '_headers'), 'utf8');
    const lines = raw.split('\n');
    const starIndex = lines.findIndex((line) => line.trim() === '/*');
    expect(starIndex).toBeGreaterThanOrEqual(0);
    const parsed: Record<string, string> = {};
    for (let i = starIndex + 1; i < lines.length; i += 1) {
      const line = lines[i] ?? '';
      if (line.trim() === '' || (!line.startsWith(' ') && !line.startsWith('\t'))) break;
      const sep = line.indexOf(':');
      if (sep !== -1) {
        parsed[line.slice(0, sep).trim()] = line.slice(sep + 1).trim();
      }
    }
    expect(parsed).toEqual(SECURITY_HEADERS);
  });
});

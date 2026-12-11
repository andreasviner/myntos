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
  SECURITY_HEADERS,
  shouldStripGoogleTag,
  type WorkerEnv,
} from '../worker';

const SAMPLE_HTML = `<!doctype html>
<html lang="nb"><head><meta charset="utf-8"><script data-myntos-google-tag-init>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}gtag('config','AW-847451431');</script><script async src="https://www.googletagmanager.com/gtag/js?id=AW-847451431" data-myntos-google-tag="AW-847451431"></script><title>Myntos</title></head><body><h1>Myntos</h1></body></html>`;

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

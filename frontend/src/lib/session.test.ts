/**
 * `?neste=` is read after a login, so a value that leaves the site sends a
 * person who has just signed in on the real page to a look-alike asking them to
 * sign in again.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { clearClientSessionState, safeNext } from './session';

describe('safeNext', () => {
  it('keeps a page of our own, with its query and anchor', () => {
    expect(safeNext('/bilag/')).toBe('/bilag/');
    expect(safeNext('/invitasjon/?token=abc#svar')).toBe('/invitasjon/?token=abc#svar');
  });

  it('sends anything else to the front page', () => {
    expect(safeNext(null)).toBe('/');
    expect(safeNext('')).toBe('/');
    expect(safeNext('https://evil.example/')).toBe('/');
    expect(safeNext('//evil.example/')).toBe('/');
    expect(safeNext('javascript:alert(1)')).toBe('/');
  });

  it('is not fooled by what the URL parser reads as a second slash', () => {
    // Each of these starts with a single slash and still lands on evil.example.
    expect(safeNext('/\\evil.example/')).toBe('/');
    expect(safeNext('/\\/evil.example/')).toBe('/');
    expect(safeNext('/\t/evil.example/')).toBe('/');
    expect(safeNext('/\n/evil.example/')).toBe('/');
    expect(safeNext('/\r/evil.example/')).toBe('/');
  });
});

/**
 * Every page's source, as Vite reads it (see indexing.test.ts for the same
 * grep). `?raw` hands over the text without compiling the `.astro`.
 */
const pageSources = import.meta.glob<string>('../pages/**/*.astro', {
  query: '?raw',
  import: 'default',
  eager: true,
});

describe('can', () => {
  it('is asked only whether a company may be added to an account', () => {
    // «Faktura», «Kontakter» and «Betaling» asked the account whether the caller
    // could write in the books, and a colleague invited to one company holds no
    // role in the account that owns it: an «Eier» was shown «Du har lesetilgang»
    // on all three (2026-10-23). Anything about a set of books is canInCompany.
    const calls = Object.entries(pageSources).flatMap(([file, source]) =>
      [...source.matchAll(/\bcan\(\s*[^,]+,[^,]+,\s*'([^']+)'\s*\)/g)].map(
        (match) => `${file}: ${match[1]}`,
      ),
    );
    // If this ever finds nothing, the grep is broken, not the pages.
    expect(calls.length).toBeGreaterThan(0);
    expect(calls.filter((call) => !call.endsWith(': organization:manage'))).toEqual([]);
  });
});

describe('clearClientSessionState', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('scrubs auth hints, company chrome, analyse cache, and sensitive sessionStorage keys', () => {
    const local = new Map<string, string>([
      ['myntos.signed-in', '1'],
      ['myntos.company', '{"id":1,"name":"Test AS"}'],
      ['myntos.chrome', '{"user":"Ola"}'],
      ['myntos.analyse.1', 'cached'],
      ['myntos.analyse.2', 'cached'],
      ['myntos.theme', 'dark'],
    ]);
    const sess = new Map<string, string>([
      ['myntos.pending-invite', 'tok-123'],
      ['myntos.pending-signup', 'email'],
      ['unrelated', 'keep'],
    ]);
    const mk = (m: Map<string, string>): Storage => ({
      get length() {
        return m.size;
      },
      clear: () => m.clear(),
      getItem: (k) => m.get(k) ?? null,
      key: (i) => [...m.keys()][i] ?? null,
      removeItem: (k) => {
        m.delete(k);
      },
      setItem: (k, v) => {
        m.set(k, v);
      },
    });
    const dataset: Record<string, string> = { auth: 'inn' };
    vi.stubGlobal('window', { localStorage: mk(local), sessionStorage: mk(sess) });
    vi.stubGlobal('document', { documentElement: { dataset } });

    clearClientSessionState();

    expect(dataset.auth).toBe('ut');

    expect(local.has('myntos.signed-in')).toBe(false);
    expect(local.has('myntos.company')).toBe(false);
    expect(local.has('myntos.chrome')).toBe(false);
    expect(local.has('myntos.analyse.1')).toBe(false);
    expect(local.has('myntos.analyse.2')).toBe(false);
    expect(local.get('myntos.theme')).toBe('dark');
    expect(sess.has('myntos.pending-invite')).toBe(false);
    expect(sess.has('myntos.pending-signup')).toBe(false);
    expect(sess.get('unrelated')).toBe('keep');
  });
});

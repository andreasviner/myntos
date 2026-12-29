/**
 * `?neste=` is read after a login, so a value that leaves the site sends a
 * person who has just signed in on the real page to a look-alike asking them to
 * sign in again.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  clearClientSessionState,
  safeLoginContinuePath,
  safeNext,
  safeRedirectPath,
} from './session';

describe('safeNext / safeRedirectPath', () => {
  it('keeps a page of our own, with its query and anchor', () => {
    expect(safeNext('/bilag/')).toBe('/bilag/');
    expect(safeNext('/invitasjon/?token=abc#svar')).toBe('/invitasjon/?token=abc#svar');
    expect(safeRedirectPath('/faktura/?tab=utkast#top')).toBe('/faktura/?tab=utkast#top');
    expect(safeRedirectPath('/')).toBe('/');
  });

  it('sends anything else to the fallback', () => {
    expect(safeNext(null)).toBe('/');
    expect(safeNext('')).toBe('/');
    expect(safeRedirectPath(undefined)).toBe('/');
    expect(safeRedirectPath(123 as unknown as string)).toBe('/');
    expect(safeRedirectPath('   ')).toBe('/');
    expect(safeRedirectPath(' /faktura/')).toBe('/');
    expect(safeNext('https://evil.example/')).toBe('/');
    expect(safeNext('//evil.example/')).toBe('/');
    expect(safeRedirectPath('///evil.example/')).toBe('/');
    expect(safeNext('javascript:alert(1)')).toBe('/');
    expect(safeRedirectPath('https://evil.example/', '/oversikt/')).toBe('/oversikt/');
  });

  it('is not fooled by backslashes, control chars, encoded slashes, or dot-segment tricks', () => {
    for (const attack of [
      '/\\evil.example/',
      '/\\/evil.example/',
      '/foo\\bar',
      '/\t/evil.example/',
      '/\n/evil.example/',
      '/\r/evil.example/',
      '/\u0000/evil.example/',
      '/%2f/evil.example/',
      '/%2F/evil.example/',
      '/%2f%2fevil.example/',
      '/%5cevil.example/',
      '%2f%2fevil.example/',
      '/a/..//evil.example/',
      '/.//evil.example/',
      '/%2e//evil.example/',
      '/a/../%2f/evil.example/',
    ]) {
      expect(safeRedirectPath(attack)).toBe('/');
      expect(safeNext(attack)).toBe('/');
    }
  });

  it('prevents self-redirect loops on /logg-inn and /registrer (case-insensitively)', () => {
    expect(safeLoginContinuePath('/faktura/')).toBe('/faktura/');
    expect(safeLoginContinuePath('/invitasjon/')).toBe('/invitasjon/');
    expect(safeLoginContinuePath('/logg-inn')).toBe('/');
    expect(safeLoginContinuePath('/logg-inn/')).toBe('/');
    expect(safeLoginContinuePath('/Logg-Inn/?neste=/bilag/')).toBe('/');
    expect(safeLoginContinuePath('/LOGG-INN#top')).toBe('/');
    expect(safeLoginContinuePath('/registrer')).toBe('/');
    expect(safeLoginContinuePath('/Registrer/?neste=/faktura/')).toBe('/');
    expect(safeLoginContinuePath('/logg-inn-hjelp/')).toBe('/logg-inn-hjelp/');
    expect(safeLoginContinuePath('//evil.example/')).toBe('/');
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
      ['myntos.altinn-return', '{"companyId":1,"at":123}'],
      ['myntos.faktura-list-state.v1:1', '{"status":"alle"}'],
      ['myntos.setup-dismissed.1', '1'],
      ['myntos_hide_agent_invite_warning:42', '1'],
      ['myntos_hide_psd2_fee_confirm:42', '1'],
      ['myntos.ki-niva', 'thinking'],
      ['myntos.community-card-dismissed', '1'],
      ['myntos.theme', 'dark'],
    ]);
    const sess = new Map<string, string>([
      ['myntos.pending-invite', 'tok-123'],
      ['myntos.ki.handoff', '{"kind":"ki_chat"}'],
      ['myntos.ehf-oppsett', '{"companyId":1}'],
      ['myntos.bekreft-selskap', '1'],
      ['myntos_psd2_return_ctx', '{"companyId":1}'],
      ['myntos.psd2-auto-fetch:1', '12345'],
      ['myntos.psd2-auto-fetch:2', '67890'],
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
    expect(local.has('myntos.altinn-return')).toBe(false);
    expect(local.has('myntos.faktura-list-state.v1:1')).toBe(false);
    expect(local.has('myntos.setup-dismissed.1')).toBe(false);
    expect(local.has('myntos_hide_agent_invite_warning:42')).toBe(false);
    expect(local.has('myntos_hide_psd2_fee_confirm:42')).toBe(false);
    expect(local.has('myntos.ki-niva')).toBe(false);
    expect(local.has('myntos.community-card-dismissed')).toBe(false);
    expect(local.get('myntos.theme')).toBe('dark');
    expect(sess.has('myntos.pending-invite')).toBe(false);
    expect(sess.has('myntos.ki.handoff')).toBe(false);
    expect(sess.has('myntos.ehf-oppsett')).toBe(false);
    expect(sess.has('myntos.bekreft-selskap')).toBe(false);
    expect(sess.has('myntos_psd2_return_ctx')).toBe(false);
    expect(sess.has('myntos.psd2-auto-fetch:1')).toBe(false);
    expect(sess.has('myntos.psd2-auto-fetch:2')).toBe(false);
    expect(sess.get('unrelated')).toBe('keep');
  });
});

interface FakeElement {
  hidden: boolean;
  disabled?: boolean;
  textContent: string;
  querySelector: (selector: string) => FakeElement | null;
  querySelectorAll: (selector: string) => FakeElement[];
}

function makeStorage(initial: Record<string, string> = {}): {
  map: Map<string, string>;
  storage: Storage;
} {
  const map = new Map<string, string>(Object.entries(initial));
  const storage: Storage = {
    get length() {
      return map.size;
    },
    clear: () => map.clear(),
    getItem: (k) => map.get(k) ?? null,
    key: (i) => [...map.keys()][i] ?? null,
    removeItem: (k) => {
      map.delete(k);
    },
    setItem: (k, v) => {
      map.set(k, v);
    },
  };
  return { map, storage };
}

function setupSessionDom(options: { signedIn?: boolean; pathname?: string } = {}) {
  const initialLocal: Record<string, string> = options.signedIn
    ? {
        'myntos.signed-in': '1',
        'myntos.chrome': '{"user":"Ada","companies":1}',
        'myntos.company': '{"id":7,"name":"Eksempel AS","verified":true}',
      }
    : {};
  const { map: local, storage: localStorage } = makeStorage(initialLocal);
  const { storage: sessionStorage } = makeStorage();

  const retryButton: FakeElement = {
    hidden: false,
    disabled: false,
    textContent: 'Prøv igjen',
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  const detailNode: FakeElement = {
    hidden: false,
    textContent: 'Prøv igjen om et øyeblikk.',
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  const notice: FakeElement = {
    hidden: true,
    textContent: '',
    querySelector: (sel) => {
      if (sel === '[data-session-retry]') return retryButton;
      if (sel === '[data-session-unreachable-detail]') return detailNode;
      return null;
    },
    querySelectorAll: () => [],
  };
  const loader: FakeElement = {
    hidden: false,
    textContent: '',
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  const mainPage: FakeElement = {
    hidden: false,
    textContent: '',
    querySelector: () => null,
    querySelectorAll: (sel) => (sel === '.loading-box' ? [loader] : []),
  };

  const dataset: Record<string, string> = { auth: options.signedIn ? 'inn' : 'ut' };
  const dispatched: Array<{ type: string; detail: unknown }> = [];
  const reload = vi.fn();
  const location = {
    pathname: options.pathname ?? '/faktura/',
    search: '',
    href: `https://myntos.no${options.pathname ?? '/faktura/'}`,
    reload,
  };

  vi.stubGlobal('CustomEvent', class FakeCustomEvent<T> {
    type: string;
    detail: T;
    constructor(type: string, init?: { detail?: T }) {
      this.type = type;
      this.detail = init?.detail as T;
    }
  });
  vi.stubGlobal('window', {
    localStorage,
    sessionStorage,
    location,
    addEventListener: vi.fn(),
  });
  vi.stubGlobal('document', {
    documentElement: { dataset },
    querySelector: (sel: string) => {
      if (sel === '[data-session-unreachable]') return notice;
      if (sel === 'main.page') return mainPage;
      return null;
    },
    querySelectorAll: () => [],
    dispatchEvent: (event: { type: string; detail: unknown }) => {
      dispatched.push({ type: event.type, detail: event.detail });
      return true;
    },
  });

  return { local, dataset, notice, retryButton, detailNode, loader, location, reload, dispatched };
}

describe('session resilience during transient network / 5xx outages', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('keeps a signed-in user in place and suppresses login redirect on slow network timeout', async () => {
    vi.useFakeTimers();
    const env = setupSessionDom({ signedIn: true, pathname: '/faktura/' });

    const fetchMock = vi.fn().mockImplementation(async () => {
      vi.advanceTimersByTime(15_000);
      throw new TypeError('Failed to fetch');
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const mod = await import('./session');
    const session = await mod.loadSession();

    expect(session).toBeNull();
    expect(mod.sessionStatus()).toBe('unreachable');
    expect(mod.isSessionUnreachable()).toBe(true);
    // Slow timeout (> 4s) must not stall the user for a second full timeout.
    expect(fetchMock).toHaveBeenCalledTimes(1);

    mod.applyChrome(session);

    // Hints, auth shell, and company name survive untouched.
    expect(env.dataset.auth).toBe('inn');
    expect(env.local.get('myntos.signed-in')).toBe('1');
    expect(env.local.get('myntos.chrome')).toBe('{"user":"Ada","companies":1}');
    expect(env.local.get('myntos.company')).toBe('{"id":7,"name":"Eksempel AS","verified":true}');
    // Must not announce signed-out when the API is merely unreachable.
    expect(env.dataset.sessionReady).toBeUndefined();
    expect(env.dispatched).toEqual([]);
    // Connection banner is shown.
    expect(env.notice.hidden).toBe(false);

    // Authenticated page calls redirectToLogin(): must stay put and stop spinner.
    mod.redirectToLogin();
    expect(env.location.href).toBe('https://myntos.no/faktura/');
    expect(env.loader.hidden).toBe(true);
  });

  it('absorbs a brief fast 502 deploy restart with one short retry', async () => {
    vi.useFakeTimers();
    const env = setupSessionDom({ signedIn: true, pathname: '/kontantstrom/' });

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('Bad Gateway', { status: 502 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            user: {
              id: 1,
              email: 'ada@example.no',
              full_name: 'Ada',
              email_verified: true,
              has_password: true,
              providers: [],
            },
            memberships: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const mod = await import('./session');
    const promise = mod.loadSession();
    await vi.advanceTimersByTimeAsync(1200);
    const session = await promise;

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(session?.user.email).toBe('ada@example.no');
    expect(mod.sessionStatus()).toBe('authenticated');

    mod.applyChrome(session);
    expect(env.dataset.auth).toBe('inn');
    expect(env.dataset.sessionReady).toBe('true');
    expect(env.notice.hidden).toBe(true);
    expect(env.dispatched).toHaveLength(1);
  });

  it('still clears hints and redirects to /logg-inn/ on a confirmed 401', async () => {
    const env = setupSessionDom({ signedIn: true, pathname: '/faktura/' });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Ikke innlogget', code: 'unauthenticated' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    vi.resetModules();

    const mod = await import('./session');
    const session = await mod.loadSession();

    expect(session).toBeNull();
    expect(mod.sessionStatus()).toBe('unauthenticated');
    expect(mod.isSessionUnreachable()).toBe(false);

    mod.applyChrome(session);
    expect(env.dataset.auth).toBe('ut');
    expect(env.local.has('myntos.signed-in')).toBe(false);
    expect(env.local.has('myntos.chrome')).toBe(false);
    expect(JSON.parse(env.local.get('myntos.company') ?? '{}')).toEqual({
      id: 7,
      name: '',
      verified: false,
    });
    expect(env.dataset.sessionReady).toBe('true');
    expect(env.notice.hidden).toBe(true);

    mod.redirectToLogin();
    expect(env.location.href).toBe('/logg-inn/?neste=%2Ffaktura%2F');
  });

  it('does not show the connection banner to signed-out visitors on public pages', async () => {
    vi.useFakeTimers();
    const env = setupSessionDom({ signedIn: false, pathname: '/priser/' });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async () => {
        vi.advanceTimersByTime(10_000);
        throw new TypeError('Failed to fetch');
      }),
    );
    vi.resetModules();

    const mod = await import('./session');
    const session = await mod.loadSession();
    mod.applyChrome(session);

    expect(env.dataset.auth).toBe('ut');
    expect(env.notice.hidden).toBe(true);
    expect(env.dispatched).toEqual([]);
  });

  it('shows the banner without redirecting when retry fails, and reloads once API answers again', async () => {
    vi.useFakeTimers();
    const env = setupSessionDom({ signedIn: true, pathname: '/bilag/' });
    const fetchMock = vi
      .fn()
      // Initial /auth/me fails after > 4s (slow timeout, no automatic retry)
      .mockImplementationOnce(async () => {
        vi.advanceTimersByTime(10_000);
        throw new TypeError('Failed to fetch');
      })
      // First manual retry still fails
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      // Second manual retry gets 200 OK
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            user: {
              id: 1,
              email: 'ada@example.no',
              full_name: 'Ada',
              email_verified: true,
              has_password: true,
              providers: [],
            },
            memberships: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      );
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const mod = await import('./session');
    await mod.loadSession();
    mod.applyChrome(null);
    expect(env.notice.hidden).toBe(false);

    const first = await mod.retrySessionConnection();
    expect(first).toBe(false);
    expect(env.reload).not.toHaveBeenCalled();
    expect(env.retryButton.disabled).toBe(false);
    expect(env.detailNode.textContent).toContain('Fortsatt ingen kontakt');

    const second = await mod.retrySessionConnection();
    expect(second).toBe(true);
    expect(env.reload).toHaveBeenCalledTimes(1);
  });

  it('scrubs per-company and per-user mottak/onboarding localStorage hints on sign-out', async () => {
    setupSessionDom({ signedIn: true, pathname: '/innkommende/' });
    window.localStorage.setItem('myntos.mottak.recent_accounts.7', '["6800"]');
    window.localStorage.setItem('myntos.mottak.direct_account.42', '1');
    window.localStorage.setItem('myntos.first-run-dismissed', '{"7":true}');
    window.localStorage.setItem('myntos.import-invite-dismissed', '{"7":true}');
    window.localStorage.setItem('myntos.ehf-nudge-skjult', '["7"]');
    vi.resetModules();

    const mod = await import('./session');
    mod.clearClientSessionState({ keepCompanyId: true });
    expect(window.localStorage.getItem('myntos.mottak.recent_accounts.7')).toBe('["6800"]');

    mod.clearClientSessionState();
    expect(window.localStorage.getItem('myntos.mottak.recent_accounts.7')).toBeNull();
    expect(window.localStorage.getItem('myntos.mottak.direct_account.42')).toBeNull();
    expect(window.localStorage.getItem('myntos.first-run-dismissed')).toBeNull();
    expect(window.localStorage.getItem('myntos.import-invite-dismissed')).toBeNull();
    expect(window.localStorage.getItem('myntos.ehf-nudge-skjult')).toBeNull();
  });

  it('clears cached lastSession and pending idempotency keys on clearClientSessionState()', async () => {
    setupSessionDom({ signedIn: true, pathname: '/logg-inn/' });
    let fetchCalls = 0;
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      fetchCalls += 1;
      if (String(url).includes('/auth/me')) {
        return new Response(
          JSON.stringify({
            user: {
              id: 7,
              email: 'ada@example.no',
              full_name: 'Ada',
              email_verified: true,
              has_password: true,
              providers: [],
            },
            memberships: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      throw new TypeError('Failed to fetch');
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const mod = await import('./session');
    const api = await import('./api');
    const firstSession = await mod.loadSession();
    expect(firstSession?.user.email).toBe('ada@example.no');

    // Trigger a transient write failure so an idempotency key is cached.
    await expect(
      api.json('/api/v1/companies/7/parties', 'POST', { name: 'Kunde AS' }),
    ).rejects.toThrow();

    // Clear session without reloading (e.g. "Logg ut" on /logg-inn/).
    mod.clearClientSessionState();

    // Patching cached user preferences must NOT revive the signed-out session.
    mod.patchCachedSessionUser({ hide_agent_invite_warning: true });
    const countBefore = fetchCalls;
    await mod.loadSession();
    expect(fetchCalls).toBe(countBefore + 1);
  });

  it('can preserve myntos.pending-invite when switching accounts during invitation acceptance', async () => {
    setupSessionDom({ signedIn: true, pathname: '/invitasjon/' });
    window.sessionStorage.setItem('myntos.pending-invite', '{"token":"inv-123"}');
    window.sessionStorage.setItem('myntos.ki.handoff', '{"prompt":"secret"}');
    vi.resetModules();

    const mod = await import('./session');
    mod.clearClientSessionState({ keepPendingInvite: true });
    expect(window.sessionStorage.getItem('myntos.pending-invite')).toBe('{"token":"inv-123"}');
    expect(window.sessionStorage.getItem('myntos.ki.handoff')).toBeNull();

    mod.clearClientSessionState();
    expect(window.sessionStorage.getItem('myntos.pending-invite')).toBeNull();
  });

  it('prevents an in-flight loadSession() from resurrecting state after clearClientSessionState() and scrubs dataset/window hints', async () => {
    const env = setupSessionDom({ signedIn: true, pathname: '/faktura/' });
    env.dataset.company = '7';
    env.dataset.portalOnly = 'true';
    env.dataset.salesOnly = 'true';
    env.dataset.quotesOnly = 'true';
    (window as unknown as { myntosCompany?: unknown; myntosHint?: unknown }).myntosCompany = {
      id: 7,
      name: 'Eksempel AS',
    };
    (window as unknown as { myntosHint?: unknown }).myntosHint = { user: 'Ada', companies: 1 };

    let resolveFetch!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveFetch = resolve;
          }),
      ),
    );
    vi.resetModules();

    const mod = await import('./session');
    const inflight = mod.loadSession();

    // Sign out before the slow /auth/me response returns.
    mod.clearClientSessionState();
    expect(env.dataset.company).toBeUndefined();
    expect(env.dataset.portalOnly).toBeUndefined();
    expect(env.dataset.salesOnly).toBeUndefined();
    expect(env.dataset.quotesOnly).toBeUndefined();
    expect((window as unknown as { myntosCompany?: unknown }).myntosCompany).toBeUndefined();
    expect((window as unknown as { myntosHint?: unknown }).myntosHint).toBeUndefined();

    // Late resolution from the pre-logout request must not restore authenticated status.
    resolveFetch(
      new Response(
        JSON.stringify({
          user: {
            id: 1,
            email: 'ada@example.no',
            full_name: 'Ada',
            email_verified: true,
            has_password: true,
            providers: [],
          },
          memberships: [],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const settled = await inflight;
    expect(settled).toBeNull();
    expect(mod.sessionStatus()).toBe('unauthenticated');
  });

  it('clears [data-session-company] and [data-session-name] DOM slots on confirmed 401 in applyChrome(null)', async () => {
    const companySlot = { textContent: 'Eksempel AS' };
    const nameSlot = { textContent: 'Ada Lovelace' };
    const env = setupSessionDom({ signedIn: true, pathname: '/faktura/' });
    vi.stubGlobal('document', {
      documentElement: { dataset: env.dataset },
      querySelector: () => null,
      querySelectorAll: (sel: string) =>
        sel === '[data-session-company]'
          ? [companySlot]
          : sel === '[data-session-name]'
            ? [nameSlot]
            : [],
      dispatchEvent: () => true,
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Ikke innlogget', code: 'unauthenticated' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    vi.resetModules();

    const mod = await import('./session');
    const clearHook = vi.fn();
    mod.registerSessionClearHook(clearHook);
    env.dataset.books = 'ja';
    env.dataset.portalOnly = 'true';
    (window as unknown as { myntosCompany?: unknown; myntosHint?: unknown }).myntosCompany = {
      id: 7,
      name: 'Eksempel AS',
    };
    (window as unknown as { myntosHint?: unknown }).myntosHint = { user: 'Ada', companies: 1 };

    const session = await mod.loadSession();
    mod.applyChrome(session);

    expect(companySlot.textContent).toBe('');
    expect(nameSlot.textContent).toBe('');
    expect(env.dataset.books).toBeUndefined();
    expect(env.dataset.portalOnly).toBeUndefined();
    expect((window as unknown as { myntosCompany?: unknown }).myntosCompany).toBeUndefined();
    expect((window as unknown as { myntosHint?: unknown }).myntosHint).toBeUndefined();
    expect(clearHook).toHaveBeenCalledTimes(1);
  });

  it('returns false from signedInHint() if localStorage.getItem throws', async () => {
    vi.stubGlobal('window', {
      localStorage: {
        getItem() {
          throw new Error('storage blocked');
        },
      },
    });
    vi.resetModules();
    const mod = await import('./session');
    expect(mod.signedInHint()).toBe(false);
  });
});

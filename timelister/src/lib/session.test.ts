import { afterEach, describe, expect, it, vi } from 'vitest';
import { safeLoginContinuePath, safeNext, safeRedirectPath } from './session';

describe('safeNext / safeRedirectPath (timelister)', () => {
  it('accepts safe relative paths on the portal origin', () => {
    expect(safeNext('/')).toBe('/');
    expect(safeNext('/ki/')).toBe('/ki/');
    expect(safeNext('/godkjenning/?uke=2026-05-01#top')).toBe('/godkjenning/?uke=2026-05-01#top');
    expect(safeRedirectPath('/faktura/?tab=utkast#top')).toBe('/faktura/?tab=utkast#top');
  });

  it('rejects protocol-relative, backslash, control-char, encoded-slash, dot-segment, and external redirects', () => {
    for (const bad of [
      null,
      undefined,
      '',
      ' /ki/',
      '//evil.example/steal',
      '///evil.example/steal',
      '/\\evil.example/steal',
      '/foo\\bar',
      '/\t/evil.example/steal',
      '/\n/evil.example/steal',
      '/\r/evil.example/steal',
      '/\u0000/evil.example/steal',
      '/%2f/evil.example/steal',
      '/%2f%2fevil.example/steal',
      '/%5cevil.example/steal',
      '%2f%2fevil.example/steal',
      '/a/..//evil.example/steal',
      '/.//evil.example/steal',
      '/%2e//evil.example/steal',
      'https://evil.example/steal',
      'javascript:alert(1)',
    ]) {
      expect(safeNext(bad)).toBe('/');
      expect(safeRedirectPath(bad)).toBe('/');
    }
    expect(safeRedirectPath('https://evil.example', '/ki/')).toBe('/ki/');
  });

  it('prevents self-redirect loops back onto /logg-inn in safeLoginContinuePath', () => {
    expect(safeLoginContinuePath('/ki/')).toBe('/ki/');
    expect(safeLoginContinuePath('/logg-inn/')).toBe('/');
    expect(safeLoginContinuePath('/logg-inn')).toBe('/');
    expect(safeLoginContinuePath('/LOGG-INN/?neste=%2Fki%2F')).toBe('/');
    expect(safeLoginContinuePath('//evil.example/steal')).toBe('/');
  });
});

describe('requirePortalContext (timelister)', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function setupStorage(initial: Record<string, string>) {
    const map = new Map(Object.entries(initial));
    const storage: Storage = {
      get length() {
        return map.size;
      },
      clear: () => map.clear(),
      getItem: (k) => map.get(k) ?? null,
      key: (i) => [...map.keys()][i] ?? null,
      removeItem: (k) => void map.delete(k),
      setItem: (k, v) => void map.set(k, v),
    };
    return { map, storage };
  }

  it('keeps auth state and company name intact on a network timeout', async () => {
    vi.useFakeTimers();
    const { map, storage } = setupStorage({
      'myntos.timelister.company': JSON.stringify({ id: 9, name: 'Test AS', verified: true }),
    });
    const dataset: Record<string, string> = { auth: 'inn' };
    const replace = vi.fn();
    vi.stubGlobal('window', {
      localStorage: storage,
      sessionStorage: setupStorage({}).storage,
      location: { pathname: '/', search: '', replace },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('document', {
      documentElement: { dataset },
      getElementById: () => null,
      addEventListener: vi.fn(),
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockImplementation(async () => {
        vi.advanceTimersByTime(10_000);
        throw new TypeError('Failed to fetch');
      }),
    );
    vi.resetModules();

    const { requirePortalContext } = await import('./session');
    await expect(requirePortalContext()).rejects.toMatchObject({ status: 0, code: 'network' });
    expect(replace).not.toHaveBeenCalled();
    expect(dataset.auth).toBe('inn');
    expect(JSON.parse(map.get('myntos.timelister.company') ?? '{}')).toEqual({
      id: 9,
      name: 'Test AS',
      verified: true,
    });
  });

  it('clears auth state, logos, idempotency keys, error reporting, forgets company name, and redirects on 401', async () => {
    const { map, storage } = setupStorage({
      'myntos.timelister.company': JSON.stringify({ id: 9, name: 'Test AS', verified: true }),
    });
    const sess = setupStorage({
      'myntos.logo.9': '{"v":"1","d":"data:image/png;base64,AA=="}',
    });
    const dataset: Record<string, string> = { auth: 'inn' };
    const replace = vi.fn();
    vi.stubGlobal('window', {
      localStorage: storage,
      sessionStorage: sess.storage,
      location: { pathname: '/ki/', search: '', replace },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('document', {
      documentElement: { dataset },
      getElementById: () => null,
      addEventListener: vi.fn(),
    });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Ikke innlogget' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const { prepareIdempotency } = await import('./idempotency');
    const { setClientErrorReportingEnabled, reportClientError } = await import('./clienterrors');
    setClientErrorReportingEnabled(true);
    const beforeIdemp = prepareIdempotency('/api/v1/companies/9/timelister/meg/registreringer', {
      method: 'POST',
      body: '{"hours":"7.5"}',
    });

    const { requirePortalContext } = await import('./session');
    await expect(requirePortalContext()).resolves.toBeNull();
    expect(replace).toHaveBeenCalledWith('/logg-inn/?neste=%2Fki%2F');
    expect(dataset.auth).toBeUndefined();
    expect(sess.map.has('myntos.logo.9')).toBe(false);
    reportClientError('caught_error', new Error('after-401'));
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/klientfeil'))).toBe(false);
    const afterIdemp = prepareIdempotency('/api/v1/companies/9/timelister/meg/registreringer', {
      method: 'POST',
      body: '{"hours":"7.5"}',
    });
    expect(afterIdemp.key).not.toBe(beforeIdemp.key);
    expect(JSON.parse(map.get('myntos.timelister.company') ?? '{}')).toEqual({
      id: 9,
      name: '',
      verified: false,
    });
  });

  it('clearPortalSessionState scrubs company, logos, pending invite, and auth dataset', async () => {
    const local = setupStorage({
      'myntos.timelister.company': JSON.stringify({ id: 9, name: 'Test AS', verified: true }),
      'myntos_hide_agent_invite_warning:42': '1',
      'myntos.theme': 'dark',
    });
    const sess = setupStorage({
      'myntos.logo.9': '{"v":"1","d":"data:image/png;base64,AA=="}',
      'myntos.pending-invite': 'tok-xyz',
      unrelated: 'keep',
    });
    const dataset: Record<string, string> = { auth: 'inn' };
    vi.stubGlobal('window', {
      localStorage: local.storage,
      sessionStorage: sess.storage,
    });
    vi.stubGlobal('document', {
      documentElement: { dataset },
    });
    vi.resetModules();

    const { clearPortalSessionState } = await import('./session');
    const { prepareIdempotency } = await import('./idempotency');
    const firstIdemp = prepareIdempotency('/api/v1/companies/9/timelister/meg/registreringer', {
      method: 'POST',
      body: '{"hours":"7.5"}',
    });
    clearPortalSessionState({ keepPendingInvite: true });
    const afterClearIdemp = prepareIdempotency('/api/v1/companies/9/timelister/meg/registreringer', {
      method: 'POST',
      body: '{"hours":"7.5"}',
    });
    expect(afterClearIdemp.key).not.toBe(firstIdemp.key);
    expect(local.map.has('myntos.timelister.company')).toBe(false);
    expect(local.map.has('myntos_hide_agent_invite_warning:42')).toBe(false);
    expect(local.map.get('myntos.theme')).toBe('dark');
    expect(sess.map.has('myntos.logo.9')).toBe(false);
    expect(sess.map.get('myntos.pending-invite')).toBe('tok-xyz');
    expect(dataset.auth).toBeUndefined();

    dataset.auth = 'inn';
    clearPortalSessionState();
    expect(sess.map.has('myntos.pending-invite')).toBe(false);
    expect(sess.map.get('unrelated')).toBe('keep');
    expect(dataset.auth).toBeUndefined();
  });

  it('prefers a company with time:self:read over a revisor/faktura/tilbud companies[0] when no company is saved', async () => {
    const { storage } = setupStorage({});
    const sess = setupStorage({});
    vi.stubGlobal('window', {
      localStorage: storage,
      sessionStorage: sess.storage,
      location: { pathname: '/', search: '', replace: vi.fn() },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      getElementById: () => null,
      querySelectorAll: () => [],
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    });
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.endsWith('/auth/me')) {
        return new Response(
          JSON.stringify({
            user: { id: 1, email: 'u@example.com', full_name: 'User', email_verified: true },
            memberships: [],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.endsWith('/companies')) {
        return new Response(
          JSON.stringify([
            {
              id: 1,
              name: 'Salg AS',
              orgnr: '911111111',
              role: 'faktura',
              permissions: ['invoices:read', 'invoices:write', 'quotes:read'],
            },
            {
              id: 2,
              name: 'Eget Selskap AS',
              orgnr: '922222222',
              role: 'ansatt',
              permissions: ['time:self:read', 'time:self:write', 'employee:self:read'],
            },
          ]),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      throw new Error(`Unexpected URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const { myntosReturnUrl, requirePortalContext } = await import('./session');
    const ctx = await requirePortalContext();
    expect(ctx?.company?.id).toBe(2);

    expect(
      myntosReturnUrl({
        id: 10,
        name: 'Faktura AS',
        orgnr: '911111111',
        role: 'faktura',
        permissions: ['invoices:read', 'quotes:read'],
      } as never),
    ).toBe('https://myntos.no/faktura/');
    expect(
      myntosReturnUrl({
        id: 11,
        name: 'Tilbud AS',
        orgnr: '911111111',
        role: 'tilbud',
        permissions: ['quotes:read'],
      } as never),
    ).toBe('https://myntos.no/tilbud/');
    expect(
      myntosReturnUrl({
        id: 12,
        name: 'Revisor AS',
        orgnr: '911111111',
        role: 'revisor',
        permissions: ['ledger:read', 'invoices:read'],
      } as never),
    ).toBe('https://myntos.no/');
  });
});

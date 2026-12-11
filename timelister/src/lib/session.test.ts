import { afterEach, describe, expect, it, vi } from 'vitest';
import { safeNext } from './session';

describe('safeNext (timelister)', () => {
  it('accepts safe relative paths on the portal origin', () => {
    expect(safeNext('/')).toBe('/');
    expect(safeNext('/ki/')).toBe('/ki/');
    expect(safeNext('/godkjenning/?uke=2026-05-01#top')).toBe('/godkjenning/?uke=2026-05-01#top');
  });

  it('rejects protocol-relative, backslash, control-char, and external redirects', () => {
    for (const bad of [
      null,
      undefined,
      '',
      '//evil.example/steal',
      '/\\evil.example/steal',
      '/\t/evil.example/steal',
      '/\n/evil.example/steal',
      'https://evil.example/steal',
      'javascript:alert(1)',
    ]) {
      expect(safeNext(bad)).toBe('/');
    }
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

  it('clears auth state, forgets company name, and redirects on 401', async () => {
    const { map, storage } = setupStorage({
      'myntos.timelister.company': JSON.stringify({ id: 9, name: 'Test AS', verified: true }),
    });
    const dataset: Record<string, string> = { auth: 'inn' };
    const replace = vi.fn();
    vi.stubGlobal('window', {
      localStorage: storage,
      sessionStorage: setupStorage({}).storage,
      location: { pathname: '/ki/', search: '', replace },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('document', {
      documentElement: { dataset },
      getElementById: () => null,
      addEventListener: vi.fn(),
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: 'Ikke innlogget' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    );
    vi.resetModules();

    const { requirePortalContext } = await import('./session');
    await expect(requirePortalContext()).resolves.toBeNull();
    expect(replace).toHaveBeenCalledWith('/logg-inn/?neste=%2Fki%2F');
    expect(dataset.auth).toBeUndefined();
    expect(JSON.parse(map.get('myntos.timelister.company') ?? '{}')).toEqual({
      id: 9,
      name: '',
      verified: false,
    });
  });
});

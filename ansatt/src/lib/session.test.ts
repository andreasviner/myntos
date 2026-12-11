import { afterEach, describe, expect, it, vi } from 'vitest';
import { safeNext } from './session';

describe('safeNext (ansatt)', () => {
  it('accepts safe relative paths on the portal origin', () => {
    expect(safeNext('/')).toBe('/');
    expect(safeNext('/lonn/')).toBe('/lonn/');
    expect(safeNext('/vakter/?uke=2026-05-01#mine')).toBe('/vakter/?uke=2026-05-01#mine');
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

describe('requirePortalContext (ansatt)', () => {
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

  it('throws without redirecting or wiping company name on a network timeout', async () => {
    vi.useFakeTimers();
    const { map, storage } = setupStorage({
      'myntos.ansatt.company': JSON.stringify({ id: 9, name: 'Test AS', verified: true }),
    });
    const replace = vi.fn();
    vi.stubGlobal('window', {
      localStorage: storage,
      sessionStorage: setupStorage({}).storage,
      location: { pathname: '/lonn/', search: '', replace },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: { auth: 'inn' } },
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
    expect(JSON.parse(map.get('myntos.ansatt.company') ?? '{}')).toEqual({
      id: 9,
      name: 'Test AS',
      verified: true,
    });
  });

  it('redirects to /logg-inn/ and clears company name on 401', async () => {
    const { map, storage } = setupStorage({
      'myntos.ansatt.company': JSON.stringify({ id: 9, name: 'Test AS', verified: true }),
    });
    const replace = vi.fn();
    vi.stubGlobal('window', {
      localStorage: storage,
      sessionStorage: setupStorage({}).storage,
      location: { pathname: '/lonn/', search: '', replace },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: { auth: 'inn' } },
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
    expect(replace).toHaveBeenCalledWith('/logg-inn/?neste=%2Flonn%2F');
    expect(JSON.parse(map.get('myntos.ansatt.company') ?? '{}')).toEqual({
      id: 9,
      name: '',
      verified: false,
    });
  });
});

/**
 * The record that decides which company every page is about.
 *
 * These are the tests the frontend did not have when one company's name was
 * painted above another company's figures. Each one names the failure it is
 * standing in front of, because the module is small enough that a test which
 * only restates the implementation would be worth nothing.
 *
 * `lib/tenant.ts` decides its answer once per page load and caches it, so every
 * test imports the module fresh: `vi.resetModules()` plus a dynamic import is
 * what a new page load looks like from inside the module.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Company } from './api';

/** A `localStorage` a test can read, write and break on purpose. */
function fakeStorage(initial: Record<string, string> = {}) {
  const items = new Map(Object.entries(initial));
  return {
    items,
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key),
    clear: () => items.clear(),
    key: (index: number) => [...items.keys()][index] ?? null,
    get length() {
      return items.size;
    },
  };
}

type Store = ReturnType<typeof fakeStorage>;

/** A fresh module, the way a page load gets one, over the given storage. */
async function load(store: Store) {
  vi.stubGlobal('window', { localStorage: store });
  vi.resetModules();
  return import('./tenant');
}

/** Only the fields the record is built from; the rest never reaches storage. */
function company(id: number, name: string, verified = true): Company {
  return { id, name, verified } as Company;
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

describe('reading the stored choice', () => {
  it('reads back a record it wrote', async () => {
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany(company(12, 'DIALGA AS'));

    const reloaded = await load(store);
    expect(reloaded.activeCompany()).toEqual({ id: 12, name: 'DIALGA AS', verified: true });
    expect(reloaded.activeCompanyId()).toBe(12);
  });

  it('records isPrivate when the company has no orgnr', async () => {
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany({
      id: 42,
      name: 'Ola Privat',
      orgnr: null,
      is_private: true,
      verified: false,
    } as Company);

    const reloaded = await load(store);
    expect(reloaded.activeCompany()).toEqual({
      id: 42,
      name: 'Ola Privat',
      verified: false,
      isPrivate: true,
    });
  });

  it('keeps the id but paints no name for a value written before the record existed', async () => {
    // The key used to hold a bare id. It parses as a *number* rather than
    // throwing, which is why this is a branch in `parse` and not a catch, and
    // it was a real bug in the first draft of that function: the choice was
    // silently dropped and every existing browser jumped to its first company.
    const tenant = await load(fakeStorage({ 'myntos.company': '12' }));
    expect(tenant.activeCompany()).toEqual({ id: 12, name: '', verified: false });
  });

  it('refuses nonsense rather than throwing on it', async () => {
    // Whatever an older version wrote, or whatever somebody typed into their
    // own devtools. A header that fills in late beats a header that throws.
    for (const raw of ['not json', 'null', '{}', '{"id":0,"name":"x"}', '{"id":3}']) {
      const tenant = await load(fakeStorage({ 'myntos.company': raw }));
      expect(tenant.activeCompany(), raw).toBeNull();
    }
  });

  it('survives a browser that refuses storage', async () => {
    // Private-mode Safari throws on access, not on use.
    vi.stubGlobal('window', {
      get localStorage(): Storage {
        throw new Error('nope');
      },
    });
    vi.resetModules();
    const tenant = await import('./tenant');
    expect(tenant.activeCompany()).toBeNull();
    expect(() => tenant.setActiveCompany(company(1, 'Lindeman Technologies AS'))).not.toThrow();
  });
});

describe('the id and the name are one value', () => {
  it('writes both from one Company, so neither can be set without the other', async () => {
    // The bug this module exists for: /nytt-selskap/ stored the new company's
    // id and left the previous company's name in place, so the next page load
    // painted one company's name above another company's figures. There is no
    // longer an entry point that takes an id.
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany(company(7, 'Klient To AS', false));

    const stored: unknown = JSON.parse(store.getItem('myntos.company') ?? 'null');
    expect(stored).toEqual({ id: 7, name: 'Klient To AS', verified: false });
  });

  it('drops the name but keeps the id when the session turns out to be gone', async () => {
    // /auth/me answers the same way for an expired cookie and an unreachable
    // API. Keeping the name would show the previous account's company to the
    // next person to sign in; dropping the id would send a regnskapsfører back
    // to their first client every time the API hiccups.
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany(company(12, 'DIALGA AS'));

    tenant.forgetActiveCompanyName();

    expect(tenant.activeCompany()).toEqual({ id: 12, name: '', verified: false });
    const reloaded = await load(store);
    expect(reloaded.activeCompany()).toEqual({ id: 12, name: '', verified: false });
  });

  it('forgets everything on sign-out', async () => {
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany(company(12, 'DIALGA AS'));

    tenant.clearActiveCompany();

    expect(tenant.activeCompany()).toBeNull();
    expect(store.getItem('myntos.company')).toBeNull();
  });

  it('persists isPrivate for a private individual without orgnr and omits it for businesses', async () => {
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany({
      id: 42,
      name: 'Ola Grunneier',
      orgnr: null,
      is_private: true,
      verified: false,
    } as Company);

    const reloaded = await load(store);
    expect(reloaded.activeCompany()).toEqual({
      id: 42,
      name: 'Ola Grunneier',
      verified: false,
      isPrivate: true,
    });
  });
});

describe('a second tab', () => {
  it('cannot move this page onto another company', async () => {
    // Two clients open in two tabs is an ordinary Tuesday. The page that is
    // already drawn keeps the company it was drawn for: following the other
    // tab would leave half of one company's figures under the other's name.
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany(company(12, 'DIALGA AS'));

    store.setItem(
      'myntos.company',
      JSON.stringify({ id: 99, name: 'Lindeman Technologies AS', verified: true }),
    );

    expect(tenant.activeCompanyId()).toBe(12);
    expect(tenant.activeCompany()?.name).toBe('DIALGA AS');
  });

  it('is noticed, so the page can say so instead of pretending', async () => {
    const store = fakeStorage();
    const tenant = await load(store);
    tenant.setActiveCompany(company(12, 'DIALGA AS'));
    expect(tenant.activeCompanyMovedElsewhere()).toBe(false);

    store.setItem('myntos.company', JSON.stringify({ id: 99, name: 'Annet AS', verified: true }));
    expect(tenant.activeCompanyMovedElsewhere()).toBe(true);

    // A rename of the same company is not a switch, and must not raise a notice
    // telling the reader to reload for no reason.
    store.setItem('myntos.company', JSON.stringify({ id: 12, name: 'DIALGA AS', verified: false }));
    expect(tenant.activeCompanyMovedElsewhere()).toBe(false);
  });
});

describe('tenant consistency wall canonicalization in api/core', () => {
  it('blocks dot-segment, percent-encoded, double-slash, case, and fragment bypasses before fetch', async () => {
    const store = fakeStorage({
      'myntos.company': JSON.stringify({ id: 12, name: 'DIALGA AS', verified: true }),
    });
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('window', { localStorage: store });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const core = await import('./api/core');

    const bypassPaths = [
      '/api/v1/companies/12/../99/summary',
      '/api/v1/companies/12/%2e%2e/99/summary',
      '/api/v1/companies/%39%39/summary',
      '/api/v1/%63ompanies/99/summary',
      '/api/v1//companies//99/summary',
      '//api/v1/companies/99/summary',
      '/api/v1/companies/99#frag',
      '/API/v1/Companies/99/summary',
      '/api/v1/companies/+99/summary',
      '/api/v1/companies/%2b99/summary',
      '/api/v1/companies/%2099/summary',
      '/api/v1/companies/%20%2b99%20/summary',
    ];

    for (const path of bypassPaths) {
      expect(core.companyInPath(path), path).toBe(99);
      await expect(core.request(path), path).rejects.toBeInstanceOf(core.WrongCompanyError);
      await expect(core.requestBlob(path), path).rejects.toBeInstanceOf(core.WrongCompanyError);
    }

    // Non-relative / protocol-relative paths are refused even for non-company endpoints
    // so same-origin (API_BASE_URL === "") builds never leak credentials cross-origin.
    for (const badPath of ['//evil.example/steal', 'https://evil.example/steal', '/api\\evil', '/api/\n']) {
      await expect(core.request(badPath), badPath).rejects.toMatchObject({
        name: 'ApiError',
        code: 'invalid_path',
      });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('refuses mismatched companyId vs path in fetchCompanyBlob even before activeCompany is cached', async () => {
    const fetchMock = vi.fn(async () => new Response('%PDF-1.7', { status: 200 }));
    vi.stubGlobal('window', { localStorage: fakeStorage({}) });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const core = await import('./api/core');
    await expect(
      core.fetchCompanyBlob(12, '/api/v1/companies/99/faktura/5/pdf', {
        allowedTypes: core.PDF_FILE_TYPES,
      }),
    ).rejects.toBeInstanceOf(core.WrongCompanyError);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('ignores prototype-inherited company_id in assertCompanyScope and wraps mid-body stream drops as network ApiError', async () => {
    const store = fakeStorage({
      'myntos.company': JSON.stringify({ id: 12, name: 'DIALGA AS', verified: true }),
    });
    const brokenResponse = {
      ok: true,
      status: 200,
      headers: new Headers({ 'Content-Type': 'application/json' }),
      text: async () => {
        throw new TypeError('network stream aborted');
      },
      arrayBuffer: async () => {
        throw new TypeError('network stream aborted');
      },
    } as unknown as Response;
    vi.stubGlobal('window', { localStorage: store });
    vi.stubGlobal('fetch', vi.fn(async () => brokenResponse));
    vi.resetModules();

    const core = await import('./api/core');
    const inherited = Object.create({ company_id: 99 }) as Record<string, unknown>;
    inherited.id = 1;
    expect(() => core.assertCompanyScope(12, inherited)).not.toThrow();

    await expect(core.request('/api/v1/companies/12/summary')).rejects.toMatchObject({
      name: 'ApiError',
      status: 0,
      code: 'network',
    });
    await expect(core.requestBlob('/api/v1/companies/12/export')).rejects.toMatchObject({
      name: 'ApiError',
      status: 0,
      code: 'network',
    });
  });

  it('walks nested objects, envelope arrays, and stringified company_id in assertCompanyScope without looping on cycles', async () => {
    vi.stubGlobal('window', { localStorage: fakeStorage(storedCompanyRecord(12)) });
    vi.resetModules();
    const core = await import('./api/core');

    // Nested envelope array mismatch
    expect(() =>
      core.assertCompanyScope(12, { items: [{ id: 1, company_id: 12 }, { id: 2, company_id: 99 }], total: 2 }),
    ).toThrow(core.WrongCompanyError);

    // Deeply nested object mismatch with stringified or signed company_id
    expect(() =>
      core.assertCompanyScope(12, { data: { meta: { company_id: '99' } } }),
    ).toThrow(core.WrongCompanyError);
    expect(() =>
      core.assertCompanyScope(12, { data: { meta: { company_id: '+99' } } }),
    ).toThrow(core.WrongCompanyError);

    // Matching nested records and cyclic object graphs pass cleanly
    const cyclic: Record<string, unknown> = { company_id: 12, nested: [{ company_id: '12' }] };
    cyclic.self = cyclic;
    expect(() => core.assertCompanyScope(12, cyclic)).not.toThrow();
  });

  it('re-checks active company after fetch resolves and preserves AbortError on aborted requests', async () => {
    const store = fakeStorage(storedCompanyRecord(12));
    vi.stubGlobal('window', { localStorage: store });
    vi.resetModules();

    const tenant = await import('./tenant');
    const core = await import('./api/core');

    // Mid-flight company switch in the same page refuses the stale company's response
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        tenant.setActiveCompany(company(99, 'Annet AS'));
        return new Response(JSON.stringify({ id: 1, company_id: 12 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
    await expect(core.request('/api/v1/companies/12/summary')).rejects.toBeInstanceOf(
      core.WrongCompanyError,
    );

    // Aborted signal rethrows AbortError instead of wrapping it as ApiError('network')
    const controller = new AbortController();
    controller.abort();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new DOMException('Aborted', 'AbortError');
      }),
    );
    await expect(
      core.request('/api/v1/companies/99/summary', { signal: controller.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
    await expect(
      core.requestBlob('/api/v1/companies/99/export', { signal: controller.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('freezes ActiveCompany records, handles throwing getItem, and marks 999xxxxxx sandbox orgnrs as isTest', async () => {
    vi.stubGlobal('window', {
      localStorage: {
        getItem() {
          throw new Error('blocked');
        },
        setItem() {
          throw new Error('blocked');
        },
        removeItem() {
          throw new Error('blocked');
        },
      },
    });
    vi.resetModules();
    const blockedTenant = await import('./tenant');
    expect(blockedTenant.activeCompany()).toBeNull();
    expect(blockedTenant.activeCompanyMovedElsewhere()).toBe(false);

    const store = fakeStorage();
    const tenant = await load(store);
    const active = tenant.setActiveCompany({
      id: 55,
      name: 'Sandbox AS',
      orgnr: '999123456',
      verified: false,
    } as Company);
    expect(Object.isFrozen(active)).toBe(true);
    expect(active.isTest).toBe(true);
    expect(JSON.parse(store.getItem('myntos.company') ?? '{}')).toMatchObject({
      id: 55,
      isTest: true,
    });
  });
});

function storedCompanyRecord(id: number): Record<string, string> {
  return { 'myntos.company': JSON.stringify({ id, name: `Company ${id}`, verified: true }) };
}

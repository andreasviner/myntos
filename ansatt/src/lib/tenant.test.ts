import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

function makeStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => {
      store.delete(k);
    },
    setItem: (k: string, v: string) => {
      store.set(k, v);
    },
  };
}

describe('ansattportal tenant consistency wall', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.stubGlobal('window', { localStorage: makeStorage() });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('enforces outward and inward company pinning via WrongCompanyError', async () => {
    const tenant = await import('./tenant');
    const apiMod = await import('./api');

    tenant.setActiveCompany({
      id: 11,
      organization_id: 1,
      orgnr: '999000010',
      name: 'Fjord AS',
      verified: true,
      ki_enabled: true,
      agent_access_enabled: false,
      role: 'ansatt',
      permissions: ['employee:self:read', 'employee:self:write'],
    });

    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(apiMod.request('/api/v1/companies/12/ansatt/oversikt')).rejects.toBeInstanceOf(
      apiMod.WrongCompanyError,
    );
    expect(fetchMock).not.toHaveBeenCalled();

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ company_id: 12, company_name: 'Lekket AS' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await expect(apiMod.request('/api/v1/companies/11/ansatt/oversikt')).rejects.toBeInstanceOf(
      apiMod.WrongCompanyError,
    );
  });
});

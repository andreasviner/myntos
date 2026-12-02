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

describe('timelister tenant consistency wall', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.stubGlobal('window', { localStorage: makeStorage() });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('freezes the chosen company for the page load and flags cross-tab changes', async () => {
    const tenant = await import('./tenant');
    tenant.setActiveCompany({
      id: 42,
      organization_id: 1,
      orgnr: '999000010',
      name: 'Nordlys AS',
      verified: true,
      ki_enabled: true,
      agent_access_enabled: false,
      role: 'ansatt',
      permissions: ['time:self:read', 'time:self:write'],
    });
    expect(tenant.activeCompanyId()).toBe(42);
    expect(tenant.companyChangedInOtherTab()).toBe(false);

    // Simulate another tab writing a different company id into localStorage
    window.localStorage.setItem(
      'myntos.timelister.company',
      JSON.stringify({ id: 99, name: 'Annet AS', verified: false }),
    );
    expect(tenant.activeCompanyId()).toBe(42);
    expect(tenant.companyChangedInOtherTab()).toBe(true);
  });

  it('blocks outward and inward cross-company requests with WrongCompanyError', async () => {
    const tenant = await import('./tenant');
    const apiMod = await import('./api');

    tenant.setActiveCompany({
      id: 7,
      organization_id: 1,
      orgnr: '999000010',
      name: 'Nordlys AS',
      verified: false,
      ki_enabled: true,
      agent_access_enabled: false,
      role: 'ansatt',
      permissions: ['time:self:read'],
    });

    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    // Outward block: requesting company 8 while company 7 is active must not call fetch
    await expect(apiMod.request('/api/v1/companies/8/timelister/meg/uke')).rejects.toBeInstanceOf(
      apiMod.WrongCompanyError,
    );
    expect(fetchMock).not.toHaveBeenCalled();

    // Inward block: server body returning company_id 8 for a company 7 request
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ company_id: 8, total_worked_hours: '7.50' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await expect(apiMod.request('/api/v1/companies/7/timelister/meg/uke')).rejects.toBeInstanceOf(
      apiMod.WrongCompanyError,
    );
  });
});

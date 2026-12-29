/**
 * Shared per-portal company tenant consistency wall.
 *
 * Mirrors Myntos's frontend `lib/tenant.ts`:
 * 1. One record (`id`, `name`, `verified`) written atomically from a `Company`.
 * 2. Frozen per page load so switching company in another tab never mixes two
 *    companies on screen.
 * 3. Asserted on every `/api/v1/companies/{id}/...` request and response inside
 *    `api_core.ts`.
 */

export interface ActiveCompany {
  id: number;
  name: string;
  verified: boolean;
}

export interface TenantCompanyInput {
  id: number;
  name: string;
  verified: boolean;
}

export interface TenantStore<TCompany extends TenantCompanyInput = TenantCompanyInput> {
  activeCompany: () => ActiveCompany | null;
  activeCompanyId: () => number | null;
  setActiveCompany: (company: TCompany) => ActiveCompany;
  clearActiveCompany: () => void;
  forgetActiveCompanyName: () => void;
  companyChangedInOtherTab: () => boolean;
}

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function safeGetItem(key: string): string | null {
  try {
    return storage()?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

function parse(raw: string): ActiveCompany | null {
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof value !== 'object' || value === null) return null;
  const record = value as Record<string, unknown>;
  if (!Number.isSafeInteger(record.id) || (record.id as number) <= 0) return null;
  if (typeof record.name !== 'string') return null;
  return Object.freeze({
    id: record.id as number,
    name: record.name,
    verified: record.verified === true,
  });
}

export function createTenantStore<TCompany extends TenantCompanyInput = TenantCompanyInput>(
  activeKey: string,
): TenantStore<TCompany> {
  let frozen: ActiveCompany | null | undefined;

  function activeCompany(): ActiveCompany | null {
    if (frozen === undefined) {
      const raw = safeGetItem(activeKey);
      frozen = raw === null ? null : parse(raw);
    }
    return frozen;
  }

  function activeCompanyId(): number | null {
    return activeCompany()?.id ?? null;
  }

  function setActiveCompany(company: TCompany): ActiveCompany {
    const active: ActiveCompany = Object.freeze({
      id: company.id,
      name: company.name,
      verified: company.verified === true,
    });
    frozen = active;
    try {
      storage()?.setItem(activeKey, JSON.stringify(active));
    } catch {
      // Storage denied in private mode: harmless, re-fetched on next load.
    }
    return active;
  }

  function clearActiveCompany(): void {
    frozen = null;
    try {
      storage()?.removeItem(activeKey);
    } catch {
      // Ignore storage errors.
    }
  }

  function forgetActiveCompanyName(): void {
    const here = activeCompany();
    if (here === null || here.name === '') return;
    const demoted: ActiveCompany = Object.freeze({ id: here.id, name: '', verified: false });
    frozen = demoted;
    try {
      storage()?.setItem(activeKey, JSON.stringify(demoted));
    } catch {
      // Ignore storage errors.
    }
  }

  function companyChangedInOtherTab(): boolean {
    const here = activeCompanyId();
    if (here === null) return false;
    const raw = safeGetItem(activeKey);
    const stored = raw ? parse(raw) : null;
    return stored !== null && stored.id !== here;
  }

  return {
    activeCompany,
    activeCompanyId,
    setActiveCompany,
    clearActiveCompany,
    forgetActiveCompanyName,
    companyChangedInOtherTab,
  };
}

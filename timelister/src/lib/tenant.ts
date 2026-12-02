/**
 * The one company this Timelister page is about, and the consistency wall around it.
 *
 * Mirrors Myntos's frontend `lib/tenant.ts`:
 * 1. One record (`id`, `name`, `verified`) written atomically from a `Company`.
 * 2. Frozen per page load so switching company in another tab never mixes two
 *    companies on screen.
 * 3. Asserted on every `/api/v1/companies/{id}/...` request and response inside
 *    `lib/api.ts`.
 */

import type { Company } from './api';

const ACTIVE_KEY = 'myntos.timelister.company';

export interface ActiveCompany {
  id: number;
  name: string;
  verified: boolean;
}

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

let frozen: ActiveCompany | null | undefined;

function parse(raw: string): ActiveCompany | null {
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof value !== 'object' || value === null) return null;
  const record = value as Record<string, unknown>;
  if (!Number.isInteger(record.id) || (record.id as number) <= 0) return null;
  if (typeof record.name !== 'string') return null;
  return {
    id: record.id as number,
    name: record.name,
    verified: record.verified === true,
  };
}

export function activeCompany(): ActiveCompany | null {
  if (frozen === undefined) {
    const raw = storage()?.getItem(ACTIVE_KEY);
    frozen = raw === null || raw === undefined ? null : parse(raw);
  }
  return frozen;
}

export function activeCompanyId(): number | null {
  return activeCompany()?.id ?? null;
}

export function setActiveCompany(company: Company): ActiveCompany {
  const active: ActiveCompany = {
    id: company.id,
    name: company.name,
    verified: company.verified,
  };
  frozen = active;
  try {
    storage()?.setItem(ACTIVE_KEY, JSON.stringify(active));
  } catch {
    // Storage denied in private mode — harmless, re-fetched on next load.
  }
  return active;
}

export function clearActiveCompany(): void {
  frozen = null;
  try {
    storage()?.removeItem(ACTIVE_KEY);
  } catch {
    // Ignore storage refusal.
  }
}

export function forgetActiveCompanyName(): void {
  const here = activeCompany();
  if (here === null || here.name === '') return;
  const demoted: ActiveCompany = { id: here.id, name: '', verified: false };
  frozen = demoted;
  try {
    storage()?.setItem(ACTIVE_KEY, JSON.stringify(demoted));
  } catch {
    // Ignore storage errors.
  }
}

export function companyChangedInOtherTab(): boolean {
  const here = activeCompanyId();
  if (here === null) return false;
  const raw = storage()?.getItem(ACTIVE_KEY);
  const stored = raw ? parse(raw) : null;
  return stored !== null && stored.id !== here;
}

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { CashForecast, Company, SaftImport, Summary } from './api';
import {
  dismissFirstRun,
  dismissImportInvite,
  firstRunActionsFor,
  hasActionableImportJob,
  isFirstRunDismissed,
  isImportInviteDismissed,
  isZeroForecast,
  shouldShowFirstRunHub,
} from './dashboard_onboarding';

function makeCompany(overrides: Partial<Company> = {}): Company {
  return {
    id: 42,
    organization_id: 1,
    orgnr: '912345678',
    name: 'Nordmann AS',
    address_line: 'Storgata 1',
    postal_code: '0150',
    city: 'Oslo',
    vat_registered: true,
    in_foretaksregisteret: true,
    organisation_form: 'AS',
    first_financial_year: 2026,
    bank_account: null,
    bank_accounts: [],
    verified: false,
    is_private: false,
    is_test: false,
    permissions: ['ledger:read', 'ledger:write', 'organization:manage'],
    ...overrides,
  } as Company;
}

function makeSummary(overrides: Partial<Summary> = {}): Summary {
  return {
    financial_year: 2026,
    total_in: '0.00',
    total_out: '0.00',
    net: '0.00',
    entry_count: 0,
    vat_position: '0.00',
    vat_settled: '0.00',
    by_type: [],
    ...overrides,
  } as Summary;
}

function makeForecast(overrides: Partial<CashForecast> = {}): CashForecast {
  return {
    as_of: '2026-06-01',
    horizon_end: '2026-08-30',
    opening_balance: '0.00',
    ending_balance: '0.00',
    lowest_balance: '0.00',
    lowest_balance_date: '2026-06-01',
    goes_negative: false,
    total_inflows: '0.00',
    total_outflows: '0.00',
    warnings: [],
    ...overrides,
  } as CashForecast;
}

describe('dashboard_onboarding', () => {
  const store = new Map<string, string>();

  beforeEach(() => {
    store.clear();
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => {
          store.set(key, value);
        },
        removeItem: (key: string) => {
          store.delete(key);
        },
      },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows the Day-1 First-Action Hub only for empty writable companies without active imports or dismissal', () => {
    const company = makeCompany();
    const summary = makeSummary();
    expect(
      shouldShowFirstRunHub({
        company,
        summary,
        recentCount: 0,
        booksBehind: false,
        hasActiveImportJob: false,
        dismissed: false,
      }),
    ).toBe(true);

    expect(
      shouldShowFirstRunHub({
        company,
        summary: makeSummary({ entry_count: 1 }),
        recentCount: 0,
        booksBehind: false,
        hasActiveImportJob: false,
        dismissed: false,
      }),
    ).toBe(false);

    expect(
      shouldShowFirstRunHub({
        company,
        summary,
        recentCount: 0,
        booksBehind: true,
        hasActiveImportJob: false,
        dismissed: false,
      }),
    ).toBe(false);

    expect(
      shouldShowFirstRunHub({
        company,
        summary,
        recentCount: 0,
        booksBehind: false,
        hasActiveImportJob: true,
        dismissed: false,
      }),
    ).toBe(false);

    expect(
      shouldShowFirstRunHub({
        company,
        summary,
        recentCount: 0,
        booksBehind: false,
        hasActiveImportJob: false,
        dismissed: true,
      }),
    ).toBe(false);

    expect(
      shouldShowFirstRunHub({
        company: makeCompany({ permissions: ['ledger:read'] }),
        summary,
        recentCount: 0,
        booksBehind: false,
        hasActiveImportJob: false,
        dismissed: false,
      }),
    ).toBe(false);
  });

  it('tailors Day-1 actions for business, private individual, and test companies', () => {
    const businessActions = firstRunActionsFor(makeCompany());
    expect(businessActions.map((a) => a.href)).toEqual([
      '/tidligere-program/',
      '/faktura/',
      '/kontantstrom/?retning=ut',
    ]);

    const privateActions = firstRunActionsFor(makeCompany({ orgnr: null, is_private: true }));
    expect(privateActions.map((a) => a.href)).toEqual(['/faktura/', '/kontantstrom/?retning=inn']);

    const testActions = firstRunActionsFor(makeCompany({ is_test: true }));
    expect(testActions.map((a) => a.href)).toEqual([
      '/faktura/',
      '/kontantstrom/?retning=ut',
      '/regnskap/',
    ]);
  });

  it('persists dismissal per company id for both first-run hub and import invite', () => {
    expect(isFirstRunDismissed(42)).toBe(false);
    dismissFirstRun(42);
    expect(isFirstRunDismissed(42)).toBe(true);
    expect(isFirstRunDismissed(99)).toBe(false);

    expect(isImportInviteDismissed(42)).toBe(false);
    dismissImportInvite(42);
    expect(isImportInviteDismissed(42)).toBe(true);
    expect(isImportInviteDismissed(99)).toBe(false);
  });

  it('identifies all-zero forecasts and actionable SAF-T import jobs', () => {
    expect(isZeroForecast(makeForecast())).toBe(true);
    expect(isZeroForecast(makeForecast({ opening_balance: '100.00' }))).toBe(false);
    expect(isZeroForecast(makeForecast({ warnings: ['Lav saldo'] }))).toBe(false);

    expect(hasActionableImportJob(null)).toBe(false);
    expect(hasActionableImportJob({ status: 'posted' } as SaftImport)).toBe(false);
    expect(hasActionableImportJob({ status: 'ready' } as SaftImport)).toBe(true);
    expect(hasActionableImportJob({ status: 'failed' } as SaftImport)).toBe(true);
  });
});

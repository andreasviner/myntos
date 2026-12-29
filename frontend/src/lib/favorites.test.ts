import { afterEach, describe, expect, it, vi } from 'vitest';

import * as api from './api';
import type { CompanyCatalogue } from './api';
import {
  applyMerCompaction,
  initFavoritesChrome,
  normalizeFavoritesList,
  syncFavoritesForCompany,
  toggleFavoritePath,
} from './favorites';
import { allCatalogueDirectAccounts } from './mottak_account_picker';
import { SESSION_EVENT, clearClientSessionState } from './session';

describe('favorites navigation helpers (#46)', () => {
  it('filters unknown paths, deduplicates preserving order, and caps at 12', () => {
    const raw = [
      '/bank/',
      '/mva/',
      '/bank/',
      'https://evil.example/',
      '/not-a-real-route/',
      42,
      null,
      '  /timer/  ',
    ];
    expect(normalizeFavoritesList(raw)).toEqual(['/bank/', '/mva/', '/timer/']);

    const fifteen = [
      '/bank/',
      '/betalinger/',
      '/firmakort/',
      '/leverandorfaktura/',
      '/tilbud/',
      '/parter/',
      '/produkter/',
      '/timer/',
      '/reise/',
      '/bilag/',
      '/regnskap/',
      '/kontoplan/',
      '/mva/',
      '/lonn/',
      '/saft/',
    ];
    expect(normalizeFavoritesList(fifteen)).toHaveLength(12);
    expect(normalizeFavoritesList(fifteen)[11]).toBe('/kontoplan/');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('coalesces rapid toggleFavoritePath clicks without losing newer pins and clears cache on sign-out', async () => {
    const store = new Map<string, string>();
    const docListeners = new Map<string, Set<(event: unknown) => void>>();
    vi.stubGlobal('window', {
      location: { pathname: '/' },
      localStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => store.set(k, v),
        removeItem: (k: string) => store.delete(k),
      },
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      activeElement: null,
      getElementById: () => null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener: (name: string, fn: (event: unknown) => void) => {
        const set = docListeners.get(name) ?? new Set();
        set.add(fn);
        docListeners.set(name, set);
      },
    });

    const emitSession = (session: api.Session | null): void => {
      for (const fn of docListeners.get(SESSION_EVENT) ?? []) {
        fn({ detail: session });
      }
    };

    initFavoritesChrome();
    emitSession({
      user: {
        id: 7,
        email: 'ada@example.no',
        full_name: 'Ada',
        preferred_language: 'nb',
        favorite_nav_paths: [],
      },
      memberships: [],
    } as unknown as api.Session);

    let resolveFirst!: (value: api.AccountPreferencesResponse) => void;
    let resolveSecond!: (value: api.AccountPreferencesResponse) => void;
    const payloads: string[][] = [];
    vi.spyOn(api, 'updateAccountPreferences').mockImplementation((patch) => {
      payloads.push([...(patch.favorite_nav_paths ?? [])]);
      return new Promise<api.AccountPreferencesResponse>((resolve) => {
        if (payloads.length === 1) resolveFirst = resolve;
        else resolveSecond = resolve;
      });
    });

    const p1 = toggleFavoritePath('/bank/');
    const p2 = toggleFavoritePath('/mva/');
    await p2;
    expect(payloads).toEqual([['/bank/']]);

    // First response arrives with only ['/bank/']; must NOT revert '/mva/', and must flush ['/bank/', '/mva/'].
    resolveFirst({
      preferred_language: 'nb',
      hide_agent_invite_warning: false,
      hide_psd2_payment_fee_confirm: false,
      mottak_direct_account: false,
      favorite_nav_paths: ['/bank/'],
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(payloads).toEqual([['/bank/'], ['/bank/', '/mva/']]);

    resolveSecond({
      preferred_language: 'nb',
      hide_agent_invite_warning: false,
      hide_psd2_payment_fee_confirm: false,
      mottak_direct_account: false,
      favorite_nav_paths: ['/bank/', '/mva/'],
    });
    await p1;
    expect(JSON.parse(store.get('myntos.favorites.last') ?? '[]')).toEqual(['/bank/', '/mva/']);

    // Confirmed sign-out / 401 clears last-user cache so another user does not see previous pins.
    emitSession(null);
    expect(store.has('myntos.favorites.last')).toBe(false);
  });

  it('preserves an in-flight toggle when SESSION_EVENT arrives mid-save and resets company context on session clear', async () => {
    const store = new Map<string, string>([
      ['myntos.signed-in', '1'],
      ['myntos.favorites.last', JSON.stringify(['/bank/'])],
    ]);
    const docListeners = new Map<string, Set<(event: unknown) => void>>();
    vi.stubGlobal('window', {
      location: { pathname: '/' },
      localStorage: {
        get length() {
          return store.size;
        },
        key: (idx: number) => [...store.keys()][idx] ?? null,
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => store.set(k, v),
        removeItem: (k: string) => store.delete(k),
      },
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      activeElement: null,
      getElementById: () => null,
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener: (name: string, fn: (event: unknown) => void) => {
        const set = docListeners.get(name) ?? new Set();
        set.add(fn);
        docListeners.set(name, set);
      },
    });

    const emitSession = (session: api.Session | null): void => {
      for (const fn of docListeners.get(SESSION_EVENT) ?? []) {
        fn({ detail: session });
      }
    };

    clearClientSessionState();
    store.set('myntos.signed-in', '1');
    store.set('myntos.favorites.last', JSON.stringify(['/bank/']));
    initFavoritesChrome();

    let resolvePatch!: (value: api.AccountPreferencesResponse) => void;
    vi.spyOn(api, 'updateAccountPreferences').mockImplementation(
      () =>
        new Promise<api.AccountPreferencesResponse>((resolve) => {
          resolvePatch = resolve;
        }),
    );

    // User pins /mva/ from the pre-painted menu BEFORE /auth/me resolves.
    const savePromise = toggleFavoritePath('/mva/');
    expect(JSON.parse(store.get('myntos.favorites.last') ?? '[]')).toEqual(['/bank/', '/mva/']);

    // Stale /auth/me (started before the click) returns only ['/bank/'].
    // Must NOT overwrite the optimistic ['/bank/', '/mva/'] or abort the PATCH.
    emitSession({
      user: {
        id: 19,
        email: 'kari@example.no',
        full_name: 'Kari',
        preferred_language: 'nb',
        favorite_nav_paths: ['/bank/'],
      },
      memberships: [],
    } as unknown as api.Session);
    expect(JSON.parse(store.get('myntos.favorites.19') ?? '[]')).toEqual(['/bank/', '/mva/']);

    // Server confirms ['/bank/', '/mva/'].
    resolvePatch({
      preferred_language: 'nb',
      hide_agent_invite_warning: false,
      hide_psd2_payment_fee_confirm: false,
      mottak_direct_account: false,
      favorite_nav_paths: ['/bank/', '/mva/'],
    });
    await savePromise;
    expect(JSON.parse(store.get('myntos.favorites.19') ?? '[]')).toEqual(['/bank/', '/mva/']);

    // Syncing a company and then calling clearClientSessionState wipes in-memory state cleanly.
    syncFavoritesForCompany(
      {
        id: 1,
        organisation_form: 'AS',
        vat_registered: true,
        agent_access_enabled: true,
      } as unknown as api.Company,
      [{ id: 1 } as unknown as api.Company],
    );
    clearClientSessionState();
    expect(store.has('myntos.favorites.last')).toBe(false);
    expect(store.has('myntos.favorites.19')).toBe(false);
  });

  it('skips redundant replaceChildren in applyMerCompaction so unchanged rows keep keyboard focus', () => {
    const rowA = {
      dataset: { merHref: '/bank/', merSpecialty: '', merHomeGroup: 'bank', merOrder: '0' },
    };
    let listReplaceCalls = 0;
    const groupEl = {
      dataset: { merGroupId: 'bank', merBaseEmpty: 'false' },
      hidden: false,
      querySelector: (sel: string) => (sel === '[data-mer-group-list]' ? listEl : null),
      querySelectorAll: () => [],
    };
    const listEl = {
      children: [rowA],
      closest: () => groupEl,
      replaceChildren: (...nodes: unknown[]) => {
        listReplaceCalls += 1;
        listEl.children = nodes as typeof listEl.children;
      },
    };
    let specReplaceCalls = 0;
    const specGrid = {
      children: [] as unknown[],
      replaceChildren: (...nodes: unknown[]) => {
        specReplaceCalls += 1;
        specGrid.children = nodes;
      },
    };
    const specDetails = { hidden: true, open: false, contains: () => false, querySelector: () => null };
    const container = {
      contains: () => false,
      querySelector: (sel: string) => {
        if (sel === '[data-mer-specialty]') return specDetails;
        if (sel === '[data-mer-specialty-grid]') return specGrid;
        return null;
      },
      querySelectorAll: (sel: string) => {
        if (sel === '[data-mer-row]') return [rowA];
        if (sel === '[data-mer-group]') return [groupEl];
        return [];
      },
    };
    vi.stubGlobal('window', { location: { pathname: '/' } });
    vi.stubGlobal('document', {
      activeElement: null,
      getElementById: (id: string) => (id === 'meny-mer' ? container : null),
    });

    applyMerCompaction();
    expect(listReplaceCalls).toBe(0);
    expect(specReplaceCalls).toBe(0);
  });
});

describe('allCatalogueDirectAccounts (#41, #42)', () => {
  const sampleCatalogue: CompanyCatalogue = {
    vat_registered: true,
    vat_registered_from: null,
    vat_registered_until: null,
    segments: [],
    types: [],
    tax_codes: [],
    max_attachment_bytes: 10_000_000,
    accounts: [
      { number: '6800', description: 'Kontorrekvisita', account_type: 'kostnad' },
      { number: '3000', description: 'Salgsinntekt, avgiftspliktig', account_type: 'inntekt' },
    ],
    standard_accounts: [
      { number: '8079', description: 'Annen finansinntekt', account_type: 'inntekt' },
      { number: '6800', description: 'Kontorrekvisita', account_type: 'kostnad' },
    ],
  };

  it('merges standard_accounts (e.g. 8079) without duplicating active accounts', () => {
    const merged = allCatalogueDirectAccounts(sampleCatalogue);
    expect(merged.map((a) => a.number)).toEqual(['6800', '3000', '8079']);
    expect(merged.find((a) => a.number === '8079')?.standard).toBe(true);
    expect(merged.find((a) => a.number === '6800')?.standard).toBeUndefined();
  });

  it('adds 1500 bridge on incoming bank lines and 2400 bridge on outgoing bank lines', () => {
    const incoming = allCatalogueDirectAccounts(sampleCatalogue, { bankDirection: 'inn' });
    expect(incoming[0]?.number).toBe('1500');
    expect(incoming.some((a) => a.number === '2400')).toBe(false);
    expect(incoming.some((a) => a.number === '8079')).toBe(true);

    const outgoing = allCatalogueDirectAccounts(sampleCatalogue, { bankDirection: 'ut' });
    expect(outgoing[0]?.number).toBe('2400');
    expect(outgoing.some((a) => a.number === '1500')).toBe(false);
    expect(outgoing.some((a) => a.number === '8079')).toBe(true);
  });

  it('returns empty list when catalogue is null', () => {
    expect(allCatalogueDirectAccounts(null)).toEqual([]);
  });
});

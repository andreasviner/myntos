import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company } from './api';
import {
  applyPortalOnlyChrome,
  applyQuotesOnlyChrome,
  applySalesOnlyChrome,
  hasBooksAccess,
  hasInvoicesAccess,
  hasQuotesAccess,
  isQuotesOnlyCompany,
  isSalesOnlyCompany,
  shouldRedirectEmployeeToTimelister,
  shouldRedirectQuotesOnlyToTilbud,
  shouldRedirectSalesOnlyToFaktura,
  timelisterPortalUrl,
} from './company';
import { PUBLIC_HOME_HREF } from './homeview';

describe('shouldRedirectEmployeeToTimelister', () => {
  it('allows employee-only accounts to stay on auth, OAuth consent, password reset, and shared document routes', () => {
    for (const path of [
      '/konto/',
      '/invitasjon/',
      '/logg-inn/',
      '/nytt-passord/',
      '/frigjor-epost/',
      '/oauth-godkjenn/',
      '/vis-dokument/',
      '/fullfor-registrering/',
      '/oauth-godkjenn',
    ]) {
      expect(shouldRedirectEmployeeToTimelister(path)).toBe(false);
    }
  });

  it('redirects employee-only accounts away from accounting pages', () => {
    for (const path of ['/', '/faktura/', '/kontantstrom/', '/utvikler/']) {
      expect(shouldRedirectEmployeeToTimelister(path)).toBe(true);
    }
  });

  it('allows employee-only accounts to read the public front page via ?forside=1 or #kronel', () => {
    expect(shouldRedirectEmployeeToTimelister('/', '?forside=1')).toBe(false);
    expect(shouldRedirectEmployeeToTimelister('/', '', '#kronel')).toBe(false);
  });

  it('does not redirect employee-only accounts when viewing a 404 page', () => {
    expect(shouldRedirectEmployeeToTimelister('/finnes-ikke/', '', '', true)).toBe(false);
    expect(shouldRedirectEmployeeToTimelister('/ukjent', '', '', true)).toBe(false);
  });
});

describe('hasBooksAccess', () => {
  const makeCompany = (permissions: string[]): Company =>
    ({
      id: 1,
      name: 'Test AS',
      permissions,
    }) as Company;

  it('returns true only when the company permissions include ledger:read', () => {
    expect(hasBooksAccess(makeCompany(['ledger:read', 'ledger:write']))).toBe(true);
    expect(hasBooksAccess(makeCompany(['time:self:read', 'employee:self:read']))).toBe(false);
    expect(hasBooksAccess(makeCompany([]))).toBe(false);
    expect(hasBooksAccess(undefined)).toBe(false);
    expect(hasBooksAccess(null)).toBe(false);
  });
});

describe('timelisterPortalUrl', () => {
  it('returns the bare Timelister URL for Norwegian and appends ?lang=en for English', () => {
    expect(timelisterPortalUrl('nb')).toBe('https://timelister.myntos.no/');
    expect(timelisterPortalUrl('en')).toBe('https://timelister.myntos.no/?lang=en');
  });

  it('returns an empty string instead of throwing when no portal base URL is configured', () => {
    expect(timelisterPortalUrl('nb', '')).toBe('');
    expect(timelisterPortalUrl('en', '   ')).toBe('');
    expect(timelisterPortalUrl('nb', 'javascript:alert(1)')).toBe('');
  });
});

describe('applyPortalOnlyChrome', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('marks html[data-portal-only], points .brand to /?forside=1, and preserves ?lang=en on portal links', () => {
    const dataset: Record<string, string> = { lang: 'en' };
    let brandHref = '/';
    const brand = {
      getAttribute: (name: string) => (name === 'href' ? brandHref : null),
      setAttribute: (name: string, value: string) => {
        if (name === 'href') brandHref = value;
      },
    };
    const portalLink = { href: 'https://timelister.myntos.no/' };
    const listeners = new Map<string, () => void>();

    vi.stubGlobal('document', {
      documentElement: { dataset },
      querySelector: (selector: string) => (selector === 'a.brand' ? brand : null),
      querySelectorAll: (selector: string) => (selector === '[data-timelister-link]' ? [portalLink] : []),
      addEventListener: (event: string, fn: () => void) => listeners.set(event, fn),
    });

    applyPortalOnlyChrome(true);
    expect(dataset.portalOnly).toBe('true');
    expect(brandHref).toBe(PUBLIC_HOME_HREF);
    expect(portalLink.href).toBe('https://timelister.myntos.no/?lang=en');

    applyPortalOnlyChrome(false);
    expect(dataset.portalOnly).toBeUndefined();
    expect(brandHref).toBe('/');
  });
});

describe('quotes-only (tilbud) workspace helpers', () => {
  const makeCompany = (permissions: string[]): Company =>
    ({
      id: 1,
      name: 'Tilbud AS',
      permissions,
    }) as Company;

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('distinguishes quotes-only access from full books access and employee access', () => {
    const tilbudCo = makeCompany([
      'quotes:read',
      'quotes:write',
      'customers:read',
      'customers:write',
      'products:read',
    ]);
    const memberCo = makeCompany(['ledger:read', 'ledger:write', 'quotes:read', 'quotes:write']);
    const empCo = makeCompany(['time:self:read', 'employee:self:read']);

    expect(hasQuotesAccess(tilbudCo)).toBe(true);
    expect(isQuotesOnlyCompany(tilbudCo)).toBe(true);
    expect(hasBooksAccess(tilbudCo)).toBe(false);

    expect(hasQuotesAccess(memberCo)).toBe(true);
    expect(isQuotesOnlyCompany(memberCo)).toBe(false);

    expect(hasQuotesAccess(empCo)).toBe(false);
    expect(isQuotesOnlyCompany(empCo)).toBe(false);
  });

  it('allows quotes-only users on /tilbud/, /parter/, /produkter/, and account routes, and redirects accounting routes', () => {
    for (const path of ['/tilbud/', '/parter/', '/produkter/', '/konto/', '/invitasjon/', '/vis-dokument/']) {
      expect(shouldRedirectQuotesOnlyToTilbud(path)).toBe(false);
    }
    expect(shouldRedirectQuotesOnlyToTilbud('/', '?forside=1')).toBe(false);
    expect(shouldRedirectQuotesOnlyToTilbud('/ukjent/', '', '', true)).toBe(false);

    for (const path of ['/', '/faktura/', '/kontantstrom/', '/organisasjon/', '/klienter/', '/ki/']) {
      expect(shouldRedirectQuotesOnlyToTilbud(path)).toBe(true);
    }
  });

  it('marks html[data-quotes-only] and points .brand to /tilbud/', () => {
    const dataset: Record<string, string> = {};
    let brandHref = '/';
    const brand = {
      getAttribute: (name: string) => (name === 'href' ? brandHref : null),
      setAttribute: (name: string, value: string) => {
        if (name === 'href') brandHref = value;
      },
    };
    vi.stubGlobal('document', {
      documentElement: { dataset },
      querySelector: (selector: string) => (selector === 'a.brand' ? brand : null),
    });

    applyQuotesOnlyChrome(true);
    expect(dataset.quotesOnly).toBe('true');
    expect(brandHref).toBe('/tilbud/');

    applyQuotesOnlyChrome(false);
    expect(dataset.quotesOnly).toBeUndefined();
    expect(brandHref).toBe('/');
  });
});

describe('sales-only (faktura) workspace helpers', () => {
  const makeCompany = (permissions: string[]): Company =>
    ({
      id: 2,
      name: 'Salg AS',
      permissions,
    }) as Company;

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('distinguishes sales-only (faktura) from quotes-only (tilbud) and full books', () => {
    const fakturaCo = makeCompany([
      'invoices:read',
      'invoices:write',
      'quotes:read',
      'quotes:write',
      'customers:read',
      'customers:write',
      'products:read',
      'products:write',
    ]);
    const tilbudCo = makeCompany(['quotes:read', 'quotes:write', 'customers:read', 'products:read']);
    const memberCo = makeCompany(['ledger:read', 'ledger:write', 'invoices:read', 'invoices:write']);

    expect(hasInvoicesAccess(fakturaCo)).toBe(true);
    expect(isSalesOnlyCompany(fakturaCo)).toBe(true);
    expect(isQuotesOnlyCompany(fakturaCo)).toBe(false);
    expect(hasBooksAccess(fakturaCo)).toBe(false);

    expect(isSalesOnlyCompany(tilbudCo)).toBe(false);
    expect(isQuotesOnlyCompany(tilbudCo)).toBe(true);

    expect(isSalesOnlyCompany(memberCo)).toBe(false);
    expect(hasBooksAccess(memberCo)).toBe(true);
  });

  it('allows sales-only users on invoicing/sales routes and redirects accounting routes', () => {
    for (const path of [
      '/faktura/',
      '/massefakturering/',
      '/tilbud/',
      '/parter/',
      '/produkter/',
      '/konto/',
      '/invitasjon/',
      '/vis-dokument/',
    ]) {
      expect(shouldRedirectSalesOnlyToFaktura(path)).toBe(false);
    }
    for (const path of ['/', '/kontantstrom/', '/bilag/', '/bank/', '/organisasjon/', '/klienter/', '/ki/']) {
      expect(shouldRedirectSalesOnlyToFaktura(path)).toBe(true);
    }
  });

  it('marks html[data-sales-only] and points .brand to /faktura/', () => {
    const dataset: Record<string, string> = {};
    let brandHref = '/';
    const brand = {
      getAttribute: (name: string) => (name === 'href' ? brandHref : null),
      setAttribute: (name: string, value: string) => {
        if (name === 'href') brandHref = value;
      },
    };
    vi.stubGlobal('document', {
      documentElement: { dataset },
      querySelector: (selector: string) => (selector === 'a.brand' ? brand : null),
    });

    applySalesOnlyChrome(true);
    expect(dataset.salesOnly).toBe('true');
    expect(brandHref).toBe('/faktura/');

    applySalesOnlyChrome(false);
    expect(dataset.salesOnly).toBeUndefined();
    expect(brandHref).toBe('/');
  });
});

import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company } from './api';
import {
  applyPortalOnlyChrome,
  hasBooksAccess,
  shouldRedirectEmployeeToTimelister,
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

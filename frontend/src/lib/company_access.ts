/**
 * Access-tier helpers, redirect guards, and chrome adapters for limited
 * company roles on myntos.no (`ansatt` portal-only, `faktura` sales-only,
 * and `tilbud` quotes-only).
 *
 * Extracted from `company.ts` so company-menu orchestration and access gating
 * stay modular and well below the frontend file-size soft cap.
 */

import { ANSATT_BASE_URL, TIMELISTER_BASE_URL, type Company } from './api';
import { PUBLIC_HOME_HREF, isPublicHomeRequest } from './homeview';
import { LANG_EVENT, currentLanguage, type AppLanguage } from './i18n';
import { isIndexable } from './indexing';

/** Routes on myntos.no an employee-only (`ansatt`) account is allowed to stay on. */
const ALLOWED_WITHOUT_BOOKS = new Set([
  '/konto/',
  '/invitasjon/',
  '/logg-inn/',
  '/registrer/',
  '/timelister/',
  '/min-lonn/',
  '/glemt-passord/',
  '/nytt-passord/',
  '/bekreft-epost/',
  '/bekreft-epostbytte/',
  '/frigjor-epost/',
  '/bytt-til-epost/',
  '/oauth-godkjenn/',
  '/vis-dokument/',
  '/fullfor-registrering/',
]);

/** Working pages a quote-only (`tilbud`) workspace is allowed to use on myntos.no. */
const ALLOWED_FOR_QUOTES_ONLY = new Set(['/tilbud/', '/parter/', '/produkter/']);

/** Working pages a sales-and-invoicing (`faktura`) workspace is allowed to use on myntos.no. */
const ALLOWED_FOR_SALES_ONLY = new Set([
  '/faktura/',
  '/massefakturering/',
  '/tilbud/',
  '/parter/',
  '/produkter/',
]);

export function hasBooksAccess(company: Company | null | undefined): boolean {
  return Boolean(
    company && Array.isArray(company.permissions) && company.permissions.includes('ledger:read'),
  );
}

export function hasInvoicesAccess(company: Company | null | undefined): boolean {
  return Boolean(
    company && Array.isArray(company.permissions) && company.permissions.includes('invoices:read'),
  );
}

export function hasQuotesAccess(company: Company | null | undefined): boolean {
  return Boolean(
    company && Array.isArray(company.permissions) && company.permissions.includes('quotes:read'),
  );
}

export function isSalesOnlyCompany(company: Company | null | undefined): boolean {
  return !hasBooksAccess(company) && hasInvoicesAccess(company);
}

export function isQuotesOnlyCompany(company: Company | null | undefined): boolean {
  return !hasBooksAccess(company) && !hasInvoicesAccess(company) && hasQuotesAccess(company);
}

export function isEmployeeOnlyCompany(company: Company | null | undefined): boolean {
  return !hasBooksAccess(company) && !hasInvoicesAccess(company) && !hasQuotesAccess(company);
}

function buildPortalUrl(lang: AppLanguage, baseUrl: string): string {
  const trimmed = baseUrl.trim();
  if (!trimmed) return '';
  const base = trimmed.endsWith('/') ? trimmed : `${trimmed}/`;
  try {
    const url = new URL(base);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return '';
    if (lang === 'en') url.searchParams.set('lang', 'en');
    return url.toString();
  } catch {
    return '';
  }
}

/**
 * Build the Timelister portal entry URL, preserving `?lang=en` when English is
 * active. Returns an empty string when `PUBLIC_TIMELISTER_BASE_URL` is unset
 * (for example in self-hosted single-origin Docker builds without a separate
 * employee portal subdomain).
 */
export function timelisterPortalUrl(
  lang: AppLanguage = currentLanguage(),
  baseUrl: string = TIMELISTER_BASE_URL,
): string {
  return buildPortalUrl(lang, baseUrl);
}

/**
 * Build the Ansattportal entry URL, preserving `?lang=en` when English is
 * active. Returns an empty string when `PUBLIC_ANSATT_BASE_URL` is unset.
 */
export function ansattPortalUrl(
  lang: AppLanguage = currentLanguage(),
  baseUrl: string = ANSATT_BASE_URL,
): string {
  return buildPortalUrl(lang, baseUrl);
}

function normalizeRoutePath(pathname: string): string {
  const lower = pathname.toLowerCase().replace(/\/+$/, '');
  return lower === '' ? '/' : `${lower}/`;
}

export function shouldRedirectEmployeeToTimelister(
  pathname: string,
  search = '',
  hash = '',
  isNotFound = false,
): boolean {
  if (isNotFound) return false;
  if (isPublicHomeRequest(pathname, search, hash)) return false;
  const path = normalizeRoutePath(pathname);
  if (path === '/') return true;
  if (ALLOWED_WITHOUT_BOOKS.has(path)) return false;
  return !isIndexable(path);
}

export function shouldRedirectQuotesOnlyToTilbud(
  pathname: string,
  search = '',
  hash = '',
  isNotFound = false,
): boolean {
  if (isNotFound) return false;
  if (isPublicHomeRequest(pathname, search, hash)) return false;
  const path = normalizeRoutePath(pathname);
  if (path === '/') return true;
  if (ALLOWED_FOR_QUOTES_ONLY.has(path) || ALLOWED_WITHOUT_BOOKS.has(path)) return false;
  return !isIndexable(path);
}

export function shouldRedirectSalesOnlyToFaktura(
  pathname: string,
  search = '',
  hash = '',
  isNotFound = false,
): boolean {
  if (isNotFound) return false;
  if (isPublicHomeRequest(pathname, search, hash)) return false;
  const path = normalizeRoutePath(pathname);
  if (path === '/') return true;
  if (ALLOWED_FOR_SALES_ONLY.has(path) || ALLOWED_WITHOUT_BOOKS.has(path)) return false;
  return !isIndexable(path);
}

let portalLangBound = false;

/** Sync any `[data-timelister-link]` and `[data-ansatt-link]` anchor hrefs with config and active UI language. */
export function syncPortalReturnLinks(root: ParentNode = document): void {
  const timelisterHref = timelisterPortalUrl();
  for (const link of root.querySelectorAll<HTMLAnchorElement>('[data-timelister-link]')) {
    if (timelisterHref) {
      link.href = timelisterHref;
      link.hidden = false;
    } else {
      link.hidden = true;
    }
  }
  const ansattHref = ansattPortalUrl();
  for (const link of root.querySelectorAll<HTMLAnchorElement>('[data-ansatt-link]')) {
    if (ansattHref) {
      link.href = ansattHref;
      link.hidden = false;
    } else {
      link.hidden = true;
    }
  }
}

/**
 * Adapt shared header/banner chrome for employee-only (`ansatt`) sessions
 * reading public pages or `/konto/` on myntos.no so no link bounces them into
 * a redirect loop back to `timelister.myntos.no`.
 */
export function applyPortalOnlyChrome(isEmployeeOnly: boolean): void {
  if (typeof document === 'undefined') return;
  if (isEmployeeOnly) {
    document.documentElement.dataset.portalOnly = 'true';
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null) brand.setAttribute('href', PUBLIC_HOME_HREF);
    syncPortalReturnLinks();
    if (!portalLangBound) {
      portalLangBound = true;
      document.addEventListener(LANG_EVENT, () => {
        if (document.documentElement.dataset.portalOnly === 'true') {
          syncPortalReturnLinks();
        }
      });
    }
  } else {
    delete document.documentElement.dataset.portalOnly;
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null && brand.getAttribute('href') === PUBLIC_HOME_HREF) {
      brand.setAttribute('href', '/');
    }
  }
}

/** Adapt shared header/banner chrome for quote-only (`tilbud`) workspaces. */
export function applyQuotesOnlyChrome(isQuotesOnly: boolean): void {
  if (typeof document === 'undefined') return;
  if (isQuotesOnly) {
    document.documentElement.dataset.quotesOnly = 'true';
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null) brand.setAttribute('href', '/tilbud/');
  } else {
    delete document.documentElement.dataset.quotesOnly;
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null && brand.getAttribute('href') === '/tilbud/') {
      brand.setAttribute('href', '/');
    }
  }
}

/** Adapt shared header/banner chrome for sales-and-invoicing (`faktura`) workspaces. */
export function applySalesOnlyChrome(isSalesOnly: boolean): void {
  if (typeof document === 'undefined') return;
  if (isSalesOnly) {
    document.documentElement.dataset.salesOnly = 'true';
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null) brand.setAttribute('href', '/faktura/');
  } else {
    delete document.documentElement.dataset.salesOnly;
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null && brand.getAttribute('href') === '/faktura/') {
      brand.setAttribute('href', '/');
    }
  }
}


/**
 * Company logo cache, initials fallback, and batch loader for the company selector.
 *
 * Logos are uploaded once per company (used on invoice, credit note, quote,
 * packing slip, and reminder PDFs) and reused here to visually distinguish
 * companies in the header switcher and `/klienter/` when a person works across
 * multiple sets of books.
 *
 * Cached in `sessionStorage` (never `localStorage`) keyed by both `company.id`
 * and the backend's opaque `logo_version` tag:
 * - Zero flicker across Astro MPA navigations and company switches within a tab.
 * - Immediately invalidated when a logo is replaced or removed (`logo_version` changes).
 * - Scrubbed on sign-out and session loss (`clearCompanyLogoCache()`), and gone
 *   when the tab closes.
 * - Validated against a strict raster `data:image/(jpeg|png);base64,...` allow-list
 *   so untrusted or scriptable content can never be placed into `<img src>`.
 */

import { ApiError, getCompanyLogos } from './api';
import { reportUnexpectedError } from './clienterrors';

/** Maximum raw file size accepted by `PUT /api/v1/companies/{id}/faktura/logo`. */
export const MAX_LOGO_UPLOAD_BYTES = 2 * 1024 * 1024;

/** MIME types accepted by the logo file inputs. */
export const LOGO_ACCEPT = 'image/png,image/jpeg,image/webp';

const CACHE_PREFIX = 'myntos.logo.';
const MAX_CACHED_LOGOS = 24;
const BATCH_LIMIT = 50;

const SAFE_DATA_URL_RE = /^data:image\/(?:jpeg|png);base64,[A-Za-z0-9+/=]+$/;

// Trailing Norwegian legal forms stripped when deriving a 2-letter monogram so
// «Lindeman Technologies AS» becomes «LT» instead of «LA».
const LEGAL_FORMS = new Set([
  'AS',
  'ASA',
  'ENK',
  'DA',
  'ANS',
  'NUF',
  'SA',
  'STI',
  'BA',
  'KS',
  'KF',
  'IKS',
  'FLI',
  'BBL',
  'BRL',
  'EPF',
  'SE',
]);

export interface CompanyLogoRef {
  id: number;
  has_logo?: boolean;
  logo_version?: string | null;
}

interface CachedLogoEntry {
  v: string;
  d: string;
}

function sessionStore(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function isSafeLogoDataUrl(value: unknown): value is string {
  return typeof value === 'string' && SAFE_DATA_URL_RE.test(value);
}

/**
 * Derive a crisp 1- or 2-character monogram from a company name for fallback
 * badges when a company in a multi-company selector has no uploaded logo yet.
 */
export function companyInitials(name: string): string {
  const tokens = name
    .trim()
    .split(/[\s\-_/.,&+]+/)
    .map((part) => part.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ''))
    .filter((part) => part.length > 0);
  if (tokens.length === 0) return '?';

  const meaningful =
    tokens.length > 1 && LEGAL_FORMS.has(tokens[tokens.length - 1].toUpperCase())
      ? tokens.slice(0, -1)
      : tokens;

  if (meaningful.length >= 2) {
    const first = Array.from(meaningful[0])[0] ?? '';
    const second = Array.from(meaningful[1])[0] ?? '';
    return `${first}${second}`.toLocaleUpperCase('nb-NO');
  }
  const chars = Array.from(meaningful[0]);
  return chars.slice(0, 2).join('').toLocaleUpperCase('nb-NO') || '?';
}

export function readCachedCompanyLogo(
  companyId: number,
  expectedVersion?: string | null,
): string | null {
  const store = sessionStore();
  if (store === null) return null;
  let raw: string | null;
  try {
    raw = store.getItem(`${CACHE_PREFIX}${companyId}`);
  } catch {
    return null;
  }
  if (raw === null) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<CachedLogoEntry>;
    if (typeof parsed.v !== 'string' || parsed.v === '') return null;
    if (!isSafeLogoDataUrl(parsed.d)) return null;
    if (expectedVersion !== undefined && expectedVersion !== null && parsed.v !== expectedVersion) {
      return null;
    }
    return parsed.d;
  } catch {
    return null;
  }
}

export function writeCachedCompanyLogo(companyId: number, version: string, dataUrl: string): void {
  if (!version || !isSafeLogoDataUrl(dataUrl)) return;
  const store = sessionStore();
  if (store === null) return;
  const targetKey = `${CACHE_PREFIX}${companyId}`;
  try {
    const existingKeys: string[] = [];
    for (let i = 0; i < store.length; i += 1) {
      const key = store.key(i);
      if (key !== null && key.startsWith(CACHE_PREFIX)) existingKeys.push(key);
    }
    if (!existingKeys.includes(targetKey) && existingKeys.length >= MAX_CACHED_LOGOS) {
      for (const stale of existingKeys.slice(0, existingKeys.length - MAX_CACHED_LOGOS + 1)) {
        store.removeItem(stale);
      }
    }
    const payload: CachedLogoEntry = { v: version, d: dataUrl };
    store.setItem(targetKey, JSON.stringify(payload));
  } catch {
    // Quota exceeded or locked-down storage is harmless: the UI falls back to network fetch.
  }
}

export function evictCachedCompanyLogo(companyId: number): void {
  const store = sessionStore();
  if (store === null) return;
  try {
    store.removeItem(`${CACHE_PREFIX}${companyId}`);
  } catch {
    // Ignore storage errors.
  }
}

export function clearCompanyLogoCache(): void {
  const store = sessionStore();
  if (store === null) return;
  try {
    const keys: string[] = [];
    for (let i = 0; i < store.length; i += 1) {
      const key = store.key(i);
      if (key !== null && key.startsWith(CACHE_PREFIX)) keys.push(key);
    }
    for (const key of keys) store.removeItem(key);
  } catch {
    // Ignore storage errors.
  }
}

export async function blobToLogoDataUrl(blob: Blob): Promise<string | null> {
  if (typeof FileReader !== 'undefined') {
    const result = await new Promise<string | null>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : null);
      reader.onerror = () => resolve(null);
      reader.readAsDataURL(blob);
    });
    return isSafeLogoDataUrl(result) ? result : null;
  }
  const type = blob.type.toLowerCase();
  if (type !== 'image/jpeg' && type !== 'image/png') return null;
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  const dataUrl = `data:${type};base64,${btoa(binary)}`;
  return isSafeLogoDataUrl(dataUrl) ? dataUrl : null;
}

/**
 * Resolve logo data URLs for `companies`, serving cache hits synchronously and
 * fetching any uncached logos in batched `GET /api/v1/companies/logos` calls.
 */
export async function ensureCompanyLogos(
  companies: readonly CompanyLogoRef[],
): Promise<Map<number, string>> {
  const resolved = new Map<number, string>();
  const missingIds: number[] = [];
  const seenMissing = new Set<number>();

  for (const company of companies) {
    if (!company.has_logo) {
      evictCachedCompanyLogo(company.id);
      continue;
    }
    const version = company.logo_version ?? null;
    if (version !== null) {
      const cached = readCachedCompanyLogo(company.id, version);
      if (cached !== null) {
        resolved.set(company.id, cached);
        continue;
      }
    }
    if (!seenMissing.has(company.id)) {
      seenMissing.add(company.id);
      missingIds.push(company.id);
    }
  }

  for (let offset = 0; offset < missingIds.length; offset += BATCH_LIMIT) {
    const chunk = missingIds.slice(offset, offset + BATCH_LIMIT);
    try {
      const response = await getCompanyLogos(chunk);
      for (const item of response.logos) {
        if (!isSafeLogoDataUrl(item.data_url)) continue;
        writeCachedCompanyLogo(item.company_id, item.logo_version, item.data_url);
        resolved.set(item.company_id, item.data_url);
      }
    } catch (error: unknown) {
      if (!(error instanceof ApiError)) reportUnexpectedError(error);
    }
  }

  return resolved;
}

/**
 * Paint a company logo badge (or initials monogram fallback) into `container`.
 *
 * Uses DOM methods exclusively (never `innerHTML`) and validates every data URL.
 */
export function renderCompanyAvatar(
  container: HTMLElement,
  options: {
    name: string;
    dataUrl: string | null;
    showInitialsFallback: boolean;
  },
): void {
  if (options.dataUrl !== null && isSafeLogoDataUrl(options.dataUrl)) {
    const existing = container.firstElementChild;
    if (existing instanceof HTMLImageElement && existing.getAttribute('src') === options.dataUrl) {
      container.classList.add('has-logo');
      container.classList.remove('is-initials');
      container.hidden = false;
      return;
    }
    const img = document.createElement('img');
    img.src = options.dataUrl;
    img.alt = '';
    img.decoding = 'async';
    container.replaceChildren(img);
    container.classList.add('has-logo');
    container.classList.remove('is-initials');
    container.hidden = false;
    return;
  }

  if (options.showInitialsFallback && options.name.trim() !== '') {
    container.textContent = companyInitials(options.name);
    container.classList.remove('has-logo');
    container.classList.add('is-initials');
    container.hidden = false;
    return;
  }

  container.replaceChildren();
  container.classList.remove('has-logo', 'is-initials');
  container.hidden = true;
}

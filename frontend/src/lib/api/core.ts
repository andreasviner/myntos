/**
 * Typed client for the Myntos API.
 *
 * The site is static and the API lives on its own origin, so every call is a
 * cross-origin fetch with `credentials: 'include'`, because the session cookie is
 * httpOnly and Secure, which means no script here can read it, only send it.
 * That is the whole point: an XSS bug on this page cannot steal a login.
 *
 * The API answers errors as `{detail, code}`. `detail` is Norwegian prose meant
 * for the user; `code` is the stable identifier to branch on. Never branch on
 * `detail`.
 *
 * Every call goes through `request`, which is also where the wall between two
 * companies is enforced on this side: see `assertCompanyScope` below and
 * `lib/tenant.ts` for what it is defending against.
 */

import { reportClientError } from '../clienterrors';
import { applyLanguageHeader, t } from '../i18n';
import { activeCompanyId } from '../tenant';
import {
  clearPendingIdempotencyKeys,
  markIdempotencyFailed,
  markIdempotencySucceeded,
  prepareIdempotency,
} from './idempotency';

export { clearPendingIdempotencyKeys };

export interface RequestOptions extends RequestInit {
  /** Optional stable `Idempotency-Key` supplied by a caller across explicit retries. */
  idempotencyKey?: string;
}

const configured = import.meta.env.PUBLIC_API_BASE_URL;

/** Where the backend lives. Set PUBLIC_API_BASE_URL at build time. */
export const API_BASE_URL = (configured ?? 'http://localhost:8000').replace(/\/+$/, '');

export const TIMELISTER_BASE_URL = (
  import.meta.env.PUBLIC_TIMELISTER_BASE_URL ?? 'https://timelister.myntos.no'
).replace(/\/+$/, '');

export const ANSATT_BASE_URL = (
  import.meta.env.PUBLIC_ANSATT_BASE_URL ?? 'https://ansatt.myntos.no'
).replace(/\/+$/, '');

export class ApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, message: string, code: string | null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }

  /** True when the caller simply is not signed in, not an error worth showing. */
  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  /**
   * True when the request failed before the backend could give a real answer
   * (network outage, timeout, 5xx gateway/restart error, or non-JSON proxy page).
   *
   * Never true for `WrongCompanyError`, which uses status 0 with code
   * `wrong-company` to refuse a client-side tenant mismatch.
   */
  get isTransient(): boolean {
    return (
      (this.status === 0 && this.code === 'network') ||
      this.status >= 500 ||
      this.code === 'invalid_json'
    );
  }
}

interface ValidationIssue {
  loc?: unknown[];
  msg?: string;
}

export function messageFrom(status: number, body: unknown): string {
  if (typeof body === 'object' && body !== null && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string') return detail;
    // FastAPI's own request validation answers with a list of issues.
    if (Array.isArray(detail)) {
      const messages = (detail as ValidationIssue[])
        .map((issue) => issue.msg)
        .filter((msg): msg is string => typeof msg === 'string');
      if (messages.length > 0) return messages.join('. ');
    }
  }
  if (status >= 500) {
    return t(
      'Noe gikk galt hos oss. Prøv igjen om litt.',
      'Something went wrong on our end. Please try again in a moment.',
    );
  }
  return t(`Forespørselen feilet (${status}).`, `The request failed (${status}).`);
}

export function withLanguageInit(init: RequestInit = {}): RequestInit {
  const headers = applyLanguageHeader(init.headers);
  return headers === init.headers ? init : { ...init, headers };
}

/**
 * Refused because the data would have belonged to another company.
 *
 * An `ApiError` so that every page's existing error handling shows the message
 * rather than falling back to "noe gikk galt"; its own class so a caller that
 * genuinely means to reach across companies can tell this apart from a server
 * that said no. `status` is 0 for the same reason a network failure is: no
 * server ever answered this.
 */
export class WrongCompanyError extends ApiError {
  /** The company the page is about, and the one that was asked for or answered. */
  readonly expected: number | null;
  readonly actual: number;

  constructor(message: string, expected: number | null, actual: number) {
    super(0, message, 'wrong-company');
    this.name = 'WrongCompanyError';
    this.expected = expected;
    this.actual = actual;
  }
}

/**
 * `/api/v1/companies/12` and everything under it, which is most of the API.
 * Accepts optional signed `+` prefix and ASCII space padding because FastAPI /
 * Pydantic `int` path parsing accepts `+99` and `" 99 "` as `99`.
 */
const COMPANY_SCOPED = /^\/api\/v1\/companies\/(?:%20|\s)*(\+?\d+)(?:%20|\s)*(?:\/|$)/i;
const PATH_CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;

function isAbortFailure(error: unknown, signal?: AbortSignal | null): boolean {
  if (signal?.aborted) return true;
  if (
    typeof DOMException !== 'undefined' &&
    error instanceof DOMException &&
    error.name === 'AbortError'
  ) {
    return true;
  }
  return error instanceof Error && error.name === 'AbortError';
}

function decodePercentSafe(pathname: string): string {
  try {
    return decodeURIComponent(pathname);
  } catch {
    return pathname.replace(/%([0-9a-fA-F]{2})/g, (_match, hex: string) => {
      const code = Number.parseInt(hex, 16);
      return code >= 0x20 && code <= 0x7e ? String.fromCharCode(code) : `%${hex}`;
    });
  }
}

/**
 * Refuse non-relative or protocol-relative request paths before calling `fetch`.
 * In same-origin deployments where `API_BASE_URL === ""`, passing `//evil.example`
 * or `https://evil.example` would otherwise attach `credentials: 'include'` to
 * an unintended origin.
 */
function assertSafeApiPath(path: string): void {
  if (
    !path.startsWith('/') ||
    path.startsWith('//') ||
    path.includes('\\') ||
    PATH_CONTROL_CHARS_RE.test(path)
  ) {
    throw new ApiError(
      0,
      t('Ugyldig forespørselsadresse.', 'Invalid request path.'),
      'invalid_path',
    );
  }
}

/**
 * The company a path is about, or null for the account-wide endpoints.
 *
 * Read off the canonicalised URL rather than passed in, so it cannot be omitted
 * or bypassed via dot-segments (`/companies/12/../99`), percent-encoding
 * (`/%39%39`, `/%2e%2e`), redundant slashes (`//`), fragments (`#`), or casing:
 * a new endpoint under `/companies/{id}/` is walled the moment it is written,
 * without its author having to know this exists.
 */
export function companyInPath(path: string): number | null {
  if (!path) return null;
  let normalized: string;
  try {
    const sanitized = path.trim().replace(/^\/+/, '/');
    const firstPass = new URL(sanitized, 'https://myntos.invalid').pathname;
    const decoded = decodePercentSafe(firstPass)
      .replace(/\\/g, '/')
      .replace(/\?/g, '%3F')
      .replace(/#/g, '%23')
      .replace(/^\/+/, '/');
    normalized = new URL(decoded, 'https://myntos.invalid').pathname.replace(/\/+/g, '/');
  } catch {
    return null;
  }
  const match = COMPANY_SCOPED.exec(normalized);
  if (match === null) return null;
  const id = Number(match[1]);
  return Number.isSafeInteger(id) ? id : null;
}

/**
 * Refuse to ask for, or to hand back, another company's data.
 *
 * Two checks against the id in the URL. Outward: it must be the company the
 * page is about (`lib/tenant.ts`), so a stale `Company` object held across a
 * switch, or a list built from another account, fails here instead of quietly
 * replacing the figures under a name that did not change. Inward: every
 * company-scoped answer the API sends (including paginated/envelope payloads
 * with nested records) names its own company, so any mismatch is refused rather
 * than rendered.
 *
 * The inward half has never caught anything, and the backend has two test files
 * whose whole job is to keep it that way. The point is that it goes on looking
 * without anybody remembering to.
 */
export function assertCompanyScope(companyId: number, body: unknown): void {
  const seen = new WeakSet<object>();
  const stack: unknown[] = [body];
  while (stack.length > 0) {
    const current = stack.pop();
    if (typeof current !== 'object' || current === null) continue;
    if (seen.has(current)) continue;
    seen.add(current);
    if (Array.isArray(current)) {
      for (let i = current.length - 1; i >= 0; i -= 1) {
        stack.push(current[i]);
      }
      continue;
    }
    const record = current as Record<string, unknown>;
    if (Object.hasOwn(record, 'company_id')) {
      const rawOwner = record.company_id;
      let owner: number | null = null;
      if (typeof rawOwner === 'number' && Number.isFinite(rawOwner)) {
        owner = rawOwner;
      } else if (typeof rawOwner === 'string' && /^\+?\d+$/.test(rawOwner.trim())) {
        const parsed = Number(rawOwner.trim());
        if (Number.isSafeInteger(parsed)) owner = parsed;
      }
      if (owner !== null && owner !== companyId) {
        const err = new WrongCompanyError(
          t(
            'Vi stoppet visningen: svaret fra serveren gjaldt et annet selskap.',
            'Display stopped: the server response belonged to a different company.',
          ),
          companyId,
          owner,
        );
        reportClientError('wrong_company', err);
        throw err;
      }
    }
    for (const value of Object.values(record)) {
      if (typeof value === 'object' && value !== null) {
        stack.push(value);
      }
    }
  }
}

/**
 * Assert that a company-scoped request targets the page's active company,
 * reporting and throwing `WrongCompanyError` before any network call is made.
 */
export function assertActiveCompany(companyId: number): void {
  const active = activeCompanyId();
  if (active !== null && companyId !== active) {
    const err = new WrongCompanyError(
      t(
        'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
        'We stopped a request for a different company than the one you are viewing. Reload the page.',
      ),
      active,
      companyId,
    );
    reportClientError('wrong_company', err);
    throw err;
  }
}

export async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
  // Before the fetch, not after: a request for the wrong company must not be
  // sent, let alone have its answer painted. Silent when no company has been
  // chosen yet: a fresh browser has nothing for the request to contradict, and
  // the first company-scoped call of a session is made on the way to settling
  // the choice.
  const scope = companyInPath(path);
  if (scope !== null) assertActiveCompany(scope);
  assertSafeApiPath(path);

  const { idempotencyKey, ...fetchInit } = init;
  const idemp = prepareIdempotency(path, fetchInit, idempotencyKey);
  const preparedInit: RequestInit =
    idemp.headers === fetchInit.headers ? fetchInit : { ...fetchInit, headers: idemp.headers };

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...withLanguageInit(preparedInit),
    });
  } catch (error) {
    const aborted = isAbortFailure(error, fetchInit.signal);
    markIdempotencyFailed(idemp.cacheKey, {
      transient: true,
      code: aborted ? 'abort' : 'network',
      key: idemp.key,
    });
    if (aborted) throw error;
    // A network failure and a CORS rejection are indistinguishable here, and
    // the second one is by far the likelier during setup.
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }

  if (response.status === 204) {
    markIdempotencySucceeded(idemp.cacheKey, idemp.key, idemp.resourceKey);
    if (scope !== null) assertActiveCompany(scope);
    return undefined as T;
  }

  let text: string;
  try {
    text = await response.text();
  } catch (error) {
    const aborted = isAbortFailure(error, fetchInit.signal);
    markIdempotencyFailed(idemp.cacheKey, {
      transient: true,
      code: aborted ? 'abort' : 'network',
      key: idemp.key,
    });
    if (aborted) throw error;
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  let body: unknown = null;
  let invalidJson = false;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
      invalidJson = true;
    }
  }

  if (!response.ok) {
    const code =
      typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
        ? (body as { code: string }).code
        : null;
    const err = new ApiError(response.status, messageFrom(response.status, body), code);
    markIdempotencyFailed(idemp.cacheKey, { transient: err.isTransient, code, key: idemp.key });
    if (response.status >= 500 && body === null) {
      reportClientError('api_unexpected_5xx', err);
    }
    throw err;
  }
  // Valid JSON `null` (for instance a nullable GET or a 202 Accepted without a
  // payload) parses to `null` without throwing; only genuine parse failures are
  // invalid JSON.
  if (text && invalidJson) {
    const err = new ApiError(
      response.status,
      t('Uventet svar fra serveren. Prøv igjen om litt.', 'Unexpected server response. Please try again.'),
      'invalid_json',
    );
    markIdempotencyFailed(idemp.cacheKey, { transient: true, code: 'invalid_json', key: idemp.key });
    reportClientError('api_invalid_json', err);
    throw err;
  }
  markIdempotencySucceeded(idemp.cacheKey, idemp.key, idemp.resourceKey);
  if (scope !== null) {
    assertActiveCompany(scope);
    assertCompanyScope(scope, body);
  }
  return body as T;
}

export function json<T>(
  path: string,
  method: string,
  payload: unknown,
  options: { idempotencyKey?: string } = {},
): Promise<T> {
  return request<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    ...(options.idempotencyKey !== undefined ? { idempotencyKey: options.idempotencyKey } : {}),
  });
}

/**
 * Non-scriptable binary and export MIME types safe to preserve on a `Blob`
 * returned by `requestBlob()`. Any active/scriptable content type (such as
 * `text/html`, `application/xhtml+xml`, `image/svg+xml`, `text/xml`,
 * `application/xml`, or JavaScript) is coerced to `application/octet-stream`
 * so a same-origin `blob:` URL created from it can never execute scripts as
 * `myntos.no`.
 */
const SAFE_DOWNLOAD_BLOB_TYPES: ReadonlySet<string> = new Set([
  'application/pdf',
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/heic',
  'text/csv',
  'text/plain',
  'application/json',
  'application/zip',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/octet-stream',
]);

/** Fetch a binary file (PDF, XML, CSV, ZIP) through the same company-scope wall. */
export async function requestBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  const scope = companyInPath(path);
  if (scope !== null) assertActiveCompany(scope);
  assertSafeApiPath(path);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...withLanguageInit(init),
    });
  } catch (error) {
    if (isAbortFailure(error, init.signal)) throw error;
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  if (!response.ok) {
    let text = '';
    try {
      text = await response.text();
    } catch (error) {
      if (isAbortFailure(error, init.signal)) throw error;
      throw new ApiError(
        0,
        t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
        'network',
      );
    }
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = null;
    }
    const code =
      typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
        ? (body as { code: string }).code
        : null;
    const err = new ApiError(response.status, messageFrom(response.status, body), code);
    if (response.status >= 500 && body === null) {
      reportClientError('api_unexpected_5xx', err);
    }
    throw err;
  }
  if (scope !== null) assertActiveCompany(scope);
  let bytes: ArrayBuffer;
  try {
    bytes = await response.arrayBuffer();
  } catch (error) {
    if (isAbortFailure(error, init.signal)) throw error;
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  const rawType = (response.headers.get('Content-Type') ?? '')
    .split(';', 1)[0]
    .trim()
    .toLowerCase();
  const safeType = SAFE_DOWNLOAD_BLOB_TYPES.has(rawType) ? rawType : 'application/octet-stream';
  return new Blob([bytes], { type: safeType });
}

export const PDF_FILE_TYPES: ReadonlySet<string> = new Set(['application/pdf']);

export const VIEWABLE_FILE_TYPES = new Set([
  'application/pdf',
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/heic',
]);

export interface FetchCompanyBlobOptions {
  /** Strictly allowed lowercase media types (before any `;` parameter). */
  allowedTypes: ReadonlySet<string>;
  /**
   * Optional opaque download fallback MIME type (e.g. `'application/octet-stream'`)
   * for endpoints that serve arbitrary attachments to download rather than preview.
   * When omitted, responses with a disallowed MIME type return `null`.
   */
  fallbackType?: string;
  /** Optional `RequestInit` overrides (`signal`, `cache`, `method`, `headers`, `body`). */
  init?: RequestInit;
  /** Rethrow `DOMException('AbortError')` instead of returning `null`. */
  rethrowAbort?: boolean;
  /** Return `null` instead of throwing `WrongCompanyError` (still reports `wrong_company`). */
  returnNullOnWrongCompany?: boolean;
  /** Report non-JSON 5xx proxy responses via `reportClientError('api_unexpected_5xx')`. */
  reportUnexpected5xx?: boolean;
}

/**
 * Fetch a company-scoped binary preview or attachment safely as a `Blob` (or `null`).
 *
 * Centralizes all four security and localization invariants:
 * 1. Enforces `activeCompanyId()` before any request leaves the browser and
 *    reports mismatches via `reportClientError('wrong_company')`.
 * 2. Sends `credentials: 'include'` and explicit `Accept-Language: nb|en`.
 * 3. Validates `Content-Type` against an explicit non-scriptable allowlist so an
 *    object URL created on the page's origin can never execute HTML or SVG.
 * 4. Re-wraps the bytes with the validated MIME type.
 */
export async function fetchCompanyBlob(
  companyId: number,
  path: string,
  options: FetchCompanyBlobOptions,
): Promise<Blob | null> {
  const scope = companyInPath(path);
  const targetId = scope ?? companyId;
  try {
    if (scope !== null && scope !== companyId) {
      const err = new WrongCompanyError(
        t(
          'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
          'We stopped a request for a different company than the one you are viewing. Reload the page.',
        ),
        companyId,
        scope,
      );
      reportClientError('wrong_company', err);
      throw err;
    }
    assertActiveCompany(targetId);
    assertSafeApiPath(path);
  } catch (err) {
    if (options.returnNullOnWrongCompany && err instanceof WrongCompanyError) {
      return null;
    }
    throw err;
  }

  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...withLanguageInit(options.init),
    });
    if (!response.ok) {
      if (options.reportUnexpected5xx && response.status >= 500) {
        const ct = response.headers.get('content-type') ?? '';
        if (!ct.toLowerCase().includes('application/json')) {
          reportClientError(
            'api_unexpected_5xx',
            new ApiError(response.status, messageFrom(response.status, null), null),
          );
        }
      }
      return null;
    }
    const contentType = (response.headers.get('Content-Type') ?? '')
      .split(';', 1)[0]
      .trim()
      .toLowerCase();
    const shown = options.allowedTypes.has(contentType)
      ? contentType
      : options.fallbackType ?? null;
    if (shown === null) return null;
    const bytes = await response.arrayBuffer();
    assertActiveCompany(targetId);
    return new Blob([bytes], { type: shown });
  } catch (error) {
    if (error instanceof WrongCompanyError) {
      if (options.returnNullOnWrongCompany) return null;
      throw error;
    }
    if (options.rethrowAbort && isAbortFailure(error, options.init?.signal)) {
      throw error;
    }
    return null;
  }
}

export const queryString = (entries: Record<string, string | boolean | undefined>): string => {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(entries)) {
    if (value === undefined || value === '') continue;
    params.set(key, typeof value === 'boolean' ? String(value) : value);
  }
  const qs = params.toString();
  return qs === '' ? '' : `?${qs}`;
};

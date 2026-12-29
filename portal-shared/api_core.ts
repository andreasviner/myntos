/**
 * Shared HTTP core and tenant-isolation wall for Myntos standalone portals
 * (`ansatt.myntos.no` and `timelister.myntos.no`).
 */

import type { ClientErrorKind, ClientErrorReportOpts } from './clienterrors';
import type { IdempotencyStore } from './idempotency';

export type PortalTranslate = (nb: string, en: string) => string;

export type FeedbackKind = 'bug' | 'improvement' | 'request';

export interface FeedbackPayload {
  kind: FeedbackKind;
  text: string;
  page: string | null;
  contact_email?: string | null;
}

export interface FeedbackReceipt {
  reference: string;
  number: number;
  status: string;
  created_at: string;
  url: string;
}

export interface RequestOptions extends RequestInit {
  /** Optional stable `Idempotency-Key` supplied by a caller across explicit retries. */
  idempotencyKey?: string;
}

export interface BlobRequestOptions extends RequestInit {
  /** Expected MIME type (e.g. `application/pdf`, `text/csv`); rejects mismatched 200 responses. */
  expectedContentType?: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, message: string, code: string | null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }

  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  /** True for network failures, 5xx errors, or proxy HTML pages (not 401). */
  get isTransient(): boolean {
    return (
      (this.status === 0 && this.code === 'network') ||
      this.status >= 500 ||
      this.code === 'invalid_json'
    );
  }
}

export class WrongCompanyError extends ApiError {
  readonly expected: number | null;
  readonly actual: number;

  constructor(message: string, expected: number | null, actual: number) {
    super(0, message, 'wrong-company');
    this.name = 'WrongCompanyError';
    this.expected = expected;
    this.actual = actual;
  }
}

interface ValidationIssue {
  msg?: string;
}

const COMPANY_SCOPED = /^\/api\/v1\/companies\/(\+?\d+)(?:\/|$)/i;
const PATH_CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;

function safeDecodePercent(value: string): string {
  return value.replace(/%([0-9a-fA-F]{2})/g, (full, hex: string) => {
    const code = Number.parseInt(hex, 16);
    return Number.isFinite(code) ? String.fromCharCode(code) : full;
  });
}

function normalizeApiPathname(path: string): string {
  const trimmed = path.trim();
  const base = 'https://myntos.invalid';
  let pathname = trimmed;
  try {
    pathname = new URL(trimmed.startsWith('/') ? `${base}${trimmed}` : trimmed, base).pathname;
  } catch {
    pathname = (trimmed.split('#', 1)[0] ?? '').split('?', 1)[0] ?? '';
  }
  const decoded = safeDecodePercent(pathname)
    .replace(/\\/g, '/')
    .replace(/\?/g, '%3F')
    .replace(/#/g, '%23');
  try {
    pathname = new URL(`${base}${decoded.startsWith('/') ? decoded : `/${decoded}`}`).pathname;
  } catch {
    pathname = decoded;
  }
  return pathname.replace(/\/+/g, '/');
}

function companyInPath(path: string): number | null {
  const match = COMPANY_SCOPED.exec(normalizeApiPathname(path));
  if (match === null) return null;
  const id = Number(match[1]);
  return Number.isSafeInteger(id) ? id : null;
}

function isAbortFailure(error: unknown, signal?: AbortSignal | null): boolean {
  if (signal?.aborted) return true;
  if (typeof DOMException !== 'undefined' && error instanceof DOMException && error.name === 'AbortError') {
    return true;
  }
  return error instanceof Error && error.name === 'AbortError';
}

/**
 * Non-scriptable binary and export MIME types safe to preserve on a `Blob`
 * returned by `requestBlob()`. Active/scriptable content types (such as
 * `text/html`, `image/svg+xml`, `text/xml`, or JavaScript) are coerced to
 * `application/octet-stream` so a same-origin `blob:` URL can never execute
 * scripts on this portal origin.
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

export interface PortalApiCoreDeps {
  apiBaseUrl: string;
  activeCompanyId: () => number | null;
  applyLanguageHeader: (headers?: HeadersInit) => HeadersInit | undefined;
  t: PortalTranslate;
  idempotency: IdempotencyStore;
  reportClientError: (kind: ClientErrorKind, error?: unknown, opts?: ClientErrorReportOpts) => void;
}

export interface PortalApiCore {
  messageFrom: (status: number, body: unknown) => string;
  assertCompanyScope: (companyId: number, body: unknown) => void;
  request: <T>(path: string, init?: RequestOptions) => Promise<T>;
  json: <T>(
    path: string,
    method: string,
    payload: unknown,
    options?: { idempotencyKey?: string },
  ) => Promise<T>;
  requestBlob: (path: string, init?: BlobRequestOptions) => Promise<Blob>;
  clearPendingIdempotencyKeys: () => void;
}

export function createPortalApiCore(deps: PortalApiCoreDeps): PortalApiCore {
  const { apiBaseUrl, activeCompanyId, applyLanguageHeader, t, idempotency, reportClientError } =
    deps;

  function messageFrom(status: number, body: unknown): string {
    if (typeof body === 'object' && body !== null && 'detail' in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === 'string') return detail;
      if (Array.isArray(detail)) {
        const msgs = (detail as ValidationIssue[])
          .map((item) => item.msg)
          .filter((msg): msg is string => typeof msg === 'string');
        if (msgs.length > 0) return msgs.join('. ');
      }
    }
    if (status >= 500) {
      return t(
        'Noe gikk galt hos oss. Prøv igjen om litt.',
        'Something went wrong on our end. Please try again in a moment.',
      );
    }
    return t(`Forespørselen feilet (${status}).`, `Request failed (${status}).`);
  }

  function assertCompanyScope(companyId: number, body: unknown): void {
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
        } else if (typeof rawOwner === 'string' && /^\d+$/.test(rawOwner)) {
          owner = Number(rawOwner);
        }
        if (owner !== null && owner !== companyId) {
          const err = new WrongCompanyError(
            t(
              'Vi stoppet visningen: svaret fra serveren gjaldt et annet selskap.',
              'We stopped displaying this data: the server response belonged to a different company.',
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

  function assertActiveMatchesScope(scope: number | null): void {
    const active = activeCompanyId();
    if (scope !== null && active !== null && scope !== active) {
      const err = new WrongCompanyError(
        t(
          'Vi stoppet en forespørsel som gjaldt et annet selskap enn det du ser på. Last siden på nytt.',
          'We blocked a request for a different company than the one you are viewing. Please reload the page.',
        ),
        active,
        scope,
      );
      reportClientError('wrong_company', err);
      throw err;
    }
  }

  function resolveApiUrl(path: string): string {
    if (
      !path.startsWith('/') ||
      path.startsWith('//') ||
      path.includes('\\') ||
      PATH_CONTROL_CHARS_RE.test(path)
    ) {
      throw new ApiError(0, t('Ugyldig API-sti.', 'Invalid API path.'), 'invalid_path');
    }
    return `${apiBaseUrl}${path}`;
  }

  async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
    const scope = companyInPath(path);
    assertActiveMatchesScope(scope);
    const url = resolveApiUrl(path);
    const { idempotencyKey, ...fetchInit } = init;
    const idemp = idempotency.prepareIdempotency(path, fetchInit, idempotencyKey);
    const headers = applyLanguageHeader(idemp.headers);
    let response: Response;
    try {
      response = await fetch(url, {
        credentials: 'include',
        ...fetchInit,
        ...(headers !== undefined ? { headers } : {}),
      });
    } catch (error) {
      idempotency.markIdempotencyFailed(idemp.cacheKey, {
        transient: true,
        code: isAbortFailure(error, fetchInit.signal) ? 'abort' : 'network',
        key: idemp.key,
      });
      if (isAbortFailure(error, fetchInit.signal)) throw error;
      throw new ApiError(
        0,
        t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
        'network',
      );
    }
    if (response.status === 204) {
      idempotency.markIdempotencySucceeded(idemp.cacheKey, idemp.key, idemp.resourceKey);
      assertActiveMatchesScope(scope);
      return undefined as T;
    }
    let text: string;
    try {
      text = await response.text();
    } catch (error) {
      idempotency.markIdempotencyFailed(idemp.cacheKey, {
        transient: true,
        code: isAbortFailure(error, fetchInit.signal) ? 'abort' : 'network',
        key: idemp.key,
      });
      if (isAbortFailure(error, fetchInit.signal)) throw error;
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
      idempotency.markIdempotencyFailed(idemp.cacheKey, {
        transient: err.isTransient,
        code,
        key: idemp.key,
      });
      if (response.status >= 500 && body === null) {
        reportClientError('api_unexpected_5xx', err);
      }
      throw err;
    }
    if (text && invalidJson) {
      const err = new ApiError(
        response.status,
        t(
          'Uventet svar fra serveren. Prøv igjen om litt.',
          'Unexpected server response. Please try again.',
        ),
        'invalid_json',
      );
      idempotency.markIdempotencyFailed(idemp.cacheKey, {
        transient: true,
        code: 'invalid_json',
        key: idemp.key,
      });
      reportClientError('api_invalid_json', err);
      throw err;
    }
    idempotency.markIdempotencySucceeded(idemp.cacheKey, idemp.key, idemp.resourceKey);
    if (scope !== null) {
      assertActiveMatchesScope(scope);
      assertCompanyScope(scope, body);
    }
    return body as T;
  }

  function json<T>(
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

  async function requestBlob(path: string, init: BlobRequestOptions = {}): Promise<Blob> {
    const scope = companyInPath(path);
    assertActiveMatchesScope(scope);
    const url = resolveApiUrl(path);
    const { expectedContentType, ...fetchInit } = init;
    const headers = applyLanguageHeader(fetchInit.headers);
    let response: Response;
    try {
      response = await fetch(url, {
        credentials: 'include',
        ...fetchInit,
        ...(headers !== undefined ? { headers } : {}),
      });
    } catch (error) {
      if (isAbortFailure(error, fetchInit.signal)) throw error;
      throw new ApiError(
        0,
        t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
        'network',
      );
    }
    if (!response.ok) {
      let body: unknown = null;
      try {
        body = await response.json();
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
    assertActiveMatchesScope(scope);
    const actualType = (response.headers.get('content-type') ?? '')
      .toLowerCase()
      .split(';', 1)[0]
      .trim();
    if (expectedContentType !== undefined && actualType !== expectedContentType.toLowerCase()) {
      void response.body?.cancel();
      throw new ApiError(
        response.status,
        t('Uventet filtype fra serveren.', 'Unexpected file type from server.'),
        'invalid_content_type',
      );
    }
    const safeType = SAFE_DOWNLOAD_BLOB_TYPES.has(actualType)
      ? actualType
      : 'application/octet-stream';
    let bytes: ArrayBuffer;
    try {
      bytes = await response.arrayBuffer();
    } catch (error) {
      if (isAbortFailure(error, fetchInit.signal)) throw error;
      throw new ApiError(
        0,
        t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
        'network',
      );
    }
    return new Blob([bytes], { type: safeType });
  }

  return {
    messageFrom,
    assertCompanyScope,
    request,
    json,
    requestBlob,
    clearPendingIdempotencyKeys: idempotency.clearPendingIdempotencyKeys,
  };
}

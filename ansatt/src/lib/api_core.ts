/**
 * Shared HTTP core and tenant-isolation wall for ansatt.myntos.no.
 */

import { reportClientError } from './clienterrors';
import { applyLanguageHeader, t } from './i18n';
import {
  clearPendingIdempotencyKeys,
  markIdempotencyFailed,
  markIdempotencySucceeded,
  prepareIdempotency,
} from './idempotency';
import { activeCompanyId } from './tenant';

export { clearPendingIdempotencyKeys };

export interface RequestOptions extends RequestInit {
  /** Optional stable `Idempotency-Key` supplied by a caller across explicit retries. */
  idempotencyKey?: string;
}

export interface BlobRequestOptions extends RequestInit {
  /** Expected MIME type (e.g. `application/pdf`); rejects mismatched 200 responses. */
  expectedContentType?: string;
}

export const API_BASE_URL = (
  import.meta.env.PUBLIC_API_BASE_URL ?? 'http://localhost:8000'
).replace(/\/+$/, '');

export const TIMELISTER_BASE_URL = (
  import.meta.env.PUBLIC_TIMELISTER_BASE_URL ?? 'https://timelister.myntos.no'
).replace(/\/+$/, '');

export const MYNTOS_BASE_URL = (
  import.meta.env.PUBLIC_MYNTOS_BASE_URL ?? 'https://myntos.no'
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

export function messageFrom(status: number, body: unknown): string {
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
      'Something went wrong on our end. Please try again shortly.',
    );
  }
  return t(`Forespørselen feilet (${status}).`, `Request failed (${status}).`);
}

const COMPANY_SCOPED = /^\/api\/v1\/companies\/(\d+)(?:[/?]|$)/;

function companyInPath(path: string): number | null {
  const match = COMPANY_SCOPED.exec(path);
  return match === null ? null : Number(match[1]);
}

export function assertCompanyScope(companyId: number, body: unknown): void {
  const rows = Array.isArray(body) ? body : [body];
  for (const row of rows) {
    if (typeof row !== 'object' || row === null) continue;
    const owner = (row as { company_id?: unknown }).company_id;
    if (typeof owner !== 'number' || owner === companyId) continue;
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

export async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
  const scope = companyInPath(path);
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
  const { idempotencyKey, ...fetchInit } = init;
  const idemp = prepareIdempotency(path, fetchInit, idempotencyKey);
  const headers = applyLanguageHeader(idemp.headers);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...fetchInit,
      ...(headers !== undefined ? { headers } : {}),
    });
  } catch {
    markIdempotencyFailed(idemp.cacheKey, { transient: true, code: 'network', key: idemp.key });
    throw new ApiError(
      0,
      t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
      'network',
    );
  }
  if (response.status === 204) {
    markIdempotencySucceeded(idemp.cacheKey, idemp.key, idemp.resourceKey);
    return undefined as T;
  }
  const text = await response.text();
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
  if (scope !== null) assertCompanyScope(scope, body);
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

export async function requestBlob(path: string, init: BlobRequestOptions = {}): Promise<Blob> {
  const scope = companyInPath(path);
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
  const { expectedContentType, ...fetchInit } = init;
  const headers = applyLanguageHeader(fetchInit.headers);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      credentials: 'include',
      ...fetchInit,
      ...(headers !== undefined ? { headers } : {}),
    });
  } catch {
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
  return new Blob([await response.arrayBuffer()], { type: safeType });
}

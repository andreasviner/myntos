/**
 * Automatic `Idempotency-Key` management for authenticated write requests.
 *
 * Mirrors `backend/src/myntos/auth/idempotency.py`:
 * - Only attaches to `POST`, `PUT`, and `PATCH` requests.
 * - Skips multipart/FormData uploads, unauthenticated (`credentials: 'omit'`)
 *   calls, and secret-minting / auth endpoints where the backend explicitly
 *   refuses `Idempotency-Key` (422 `idempotency_not_supported`).
 * - Caches a per-(method, path, body-fingerprint) UUID while a request is in
 *   flight or after a transient network / 5xx / `idempotency_in_progress`
 *   failure so clicking Save again after a lost connection sends the exact same
 *   `Idempotency-Key` and replays instead of double-posting.
 * - Clears the cached key on 2xx success (and non-transient 4xx errors) so an
 *   intentional new submission later gets a fresh UUID.
 */

export const IDEMPOTENCY_HEADER = 'Idempotency-Key';

const WRITE_METHODS = new Set(['POST', 'PUT', 'PATCH']);
const RETRY_WINDOW_MS = 5 * 60 * 1000;
const MAX_PENDING_KEYS = 64;

const FORBIDDEN_PREFIXES = [
  '/api/v1/auth/',
  '/api/v1/oauth/',
  '/api/v1/mcp',
  '/api/v1/idporten/',
  '/api/v1/skatt/idporten/',
  '/api/v1/agent/token',
  '/api/v1/agent/revoke',
  '/api/v1/account/totp',
  '/api/v1/account/devices',
  '/api/v1/account/notifications',
  '/api/v1/account/passkeys',
  '/api/v1/account/email-change',
  '/api/v1/account/erasure',
  '/api/v1/account/switch-to-email',
  '/api/v1/account/password',
  '/api/v1/klienter/api-nokler/',
  '/api/v1/drift/',
  '/api/v1/klientfeil',
  '/api/v1/webhooks/',
] as const;

const FORBIDDEN_SUFFIXES = [
  '/agent-keys',
  '/integrasjonsnokler',
  '/webhooks',
  '/roter',
  '/roter-webhook',
  '/koblinger',
  '/kalender',
  '/delingslenker',
  '/utsendelse/epost/send',
  '/invitations',
  '/send-again',
  '/ki/backend',
  '/sletting',
  '/bankkobling/onboarding',
  '/bankkobling/samtykke',
  '/bankkobling/betalinger/godkjenn',
] as const;

const FORBIDDEN_SEGMENTS = [
  '/koblinger/oauth/',
  '/bankkobling/onboarding/',
  '/godkjenninger/',
] as const;

// Mirrors `_FORBIDDEN_PATTERNS` in `backend/src/myntos/auth/idempotency.py`:
// routes returning live BankID SCA challenge URLs/tokens must never be cached.
const FORBIDDEN_PATTERNS = [
  /\/bankkobling\/betalinger\/[^/]+\/avbryt$/,
  /\/bankkobling\/samtykke\/[^/]+\/oppdater$/,
] as const;

interface PendingEntry {
  key: string;
  createdAt: number;
  resourceKey: string;
}

const pendingKeys = new Map<string, PendingEntry>();

const ACTION_SUFFIXES = new Set([
  'enable',
  'disable',
  'aktiver',
  'deaktiver',
  'pause',
  'resume',
  'gjenoppta',
  'toggle',
  'avslutt',
  'reopen',
  'aapne',
  'apne',
  'start',
  'stop',
  'stopp',
]);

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
 * Canonicalize an API path for forbidden-route, action-route, and resource-key
 * matching: strips query/fragment, decodes percent-encoded segments safely
 * (preserving encoded `?`/`#` so re-parsing cannot truncate), normalizes
 * backslashes, resolves dot-segments (`/.`, `/..`), and collapses slashes.
 */
function normalizeIdempotencyPath(path: string): string {
  const withoutHash = path.split('#', 1)[0] ?? '';
  const raw = withoutHash.split('?', 1)[0] ?? '';
  const base = 'https://myntos.invalid';
  let pathname = raw;
  try {
    pathname = new URL(raw.replace(/^\/+/, '/'), base).pathname;
  } catch {
    pathname = raw;
  }
  const decoded = decodePercentSafe(pathname)
    .replace(/\\/g, '/')
    .replace(/\?/g, '%3F')
    .replace(/#/g, '%23')
    .replace(/^\/+/, '/');
  try {
    pathname = new URL(decoded, base).pathname;
  } catch {
    pathname = decoded;
  }
  return pathname.replace(/\/+/g, '/').replace(/\/+$/, '');
}

/** True when a path targets an on/off or state-transition action endpoint. */
export function isActionPath(path: string): boolean {
  const pathname = normalizeIdempotencyPath(path);
  const parts = pathname.split('/');
  const last = parts[parts.length - 1]?.toLowerCase() ?? '';
  return parts.length > 2 && ACTION_SUFFIXES.has(last);
}

/**
 * Only state-replacement writes (PATCH, PUT, DELETE) and on/off action POSTs
 * supersede earlier pending retry keys on the same resource. Collection POSTs
 * (e.g. creating invoice A, then creating invoice B, then retrying A) must keep
 * A's retry key intact so retrying A replays instead of double-posting.
 */
function shouldInvalidateResource(method: string, path: string): boolean {
  return method === 'DELETE' || method === 'PATCH' || method === 'PUT' || isActionPath(path);
}

/**
 * Normalize a request path to the resource it mutates so opposite-state writes
 * (e.g. PATCH /settings ON -> OFF -> ON, or /enable -> /disable -> /enable)
 * invalidate any stale pending retry key on the same resource.
 */
export function resourceKeyForPath(path: string): string {
  const pathname = normalizeIdempotencyPath(path);
  const parts = pathname.split('/');
  const last = parts[parts.length - 1]?.toLowerCase() ?? '';
  if (parts.length > 2 && ACTION_SUFFIXES.has(last)) {
    return parts.slice(0, -1).join('/');
  }
  return pathname;
}

/** Clear all pending retry keys targeting the same resource (optionally keeping one fingerprint). */
export function invalidateIdempotencyForResource(path: string, keepFingerprint?: string): void {
  const target = resourceKeyForPath(path);
  for (const [fp, entry] of pendingKeys) {
    if (fp !== keepFingerprint && entry.resourceKey === target) {
      pendingKeys.delete(fp);
    }
  }
}

/** True when the backend refuses `Idempotency-Key` for this endpoint path. */
export function isIdempotencyForbiddenPath(path: string): boolean {
  const pathname = normalizeIdempotencyPath(path).toLowerCase();
  return (
    FORBIDDEN_PREFIXES.some((prefix) => pathname.startsWith(prefix)) ||
    FORBIDDEN_SUFFIXES.some((suffix) => pathname.endsWith(suffix)) ||
    FORBIDDEN_SEGMENTS.some((segment) => pathname.includes(segment)) ||
    FORBIDDEN_PATTERNS.some((pattern) => pattern.test(pathname))
  );
}

function generateIdempotencyKey(): string {
  if (typeof crypto !== 'undefined') {
    if (typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
    if (typeof crypto.getRandomValues === 'function') {
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    }
  }
  return `m-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

/** Fast non-cryptographic 64-bit fingerprint so raw request bodies are never stored in memory. */
function fingerprintRequest(method: string, path: string, body: BodyInit | null | undefined): string {
  const bodyStr =
    typeof body === 'string'
      ? body
      : typeof URLSearchParams !== 'undefined' && body instanceof URLSearchParams
        ? body.toString()
        : '';
  const input = `${method}\n${path}\n${bodyStr}`;
  let h1 = 0x811c9dc5;
  let h2 = 0x84222325;
  for (let i = 0; i < input.length; i += 1) {
    const code = input.charCodeAt(i);
    h1 ^= code;
    h1 = Math.imul(h1, 0x01000193);
    h2 ^= code + (i & 0xff);
    h2 = Math.imul(h2, 0x01000193);
  }
  return `${(h1 >>> 0).toString(16)}:${(h2 >>> 0).toString(16)}:${input.length}`;
}

function pruneExpiredKeys(now: number): void {
  for (const [fp, entry] of pendingKeys) {
    if (now - entry.createdAt >= RETRY_WINDOW_MS) {
      pendingKeys.delete(fp);
    }
  }
  while (pendingKeys.size > MAX_PENDING_KEYS) {
    const oldest = pendingKeys.keys().next().value;
    if (oldest === undefined) break;
    pendingKeys.delete(oldest);
  }
}

function readHeaderValue(headers: HeadersInit | undefined, name: string): string | null {
  if (headers === undefined) return null;
  const target = name.toLowerCase();
  if (headers instanceof Headers) {
    return headers.get(name);
  }
  if (Array.isArray(headers)) {
    for (const [k, v] of headers) {
      if (k.toLowerCase() === target) return v;
    }
    return null;
  }
  for (const [k, v] of Object.entries(headers)) {
    if (k.toLowerCase() === target) return v;
  }
  return null;
}

function withHeader(headers: HeadersInit | undefined, name: string, value: string): HeadersInit {
  if (headers instanceof Headers) {
    const next = new Headers(headers);
    next.set(name, value);
    return next;
  }
  if (Array.isArray(headers)) {
    return [...headers, [name, value]];
  }
  return { ...(headers ?? {}), [name]: value };
}

function isMultipartRequest(init: RequestInit): boolean {
  if (typeof FormData !== 'undefined' && init.body instanceof FormData) return true;
  if (typeof Blob !== 'undefined' && init.body instanceof Blob) return true;
  if (typeof ReadableStream !== 'undefined' && init.body instanceof ReadableStream) return true;
  if (init.body instanceof ArrayBuffer || ArrayBuffer.isView(init.body)) return true;
  const contentType = readHeaderValue(init.headers, 'Content-Type');
  return contentType !== null && contentType.toLowerCase().startsWith('multipart/');
}

export interface IdempotencyResolution {
  headers: HeadersInit | undefined;
  /** Non-null when an auto-managed retry key is active for this request. */
  cacheKey: string | null;
  /** Exact key attached for this attempt so stale in-flight calls cannot touch a newer key. */
  key: string | null;
  /** Normalized resource key so success clears stale opposite-state keys on the same resource. */
  resourceKey: string | null;
}

/**
 * Attach an `Idempotency-Key` header to an eligible authenticated write request.
 * Honors explicit `explicitKey` or caller-supplied `Idempotency-Key` headers verbatim.
 */
export function prepareIdempotency(
  path: string,
  init: RequestInit,
  explicitKey?: string,
): IdempotencyResolution {
  const method = (init.method ?? 'GET').toUpperCase();
  if (method === 'DELETE') {
    invalidateIdempotencyForResource(path);
    return { headers: init.headers, cacheKey: null, key: null, resourceKey: null };
  }
  if (!WRITE_METHODS.has(method)) {
    return { headers: init.headers, cacheKey: null, key: null, resourceKey: null };
  }
  if (init.credentials === 'omit' || isMultipartRequest(init) || isIdempotencyForbiddenPath(path)) {
    return { headers: init.headers, cacheKey: null, key: null, resourceKey: null };
  }
  const invalidatesResource = shouldInvalidateResource(method, path);
  if (readHeaderValue(init.headers, IDEMPOTENCY_HEADER) !== null) {
    if (invalidatesResource) invalidateIdempotencyForResource(path);
    return { headers: init.headers, cacheKey: null, key: null, resourceKey: null };
  }
  if (explicitKey !== undefined && explicitKey.trim() !== '') {
    if (invalidatesResource) invalidateIdempotencyForResource(path);
    return {
      headers: withHeader(init.headers, IDEMPOTENCY_HEADER, explicitKey.trim()),
      cacheKey: null,
      key: null,
      resourceKey: null,
    };
  }

  const now = Date.now();
  pruneExpiredKeys(now);
  const resKey = resourceKeyForPath(path);
  const fp = fingerprintRequest(method, path, init.body);
  // Only PATCH/PUT/action writes supersede earlier retry keys on the same
  // resource (e.g. switch ON -> OFF -> ON). Collection POSTs keep distinct
  // payloads' pending retry keys intact so saving B never weakens A's retry.
  if (invalidatesResource) {
    invalidateIdempotencyForResource(path, fp);
  }

  const existing = pendingKeys.get(fp);
  let key: string;
  if (existing !== undefined && now - existing.createdAt < RETRY_WINDOW_MS) {
    key = existing.key;
  } else {
    key = generateIdempotencyKey();
    pendingKeys.set(fp, { key, createdAt: now, resourceKey: resKey });
  }
  return {
    headers: withHeader(init.headers, IDEMPOTENCY_HEADER, key),
    cacheKey: fp,
    key,
    resourceKey: invalidatesResource ? resKey : null,
  };
}

/** Clear a cached key after 2xx success so the next intentional write gets a new UUID. */
export function markIdempotencySucceeded(
  cacheKey: string | null,
  key?: string | null,
  resourceKey?: string | null,
): void {
  if (cacheKey !== null) {
    const current = pendingKeys.get(cacheKey);
    if (current !== undefined && (key == null || current.key === key)) {
      pendingKeys.delete(cacheKey);
    }
  }
  if (resourceKey) {
    for (const [fp, entry] of pendingKeys) {
      if (entry.resourceKey === resourceKey && (key == null || entry.key === key)) {
        pendingKeys.delete(fp);
      }
    }
  }
}

/**
 * Keep the cached key when a failure might have been committed server-side
 * (network drop, 5xx, invalid proxy HTML, or 409 `idempotency_in_progress`),
 * and clear it on definitive 4xx rejections.
 */
export function markIdempotencyFailed(
  cacheKey: string | null,
  options: { transient: boolean; code: string | null; key?: string | null },
): void {
  if (cacheKey === null) return;
  if (options.transient || options.code === 'idempotency_in_progress') return;
  const current = pendingKeys.get(cacheKey);
  if (current !== undefined && (options.key == null || current.key === options.key)) {
    pendingKeys.delete(cacheKey);
  }
}

/** Reset all cached retry keys (used in tests and on session reset). */
export function clearPendingIdempotencyKeys(): void {
  pendingKeys.clear();
}

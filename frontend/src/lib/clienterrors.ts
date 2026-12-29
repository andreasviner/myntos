/**
 * Anonymous, zero-PII browser error reporting to `POST /api/v1/klientfeil`.
 *
 * Captures unhandled errors, unhandled promise rejections, corrupt SSE frames,
 * non-JSON 5xx proxy failures, cross-company response mismatches, and
 * unexpected JS runtime exceptions in `catch` blocks so frontend defects reach
 * `/drift/` alongside backend errors (docs/operator.md).
 *
 * Privacy invariants (enforced here AND re-verified on the server):
 * - Never sends `error.message`, query strings, URL hashes, cookies, user or
 *   company IDs, emails, orgnrs, or third-party/extension stack frames.
 * - Uses `credentials: 'omit'` so session cookies are never even attached.
 * - Caps reports to 5 per page load, deduplicated by failure signature.
 */

export type ClientApp = 'web' | 'timelister' | 'ansatt';

export type ClientErrorKind =
  | 'unhandled_error'
  | 'unhandled_rejection'
  | 'api_invalid_json'
  | 'api_unexpected_5xx'
  | 'sse_corrupt_frame'
  | 'wrong_company'
  | 'caught_error'
  | 'untranslated_en_ui';

export interface ClientErrorFrame {
  file: string;
  line: number;
  function: string;
}

export interface ClientErrorPayload {
  app: ClientApp;
  kind: ClientErrorKind;
  exception: string;
  page: string;
  frames: ClientErrorFrame[];
}

export interface EarlyErrorEntry {
  kind: 'unhandled_error' | 'unhandled_rejection';
  error?: unknown;
  filename?: string;
  lineno?: number;
  message?: string;
}

declare global {
  interface Window {
    __myntosEarlyErrors?: EarlyErrorEntry[];
    __myntosEarlyCleanup?: () => void;
  }
}

const APP: ClientApp = 'web';
const MAX_REPORTS_PER_LOAD = 5;
const MAX_PENDING_BEFORE_CONSENT = 10;
const MAX_FRAMES = 25;

interface PendingReport {
  kind: ClientErrorKind;
  error?: unknown;
  opts?: { filename?: string; lineno?: number; page?: string; frames?: ClientErrorFrame[] };
}

const EXCEPTION_RE = /^[A-Za-z_][A-Za-z0-9_$.]{0,119}$/;
const FUNC_RE = /^[A-Za-z0-9_$.<>/-]{1,120}$/;
const UUID_SEGMENT_RE =
  /\/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=\/|$)/g;
const NUMERIC_SEGMENT_RE = /\/\d+(?=\/|$)/g;
const LONG_TOKEN_SEGMENT_RE = /\/[A-Za-z0-9_-]{20,}(?=\/|$)/g;
const IGNORED_URL_SCHEMES = [
  'chrome-extension:',
  'moz-extension:',
  'safari-extension:',
  'safari-web-extension:',
  'webkit-masked-url:',
  'user-script:',
  'webkit-script:',
  'capacitor:',
  'ionic:',
  'resource:',
  'jar:',
  'webpack:',
  'webpack-internal:',
  'about:',
  'blob:',
  'data:',
  'eval',
];

const SYNTHETIC_SCRIPT_URL_RE = /^(?:<anonymous>|vm\d+|eval(?:\s+code)?)$/i;
const SYNTHETIC_STACK_LINE_RE =
  /(?:^|\s|\(|@)(?:user-script:|webkit-script:|<anonymous>:\d|vm\d+:\d|eval code\b)/i;

// Known host/WebView/extension injected globals and benign browser layout warnings.
const IGNORED_MESSAGE_SUBSTRINGS = [
  'resizeobserver loop',
  '__gcrweb',
  '__firefox__',
  '_firefox_',
  'instantsearchsdkjsbridge',
  'zalojsv2',
  'alipayjsbridge',
  'weixinjsbridge',
  '_autofillcallbackhandler',
  'ucbrowser',
];

// Browser-native transient network or dynamic-import TypeErrors (offline, navigation
// abort, adblocker, or stale cached HTML chunk hash after a deploy).
const TRANSIENT_TYPEERROR_SUBSTRINGS = [
  'failed to fetch',
  'networkerror when attempting to fetch resource',
  'the internet connection appears to be offline',
  'failed to fetch dynamically imported module',
  'importing a module script failed',
  'error loading dynamically imported module',
];

const DEFAULT_API_BASE_URL = (
  import.meta.env.PUBLIC_API_BASE_URL ?? 'http://localhost:8000'
).replace(/\/+$/, '');

let installed = false;
let configuredApiBase = DEFAULT_API_BASE_URL;
let sentCount = 0;
let sending = false;
let reportingEnabled: boolean | null = null;
const sentKeys = new Set<string>();
const pendingQueue: PendingReport[] = [];

/**
 * Enable or disable browser telemetry in line with the active company's
 * `/datadeling/` preference (`data_sharing !== 'none'`, SEC-31).
 */
export function setClientErrorReportingEnabled(enabled: boolean): void {
  reportingEnabled = enabled;
  if (!enabled) {
    pendingQueue.length = 0;
    return;
  }
  if (pendingQueue.length > 0) {
    const queued = pendingQueue.splice(0, pendingQueue.length);
    for (const item of queued) {
      reportClientError(item.kind, item.error, item.opts);
    }
  }
}

function isAwaitingCompanyPreference(): boolean {
  return (
    reportingEnabled === null &&
    typeof document !== 'undefined' &&
    document.documentElement?.dataset?.auth === 'inn'
  );
}

function isReportingAllowed(): boolean {
  if (reportingEnabled === false) return false;
  if (isAwaitingCompanyPreference()) {
    // Signed-in default fails closed until the active company explicitly opts in
    // above 'none' ("Ingenting"), honoring the promise on /datadeling/.
    return false;
  }
  return true;
}

/** Normalize a browser pathname so IDs, UUIDs, tokens, queries, and hashes never leave. */
export function sanitizePagePath(raw: string | undefined): string {
  if (!raw) return '/';
  let cleaned = raw.trim();
  const qIdx = cleaned.indexOf('?');
  if (qIdx !== -1) cleaned = cleaned.slice(0, qIdx);
  const hIdx = cleaned.indexOf('#');
  if (hIdx !== -1) cleaned = cleaned.slice(0, hIdx);
  if (!cleaned.startsWith('/')) {
    try {
      cleaned = new URL(cleaned).pathname;
    } catch {
      return '/';
    }
  }
  cleaned = cleaned
    .replace(UUID_SEGMENT_RE, '/{id}')
    .replace(NUMERIC_SEGMENT_RE, '/{id}')
    .replace(LONG_TOKEN_SEGMENT_RE, '/{id}');
  if (
    !cleaned ||
    cleaned.includes('..') ||
    /%2e%2e/i.test(cleaned) ||
    cleaned.includes('\\') ||
    /[\u0000-\u001f\u007f]/.test(cleaned) ||
    cleaned.includes('@') ||
    /%40/i.test(cleaned)
  ) {
    return '/';
  }
  return cleaned.slice(0, 200);
}

/** Extract only the exception class name (never its message). */
export function extractExceptionName(value: unknown): string {
  if (typeof value === 'object' && value !== null && 'name' in value) {
    const name = (value as { name?: unknown }).name;
    if (typeof name === 'string') {
      const trimmed = name.trim();
      if (EXCEPTION_RE.test(trimmed)) return trimmed;
    }
  }
  return 'Error';
}

const REPO_RELATIVE_PREFIXES = ['frontend/', 'timelister/', 'ansatt/', 'portal-shared/'] as const;

function normalizeScriptFile(rawUrl: string, origin: string, page: string): string | null {
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  const lower = trimmed.toLowerCase();
  if (IGNORED_URL_SCHEMES.some((scheme) => lower.startsWith(scheme))) return null;

  let path: string;
  if (
    trimmed.startsWith('/') ||
    REPO_RELATIVE_PREFIXES.some((prefix) => trimmed.startsWith(prefix))
  ) {
    path = trimmed.split(/[?#]/, 1)[0] ?? '';
  } else {
    try {
      const parsed = new URL(trimmed);
      if (origin && parsed.origin !== origin) return null;
      path = parsed.pathname;
    } catch {
      return null;
    }
  }

  if (
    !path ||
    path.includes('..') ||
    /%2e%2e/i.test(path) ||
    path.includes('\\') ||
    /[\u0000-\u001f\u007f]/.test(path) ||
    path.includes('@') ||
    /%40/i.test(path)
  ) {
    return null;
  }
  if (
    path.startsWith('/_astro/') ||
    REPO_RELATIVE_PREFIXES.some((prefix) => path.startsWith(prefix)) ||
    path === page
  ) {
    return path.slice(0, 200);
  }
  return null;
}

function sanitizeFunctionName(raw: string | undefined): string {
  if (!raw) return '<anonymous>';
  const cleaned = raw
    .trim()
    .replace(/^(?:async|new)\s+/, '')
    .replace(/\s+\[as\s+[^\]]+\]$/, '');
  if (!cleaned || cleaned.includes('@') || /%40/i.test(cleaned) || !FUNC_RE.test(cleaned)) {
    return '<anonymous>';
  }
  return cleaned;
}

function parseRawStackLine(line: string): {
  fnName?: string;
  urlPart: string;
  lineNo: number;
} | null {
  // Chrome / Edge / V8: "at fn (https://host/_astro/a.js:12:34)", "at async fn (...)", or "at https://host/_astro/a.js:12:34"
  const v8Named = /^at\s+(.+?)\s+\((.+):(\d+):(\d+)\)$/.exec(line);
  if (v8Named !== null) {
    return {
      fnName: v8Named[1],
      urlPart: v8Named[2]!,
      lineNo: Number.parseInt(v8Named[3] ?? '0', 10) || 0,
    };
  }
  const v8Anon = /^at\s+(.+):(\d+):(\d+)$/.exec(line);
  if (v8Anon !== null) {
    return {
      urlPart: v8Anon[1]!,
      lineNo: Number.parseInt(v8Anon[2] ?? '0', 10) || 0,
    };
  }
  // Firefox / Safari: "fn@https://host/_astro/a.js:12:34" or "@https://host/_astro/a.js:12:34"
  const gecko = /^([^@]*)@(.+):(\d+):(\d+)$/.exec(line);
  if (gecko !== null) {
    return {
      fnName: gecko[1] || undefined,
      urlPart: gecko[2]!,
      lineNo: Number.parseInt(gecko[3] ?? '0', 10) || 0,
    };
  }
  return null;
}

function isForeignScriptUrl(rawUrl: string, origin: string): boolean {
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  if (IGNORED_URL_SCHEMES.some((scheme) => lower.startsWith(scheme))) return true;
  if (SYNTHETIC_SCRIPT_URL_RE.test(trimmed)) return true;
  if (origin && (lower.startsWith('http://') || lower.startsWith('https://'))) {
    try {
      return new URL(trimmed).origin !== origin;
    } catch {
      return true;
    }
  }
  return false;
}

function hasForeignStackOrigin(stack: string | undefined, origin: string): boolean {
  if (!stack) return false;
  const lines = stack.split('\n');
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i]!.trim();
    if (!line) continue;
    const parsed = parseRawStackLine(line);
    if (parsed !== null && isForeignScriptUrl(parsed.urlPart, origin)) {
      return true;
    }
    // Skip V8's line-0 exception header (`TypeError: ...`) so a first-party
    // error message mentioning `data:` or `blob:` is not misclassified as an
    // extension/foreign stack frame.
    if (i === 0 && parsed === null && /^[A-Za-z_][A-Za-z0-9_$.]*:/.test(line)) {
      continue;
    }
    const lower = line.toLowerCase();
    if (
      IGNORED_URL_SCHEMES.some((scheme) => scheme !== 'eval' && lower.includes(scheme)) ||
      SYNTHETIC_STACK_LINE_RE.test(line)
    ) {
      return true;
    }
  }
  return false;
}

function extractErrorStack(value: unknown): string | undefined {
  if (typeof value === 'object' && value !== null && 'stack' in value) {
    const stack = (value as { stack?: unknown }).stack;
    if (typeof stack === 'string') return stack;
  }
  return undefined;
}

function isTransientTypeErrorMessage(lowerText: string): boolean {
  if (!lowerText) return false;
  if (
    lowerText === 'load failed' ||
    lowerText === 'typeerror: load failed' ||
    lowerText === 'uncaught typeerror: load failed'
  ) {
    return true;
  }
  return TRANSIENT_TYPEERROR_SUBSTRINGS.some((needle) => lowerText.includes(needle));
}

const INLINE_SCRIPT_FN_PREFIX = 'myntosInline';

function isUnownedDocumentScriptInjection(
  kind: ClientErrorKind,
  frames: readonly ClientErrorFrame[],
  page: string,
): boolean {
  // All bundled first-party code lives under /_astro/, and every executable
  // inline <script is:inline> runs inside a named `myntosInline*` function.
  // An unhandled error or rejection whose frames only point at the document
  // URL (`<page>`) without any `myntosInline*` frame comes from an extension
  // `<script>` injection or iOS WKWebView `evaluateJavaScript` bridge (line 1
  // for minified single-line scripts, or line 2+ for multi-line user scripts).
  if (kind !== 'unhandled_error' && kind !== 'unhandled_rejection') return false;
  if (frames.length === 0) return false;
  return (
    frames.every((frame) => frame.file === page) &&
    !frames.some((frame) => frame.function.startsWith(INLINE_SCRIPT_FN_PREFIX))
  );
}

/**
 * Parse a Chrome/V8 or Firefox/Safari stack trace into first-party frames,
 * ordered innermost-last to match backend `ServerError.frames`.
 */
export function parseStackFrames(
  stack: string | undefined,
  origin: string,
  page: string,
): ClientErrorFrame[] {
  if (!stack) return [];
  const frames: ClientErrorFrame[] = [];
  for (const rawLine of stack.split('\n')) {
    const line = rawLine.trim();
    if (!line) continue;

    const parsed = parseRawStackLine(line);
    if (parsed === null) continue;

    const file = normalizeScriptFile(parsed.urlPart, origin, page);
    if (file === null) continue;
    frames.push({
      file,
      line: Math.max(0, Math.min(parsed.lineNo, 1_000_000)),
      function: sanitizeFunctionName(parsed.fnName),
    });
  }
  // JS stacks are innermost-first; reverse to innermost-last for /drift/.
  frames.reverse();
  return frames.slice(-MAX_FRAMES);
}

/** Drop known noisy browser / extension / cross-origin / adblocker events. */
export function shouldIgnoreEvent(info: {
  message?: string;
  filename?: string;
  error?: unknown;
  origin: string;
  page?: string;
}): boolean {
  const msg = (info.message ?? '').trim();
  const lowerMsg = msg.toLowerCase();
  if (msg === 'Script error.' || msg === 'Script error') return true;

  const errName = extractExceptionName(info.error);
  if (errName === 'AbortError') return true;

  const errMsg =
    typeof info.error === 'object' &&
    info.error !== null &&
    'message' in info.error &&
    typeof (info.error as { message?: unknown }).message === 'string'
      ? ((info.error as { message: string }).message || '').trim().toLowerCase()
      : '';

  if (
    IGNORED_MESSAGE_SUBSTRINGS.some(
      (needle) => lowerMsg.includes(needle) || errMsg.includes(needle),
    )
  ) {
    return true;
  }

  if (
    errName === 'TypeError' &&
    (isTransientTypeErrorMessage(lowerMsg) || isTransientTypeErrorMessage(errMsg))
  ) {
    return true;
  }

  if (info.filename && isForeignScriptUrl(info.filename, info.origin)) {
    return true;
  }

  const stack = extractErrorStack(info.error);
  if (stack && hasForeignStackOrigin(stack, info.origin)) {
    const page = sanitizePagePath(
      info.page ?? (typeof window !== 'undefined' ? window.location.pathname : '/'),
    );
    if (parseStackFrames(stack, info.origin, page).length === 0) {
      return true;
    }
  }

  return false;
}

function sanitizeExplicitFrames(
  frames: readonly ClientErrorFrame[],
  origin: string,
  page: string,
): ClientErrorFrame[] {
  const safe: ClientErrorFrame[] = [];
  for (const frame of frames.slice(0, MAX_FRAMES)) {
    const file = normalizeScriptFile(frame.file, origin, page);
    if (file === null) continue;
    safe.push({
      file,
      line: Number.isFinite(frame.line) ? Math.max(0, Math.min(Math.trunc(frame.line), 1_000_000)) : 0,
      function: sanitizeFunctionName(frame.function),
    });
  }
  return safe;
}

function buildPayload(
  kind: ClientErrorKind,
  error: unknown,
  opts?: { filename?: string; lineno?: number; page?: string; frames?: ClientErrorFrame[] },
): ClientErrorPayload {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const page = sanitizePagePath(
    opts?.page ?? (typeof window !== 'undefined' ? window.location.pathname : '/'),
  );
  const stack =
    typeof error === 'object' && error !== null && 'stack' in error
      ? typeof (error as { stack?: unknown }).stack === 'string'
        ? (error as { stack: string }).stack
        : undefined
      : undefined;
  const frames =
    opts?.frames && opts.frames.length > 0
      ? sanitizeExplicitFrames(opts.frames, origin, page)
      : parseStackFrames(stack, origin, page);
  if (frames.length === 0 && opts?.filename) {
    const file = normalizeScriptFile(opts.filename, origin, page);
    if (file !== null) {
      frames.push({
        file,
        line: Math.max(0, Math.min(opts.lineno ?? 0, 1_000_000)),
        function: '<global>',
      });
    }
  }
  return {
    app: APP,
    kind,
    exception: extractExceptionName(error),
    page,
    frames,
  };
}

/** Send one zero-PII browser error report, subject to dedupe and per-load cap. */
export function reportClientError(
  kind: ClientErrorKind,
  error?: unknown,
  opts?: { filename?: string; lineno?: number; page?: string; frames?: ClientErrorFrame[] },
): void {
  if (typeof window === 'undefined' || typeof fetch !== 'function') return;
  if (isAwaitingCompanyPreference()) {
    if (pendingQueue.length < MAX_PENDING_BEFORE_CONSENT) {
      pendingQueue.push({ kind, error, opts });
    }
    return;
  }
  if (!isReportingAllowed()) return;
  if (sending || sentCount >= MAX_REPORTS_PER_LOAD) return;

  try {
    const origin = typeof window !== 'undefined' ? window.location.origin : '';
    const payload = buildPayload(kind, error, opts);
    if (kind === 'unhandled_error' || kind === 'unhandled_rejection') {
      // Drop opaque third-party / extension noise and unowned document-URL
      // script injections (WKWebView evaluateJavaScript / WKUserScript /
      // extension <script>). Every first-party bundled script lives under
      // `/_astro/` and every executable `<script is:inline>` uses a
      // `myntosInline*` function, so an `unhandled_error` with zero first-party
      // frames (and no first-party `event.filename`) comes from an external
      // host/WebView/extension injection and cannot be attributed to Myntos.
      if (payload.frames.length === 0) {
        if (kind === 'unhandled_error') return;
        if (!(error instanceof Error)) return;
        if (hasForeignStackOrigin(extractErrorStack(error), origin)) return;
      }
      if (isUnownedDocumentScriptInjection(kind, payload.frames, payload.page)) {
        return;
      }
    }
    const top = payload.frames.at(-1);
    const key = `${payload.kind}|${payload.exception}|${payload.page}|${top?.file ?? ''}:${top?.function ?? ''}`;
    if (sentKeys.has(key)) return;
    sentKeys.add(key);
    sentCount += 1;

    sending = true;
    void fetch(`${configuredApiBase}/api/v1/klientfeil`, {
      method: 'POST',
      credentials: 'omit',
      keepalive: true,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }).catch(() => undefined);
  } catch {
    // Error reporting must never crash the page or recurse.
  } finally {
    sending = false;
  }
}

/**
 * Report unexpected JS exceptions inside a `catch` block while ignoring
 * expected HTTP/network `ApiError`s, `WrongCompanyError` (already reported at
 * throw site), `AbortError`s, and transient browser fetch/chunk-import
 * `TypeError`s.
 */
export function reportUnexpectedError(error: unknown): void {
  if (typeof error === 'object' && error !== null && 'name' in error) {
    const name = (error as { name?: unknown }).name;
    if (name === 'ApiError' || name === 'WrongCompanyError' || name === 'AbortError') {
      return;
    }
    if (name === 'TypeError' && 'message' in error) {
      const msg = (error as { message?: unknown }).message;
      if (typeof msg === 'string' && isTransientTypeErrorMessage(msg.trim().toLowerCase())) {
        return;
      }
    }
  }
  reportClientError('caught_error', error);
}

const ALLOWED_I18N_SLOTS = new Set(['findings', 'violations', 'status', 'alert', 'errors']);

/**
 * Report that untranslated or mixed Norwegian prose remained visible inside a
 * system error, finding, or status container while English UI is active.
 * Strictly zero-PII: only the page path and allowlisted slot name are sent.
 */
export function reportUntranslatedUi(slot: string): void {
  const safeSlot = ALLOWED_I18N_SLOTS.has(slot) ? slot : 'status';
  reportClientError(
    'untranslated_en_ui',
    { name: 'I18nLeakError' },
    {
      frames: [{ file: 'frontend/src/lib/i18n.ts', line: 0, function: `i18n.${safeSlot}` }],
    },
  );
}

/** Install global browser error handlers and drain any early-boot errors. */
export function installClientErrorReporting(options?: { apiBaseUrl?: string }): void {
  if (options?.apiBaseUrl) {
    configuredApiBase = options.apiBaseUrl.replace(/\/+$/, '');
  }
  if (typeof window === 'undefined' || installed) return;
  installed = true;

  const origin = window.location.origin;

  if (typeof window.__myntosEarlyCleanup === 'function') {
    try {
      window.__myntosEarlyCleanup();
    } catch {
      // Ignore cleanup failures.
    }
    delete window.__myntosEarlyCleanup;
  }

  window.addEventListener('error', (event: ErrorEvent) => {
    if (
      shouldIgnoreEvent({
        message: event.message,
        filename: event.filename,
        error: event.error,
        origin,
      })
    ) {
      return;
    }
    reportClientError('unhandled_error', event.error, {
      filename: event.filename,
      lineno: event.lineno,
    });
  });

  window.addEventListener('unhandledrejection', (event: PromiseRejectionEvent) => {
    const reason = event.reason;
    if (typeof reason === 'object' && reason !== null && 'name' in reason) {
      const name = (reason as { name?: unknown }).name;
      // ApiError rejections from cancelled/unhandled flows are handled by UI or
      // already reported on the backend; avoid noisy duplicates for 4xx/network.
      if (name === 'ApiError' || name === 'WrongCompanyError' || name === 'AbortError') {
        return;
      }
    }
    if (shouldIgnoreEvent({ error: reason, origin })) return;
    reportClientError('unhandled_rejection', reason);
  });

  const early = window.__myntosEarlyErrors;
  if (Array.isArray(early) && early.length > 0) {
    const queued = early.splice(0, early.length);
    for (const item of queued) {
      if (
        item.kind === 'unhandled_rejection' &&
        typeof item.error === 'object' &&
        item.error !== null &&
        'name' in item.error
      ) {
        const name = (item.error as { name?: unknown }).name;
        if (name === 'ApiError' || name === 'WrongCompanyError' || name === 'AbortError') {
          continue;
        }
      }
      if (
        shouldIgnoreEvent({
          message: item.message,
          filename: item.filename,
          error: item.error,
          origin,
        })
      ) {
        continue;
      }
      reportClientError(item.kind, item.error, {
        filename: item.filename,
        lineno: item.lineno,
      });
    }
  }
}

/** Reset internal state for unit tests. */
export function resetClientErrorReporting(): void {
  installed = false;
  configuredApiBase = DEFAULT_API_BASE_URL;
  sentCount = 0;
  sending = false;
  reportingEnabled = null;
  sentKeys.clear();
  pendingQueue.length = 0;
}

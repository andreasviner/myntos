/**
 * Edge Cloudflare Worker for `myntos.no` static assets.
 *
 * Why this exists:
 * 1. Safe caching of hashed assets (`/_astro/*`) and error responses:
 *    `@astrojs/cloudflare` emits `/_astro/* -> Cache-Control: public,
 *    max-age=31536000, immutable` into `dist/client/_headers`, and Cloudflare
 *    Workers Static Assets applies `_headers` strictly by URL path even to 404
 *    responses. A transient 404 during a deploy rollout or from a stale page
 *    previously poisoned Chrome's cache for a full year with an `immutable`
 *    404 HTML page for a required JS module (such as `company.<hash>.js`),
 *    leaving the overview stuck on grey placeholders across normal reloads.
 *    Routing `/_astro/*` through this Worker with `not_found_handling: "none"`
 *    guarantees that `immutable` is sent ONLY on successful (2xx/304) hashed
 *    assets, while every 4xx/5xx response is explicitly `Cache-Control: no-store`
 *    with no `ETag`.
 *
 * 2. Missing-page handling (`not_found_handling: "none"`):
 *    Serves `/404` HTML with status 404 and `Cache-Control: no-store` for
 *    missing pages, while missing `/_astro/*` files return a plain-text 404
 *    with `Cache-Control: no-store`.
 *
 * Non-HTML root metadata assets (icons, `og-image.png`, `robots.txt`,
 * sitemaps, `/llms.txt`, `/llms-full.txt`, `/llms/help/*`, `/llms/skills/*`,
 * `.well-known/*`) bypass this Worker via negative `run_worker_first` rules in
 * `wrangler.deploy.jsonc`, while `/llms/` HTML still passes through this Worker.
 */

/** Minimal Cloudflare ASSETS binding surface (keeps strict TS free of extra deps). */
export interface AssetsBinding {
  fetch(request: Request): Promise<Response>;
}

export interface WorkerEnv {
  readonly ASSETS: AssetsBinding;
}

/**
 * Security headers mirrored from `frontend/public/_headers`.
 *
 * Cloudflare Workers Static Assets does not apply `_headers` to responses
 * returned through a `run_worker_first` Worker, so we enforce the exact same
 * header set here on every proxied response.
 */
export const SECURITY_HEADERS: Readonly<Record<string, string>> = {
  'Strict-Transport-Security': 'max-age=31536000',
  'X-Frame-Options': 'SAMEORIGIN',
  'Content-Security-Policy':
    "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'; connect-src 'self' https://api.myntos.no https://challenges.cloudflare.com https://status-api.myntos.no; img-src 'self' data: blob:; font-src 'self'; frame-src 'self' blob: https://challenges.cloudflare.com; worker-src 'none'; upgrade-insecure-requests",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=()',
  'Cross-Origin-Opener-Policy': 'same-origin-allow-popups',
  'Cross-Origin-Resource-Policy': 'same-site',
};

export const IMMUTABLE_CACHE_CONTROL = 'public, max-age=31536000, immutable';
export const NO_STORE_CACHE_CONTROL = 'no-store';
export const QUERY_VARIANT_ROBOTS_TAG = 'noindex, follow';

/**
 * Query parameters that alter client-side rendering mode (`?forside=1`,
 * `?lang=en`, `?app=1`) without forming a distinct canonical URL.
 *
 * When a search crawler fetches a URL carrying one of these parameters (for
 * example `/?forside=1&lang=en`), client-side language translation can cause
 * Google to ignore `<link rel="canonical" href="https://myntos.no/">` and index
 * the parameterized URL separately. Emitting `X-Robots-Tag: noindex, follow` on
 * HTML responses for these view variants keeps only clean canonical URLs in the
 * index while preserving link equity.
 */
const NON_CANONICAL_VIEW_PARAMS: ReadonlySet<string> = new Set(['forside', 'lang', 'app']);

/** True when the pathname targets a content-hashed build artifact under `/_astro/`. */
export function isHashedAssetPath(pathname: string): boolean {
  return pathname.replace(/^\/+/, '/').startsWith('/_astro/');
}

const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;
const ENCODED_UNSAFE_PATH_RE = /(?:%5c|%0[0-9a-f]|%1[0-9a-f]|%7f)/i;

function isHtmlContentType(contentType: string): boolean {
  const lower = contentType.toLowerCase();
  return lower.includes('text/html') || lower.includes('application/xhtml+xml');
}

/**
 * True when a 3xx `Location` header stays strictly on the same origin and
 * cannot act as a protocol-relative (`//evil.example`) or backslash open
 * redirect (for example from Cloudflare Static Assets' trailing-slash handler
 * on double-slash paths like `GET //evil.example`).
 */
export function isSafeSameOriginRedirectLocation(location: string, requestUrl: string): boolean {
  // Check raw control characters BEFORE `.trim()` so leading/trailing CR/LF/TAB
  // characters are never stripped away before validation.
  if (CONTROL_CHARS_RE.test(location)) return false;
  const trimmed = location.trim();
  if (!trimmed || ENCODED_UNSAFE_PATH_RE.test(trimmed) || trimmed.includes('\\')) {
    return false;
  }
  if (trimmed.startsWith('//') || /^\/(?:%2f|%5c)/i.test(trimmed)) return false;
  try {
    const req = new URL(requestUrl);
    const resolved = new URL(trimmed, req.origin);
    if (resolved.origin !== req.origin) return false;
    if (resolved.username !== '' || resolved.password !== '') return false;
    if (
      resolved.pathname.startsWith('//') ||
      resolved.pathname.includes('\\') ||
      /^\/(?:%2f|%5c)/i.test(resolved.pathname) ||
      ENCODED_UNSAFE_PATH_RE.test(resolved.pathname)
    ) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

/** True when the URL carries a client-side view/language toggle query parameter. */
export function hasNonCanonicalViewQuery(searchParams: URLSearchParams): boolean {
  for (const key of searchParams.keys()) {
    if (NON_CANONICAL_VIEW_PARAMS.has(key.toLowerCase())) {
      return true;
    }
  }
  return false;
}

function applySecurityHeaders(
  headers: Headers,
  opts: {
    status: number;
    isHtml: boolean;
    isHashedAsset: boolean;
    isNonCanonicalView?: boolean;
  },
): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    headers.set(name, value);
  }
  if (opts.status >= 400) {
    // Error responses must never be cached by browsers or shared proxies,
    // especially 404s under `/_astro/*` that would otherwise inherit the
    // 1-year `immutable` header from `_headers`.
    headers.set('Cache-Control', NO_STORE_CACHE_CONTROL);
    headers.delete('ETag');
    return;
  }
  if (opts.isHashedAsset) {
    headers.set('Cache-Control', IMMUTABLE_CACHE_CONTROL);
    return;
  }
  if (opts.isHtml) {
    // HTML responses must always revalidate and must never inherit `immutable`
    // from `_headers` (for instance if an HTML fallback is ever served under `/_astro/*`).
    headers.set('Cache-Control', 'public, max-age=0, must-revalidate');
    if (opts.isNonCanonicalView) {
      headers.set('X-Robots-Tag', QUERY_VARIANT_ROBOTS_TAG);
    }
  }
}

function plainErrorResponse(
  method: string,
  status: number,
  text: string,
  extra?: Record<string, string>,
): Response {
  const headers = new Headers({
    'Content-Type': 'text/plain; charset=utf-8',
    ...extra,
  });
  applySecurityHeaders(headers, {
    status,
    isHtml: false,
    isHashedAsset: false,
  });
  return new Response(method === 'HEAD' ? null : text, { status, headers });
}

async function serveNotFoundPage(request: Request, env: WorkerEnv): Promise<Response> {
  // Fetch `/404` rather than `/404.html`: under Cloudflare Static Assets'
  // default `auto-trailing-slash` HTML handling, `/404.html` issues a 307
  // redirect to `/404`, whereas `/404` resolves directly to `404.html` (200).
  const notFoundReq = new Request(new URL('/404', request.url), {
    method: request.method,
  });
  const pageResponse = await env.ASSETS.fetch(notFoundReq);
  if (!pageResponse.ok) {
    void pageResponse.body?.cancel();
    return plainErrorResponse(request.method, 404, 'Not Found');
  }

  const contentType = pageResponse.headers.get('content-type') ?? '';
  const isHtml = isHtmlContentType(contentType);
  if (request.method.toUpperCase() === 'HEAD') {
    void pageResponse.body?.cancel();
  }
  const out = new Response(request.method.toUpperCase() === 'HEAD' ? null : pageResponse.body, {
    status: 404,
    headers: pageResponse.headers,
  });
  applySecurityHeaders(out.headers, {
    status: 404,
    isHtml,
    isHashedAsset: false,
  });
  return out;
}

export async function handleRequest(request: Request, env: WorkerEnv): Promise<Response> {
  const method = request.method.toUpperCase();
  if (method !== 'GET' && method !== 'HEAD') {
    return plainErrorResponse(method, 405, 'Method Not Allowed', { Allow: 'GET, HEAD' });
  }

  let parsed: URL;
  try {
    parsed = new URL(request.url);
  } catch {
    return plainErrorResponse(method, 400, 'Bad Request');
  }
  const pathname = parsed.pathname;
  const isNonCanonicalView = hasNonCanonicalViewQuery(parsed.searchParams);
  if (
    CONTROL_CHARS_RE.test(request.url) ||
    request.url.includes('\\') ||
    pathname.startsWith('//') ||
    pathname.includes('\\') ||
    /^\/(?:%2f|%5c)/i.test(pathname) ||
    ENCODED_UNSAFE_PATH_RE.test(pathname) ||
    CONTROL_CHARS_RE.test(pathname)
  ) {
    return plainErrorResponse(method, 404, 'Not Found');
  }
  const hashedAsset = isHashedAssetPath(pathname);
  const assetResponse = await env.ASSETS.fetch(request);

  if (assetResponse.status === 404) {
    void assetResponse.body?.cancel();
    if (hashedAsset) {
      return plainErrorResponse(method, 404, 'Not Found');
    }
    return serveNotFoundPage(request, env);
  }

  if (assetResponse.status >= 300 && assetResponse.status < 400) {
    const location = assetResponse.headers.get('location');
    if (location !== null && !isSafeSameOriginRedirectLocation(location, request.url)) {
      void assetResponse.body?.cancel();
      return plainErrorResponse(method, 404, 'Not Found');
    }
  }

  const dropBody = method === 'HEAD' || assetResponse.status === 204 || assetResponse.status === 304;
  if (dropBody) {
    void assetResponse.body?.cancel();
  }
  const out = new Response(dropBody ? null : assetResponse.body, assetResponse);
  const contentType = out.headers.get('content-type') ?? '';
  const isHtml = isHtmlContentType(contentType);
  applySecurityHeaders(out.headers, {
    status: out.status,
    isHtml,
    isHashedAsset:
      ((out.status >= 200 && out.status < 300) || out.status === 304) && hashedAsset && !isHtml,
    isNonCanonicalView,
  });
  return out;
}

export default {
  fetch: handleRequest,
};

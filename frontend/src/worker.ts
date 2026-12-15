/**
 * Edge Cloudflare Worker for `myntos.no` static assets.
 *
 * Why this exists:
 * 1. Google Ads' "Test connection" and automated site scanner look for the
 *    official `<script src="https://www.googletagmanager.com/gtag/js?id=AW-…">`
 *    tag in the initial `<head>` HTML of `myntos.no`. At the same time, `/`
 *    serves both the signed-out marketing page and the signed-in accounting
 *    dashboard, and SEC-31 forbids loading any Google script for signed-in
 *    users (even with cleared `localStorage` or when arriving from
 *    `ansatt.myntos.no` / `timelister.myntos.no` via the shared `.myntos.no`
 *    session cookie) or on URLs carrying tokens/PII query parameters
 *    (`/registrer/?epost=…`).
 *    Prerendered public marketing pages therefore include the Advanced Consent
 *    Mode v2 (`denied` by default, `ads_data_redaction: true`) `<head>` snippet
 *    marked with `data-myntos-google-tag-init` and `data-myntos-google-tag`.
 *    Whenever a request arrives with the `myntos_session` cookie or sensitive
 *    query parameters, this Worker strips both `<script>` elements at the edge
 *    with streaming `HTMLRewriter` before a single byte reaches the browser.
 *
 * 2. Safe caching of hashed assets (`/_astro/*`) and error responses:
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
 * Non-HTML root metadata assets (icons, `og-image.png`, `robots.txt`,
 * sitemaps, `llms*`, `.well-known/*`) bypass this Worker via negative
 * `run_worker_first` rules in `wrangler.deploy.jsonc`.
 */

/** Minimal Cloudflare ASSETS binding surface (keeps strict TS free of extra deps). */
export interface AssetsBinding {
  fetch(request: Request): Promise<Response>;
}

export interface WorkerEnv {
  readonly ASSETS: AssetsBinding;
}

interface RewriterElement {
  remove(): void;
}

interface EdgeHTMLRewriter {
  on(selector: string, handlers: { element(el: RewriterElement): void }): EdgeHTMLRewriter;
  transform(response: Response): Response;
}

type HTMLRewriterCtor = new () => EdgeHTMLRewriter;

/** Query parameter names that may carry PII, tokens, or invitation links (matches lib/siteprefs.ts). */
const SENSITIVE_QUERY_KEYS: readonly string[] = [
  'token',
  'epost',
  'navn',
  'email',
  'code',
  'state',
];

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
    "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'; upgrade-insecure-requests",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=()',
  'Cross-Origin-Opener-Policy': 'same-origin-allow-popups',
  'Cross-Origin-Resource-Policy': 'same-site',
};

export const IMMUTABLE_CACHE_CONTROL = 'public, max-age=31536000, immutable';
export const NO_STORE_CACHE_CONTROL = 'no-store';

const GOOGLE_TAG_SELECTOR = 'script[data-myntos-google-tag], script[data-myntos-google-tag-init]';
const SESSION_COOKIE_PATTERN = /(?:^|;\s*)myntos_session=/;

/** True when the pathname targets a content-hashed build artifact under `/_astro/`. */
export function isHashedAssetPath(pathname: string): boolean {
  return pathname.startsWith('/_astro/');
}

/** True when the request carries the HttpOnly `myntos_session` cookie. */
export function hasSessionCookie(cookieHeader: string | null | undefined): boolean {
  if (!cookieHeader) return false;
  return SESSION_COOKIE_PATTERN.test(cookieHeader);
}

/** True when the URL query string carries tokens, PII, or an invitation redirect. */
export function hasSensitiveQuery(search: string): boolean {
  const query = search.startsWith('?') ? search.slice(1) : search;
  if (query === '') return false;
  const params = new URLSearchParams(query);
  for (const key of SENSITIVE_QUERY_KEYS) {
    const value = params.get(key);
    if (value !== null && value.trim() !== '') return true;
  }
  const next = params.get('neste');
  if (next !== null) {
    const lowered = next.toLowerCase();
    if (
      lowered.includes('token=') ||
      lowered.includes('/invitasjon') ||
      lowered.includes('#ref=')
    ) {
      return true;
    }
  }
  return false;
}

/** Whether the static `<head>` Google tag must be stripped from HTML for this request. */
export function shouldStripGoogleTag(request: Request): boolean {
  if (hasSessionCookie(request.headers.get('cookie'))) return true;
  try {
    return hasSensitiveQuery(new URL(request.url).search);
  } catch {
    return true;
  }
}

function applySecurityHeaders(
  headers: Headers,
  opts: {
    status: number;
    isHtml: boolean;
    isHashedAsset: boolean;
    stripped: boolean;
  },
): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    if (!headers.has(name)) headers.set(name, value);
  }
  if (opts.isHtml) {
    const vary = headers.get('Vary') ?? '';
    if (!/\bcookie\b/i.test(vary)) {
      headers.set('Vary', vary ? `${vary}, Cookie` : 'Cookie');
    }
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
    if (opts.stripped) {
      headers.set('Cache-Control', 'private, no-store');
    } else if (!headers.has('Cache-Control')) {
      headers.set('Cache-Control', 'public, max-age=0, must-revalidate');
    }
  }
}

const GOOGLE_TAG_ATTR_RES = [
  /\bdata-myntos-google-tag-init\b/,
  /\bdata-myntos-google-tag\b/,
] as const;

function stripGoogleTagFallback(html: string): string {
  // Linear fixed-point scanner (no HTML tag regexes) used only outside Cloudflare
  // workerd; production strips tags via Cloudflare HTMLRewriter.
  let out = html;
  for (;;) {
    const lower = out.toLowerCase();
    let cursor = 0;
    let rebuilt = '';
    let removed = false;
    while (cursor < out.length) {
      const start = lower.indexOf('<script', cursor);
      if (start === -1) {
        rebuilt += out.slice(cursor);
        break;
      }
      const afterOpen = lower[start + 7] ?? '';
      if (afterOpen !== '>' && !/\s/.test(afterOpen) && afterOpen !== '/') {
        rebuilt += out.slice(cursor, start + 7);
        cursor = start + 7;
        continue;
      }
      const openEnd = out.indexOf('>', start + 7);
      if (openEnd === -1) {
        rebuilt += out.slice(cursor);
        break;
      }
      const openTagLower = lower.slice(start, openEnd + 1);
      if (!GOOGLE_TAG_ATTR_RES.some((re) => re.test(openTagLower))) {
        rebuilt += out.slice(cursor, openEnd + 1);
        cursor = openEnd + 1;
        continue;
      }
      let closePos = openEnd + 1;
      let closeEnd = -1;
      while (closePos < lower.length) {
        const idx = lower.indexOf('</script', closePos);
        if (idx === -1) break;
        const afterClose = lower[idx + 8] ?? '';
        if (afterClose === '>' || /\s/.test(afterClose) || afterClose === '/') {
          closeEnd = out.indexOf('>', idx + 8);
          break;
        }
        closePos = idx + 8;
      }
      if (closeEnd === -1) {
        rebuilt += out.slice(cursor);
        break;
      }
      rebuilt += out.slice(cursor, start);
      cursor = closeEnd + 1;
      removed = true;
    }
    if (!removed) return rebuilt;
    out = rebuilt;
  }
}

async function stripGoogleTagFromResponse(response: Response): Promise<Response> {
  const Rewriter = (globalThis as { HTMLRewriter?: HTMLRewriterCtor }).HTMLRewriter;
  if (typeof Rewriter === 'function') {
    return new Rewriter()
      .on(GOOGLE_TAG_SELECTOR, {
        element(el) {
          el.remove();
        },
      })
      .transform(response);
  }
  // Non-workerd fallback (Vitest / Node unit tests).
  const html = await response.text();
  return new Response(stripGoogleTagFallback(html), response);
}

function plainErrorResponse(method: string, status: number, text: string, extra?: Record<string, string>): Response {
  const headers = new Headers({
    'Content-Type': 'text/plain; charset=utf-8',
    ...extra,
  });
  applySecurityHeaders(headers, {
    status,
    isHtml: false,
    isHashedAsset: false,
    stripped: false,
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
  const isHtml = contentType.toLowerCase().includes('text/html');
  const strip = isHtml && shouldStripGoogleTag(request);
  const resolved =
    strip && request.method !== 'HEAD'
      ? await stripGoogleTagFromResponse(pageResponse)
      : pageResponse;

  const out = new Response(request.method === 'HEAD' ? null : resolved.body, {
    status: 404,
    headers: resolved.headers,
  });
  if (strip) out.headers.delete('content-length');
  applySecurityHeaders(out.headers, {
    status: 404,
    isHtml,
    isHashedAsset: false,
    stripped: strip,
  });
  return out;
}

export async function handleRequest(request: Request, env: WorkerEnv): Promise<Response> {
  const method = request.method.toUpperCase();
  if (method !== 'GET' && method !== 'HEAD') {
    return plainErrorResponse(method, 405, 'Method Not Allowed', { Allow: 'GET, HEAD' });
  }

  let pathname = '/';
  try {
    pathname = new URL(request.url).pathname;
  } catch {
    pathname = '/';
  }
  const hashedAsset = isHashedAssetPath(pathname);
  const shouldStrip = shouldStripGoogleTag(request);
  // SEC-31: Never let conditional validators (`If-None-Match` / `If-Modified-Since`)
  // produce a `304 Not Modified` from Cloudflare Assets when the request requires
  // Google tag stripping, so a browser cannot revalidate a pre-login cached copy.
  let assetRequest = request;
  if (
    shouldStrip &&
    (request.headers.has('if-none-match') || request.headers.has('if-modified-since'))
  ) {
    const headers = new Headers(request.headers);
    headers.delete('if-none-match');
    headers.delete('if-modified-since');
    assetRequest = new Request(request, { headers });
  }

  const assetResponse = await env.ASSETS.fetch(assetRequest);

  if (assetResponse.status === 404) {
    void assetResponse.body?.cancel();
    if (hashedAsset) {
      return plainErrorResponse(method, 404, 'Not Found');
    }
    return serveNotFoundPage(request, env);
  }

  if (assetResponse.status >= 400) {
    const out = new Response(method === 'HEAD' ? null : assetResponse.body, assetResponse);
    applySecurityHeaders(out.headers, {
      status: out.status,
      isHtml: (out.headers.get('content-type') ?? '').toLowerCase().includes('text/html'),
      isHashedAsset: false,
      stripped: false,
    });
    return out;
  }

  const contentType = assetResponse.headers.get('content-type') ?? '';
  const isHtml = contentType.toLowerCase().includes('text/html');
  const strip = isHtml && assetResponse.status === 200 && shouldStrip;

  if (!strip || method === 'HEAD') {
    const out = new Response(method === 'HEAD' ? null : assetResponse.body, assetResponse);
    if (strip) {
      out.headers.delete('content-length');
      out.headers.delete('etag');
    }
    applySecurityHeaders(out.headers, {
      status: out.status,
      isHtml,
      isHashedAsset: hashedAsset,
      stripped: strip,
    });
    return out;
  }

  const transformed = await stripGoogleTagFromResponse(assetResponse);
  const out = new Response(transformed.body, transformed);
  out.headers.delete('content-length');
  out.headers.delete('etag');
  applySecurityHeaders(out.headers, {
    status: out.status,
    isHtml: true,
    isHashedAsset: false,
    stripped: true,
  });
  return out;
}

export default {
  fetch: handleRequest,
};

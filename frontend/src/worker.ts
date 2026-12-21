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

/** True when the pathname targets a content-hashed build artifact under `/_astro/`. */
export function isHashedAssetPath(pathname: string): boolean {
  return pathname.startsWith('/_astro/');
}

function applySecurityHeaders(
  headers: Headers,
  opts: {
    status: number;
    isHtml: boolean;
    isHashedAsset: boolean;
  },
): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    if (!headers.has(name)) headers.set(name, value);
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
  if (opts.isHtml && !headers.has('Cache-Control')) {
    headers.set('Cache-Control', 'public, max-age=0, must-revalidate');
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
  const isHtml = contentType.toLowerCase().includes('text/html');
  const out = new Response(request.method === 'HEAD' ? null : pageResponse.body, {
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

  let pathname = '/';
  try {
    pathname = new URL(request.url).pathname;
  } catch {
    pathname = '/';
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

  const out = new Response(method === 'HEAD' ? null : assetResponse.body, assetResponse);
  const contentType = out.headers.get('content-type') ?? '';
  const isHtml = contentType.toLowerCase().includes('text/html');
  applySecurityHeaders(out.headers, {
    status: out.status,
    isHtml,
    isHashedAsset: out.status < 400 && hashedAsset,
  });
  return out;
}

export default {
  fetch: handleRequest,
};

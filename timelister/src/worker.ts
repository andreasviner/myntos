/**
 * Edge Cloudflare Worker fallback for `timelister.myntos.no` missing routes.
 *
 * Why this exists:
 * `@astrojs/cloudflare` writes `/_astro/* -> Cache-Control: public,
 * max-age=31536000, immutable` into `dist/client/_headers`, and Cloudflare
 * Workers Static Assets applies `_headers` strictly by URL path even when
 * `not_found_handling: "404-page"` serves a 404 response. A transient 404
 * during a deploy rollout or from a stale page would therefore be cached for a
 * full year as `immutable`, breaking the portal across normal reloads.
 *
 * With asset-first routing (no `run_worker_first`) and
 * `not_found_handling: "none"` in `wrangler.deploy.jsonc`, all existing files
 * bypass this Worker completely (zero Worker invocations on 200 OK), while
 * misses fall through here so every 404 explicitly carries
 * `Cache-Control: no-store` and no `ETag`.
 */

export interface AssetsBinding {
  fetch(request: Request): Promise<Response>;
}

export interface WorkerEnv {
  readonly ASSETS: AssetsBinding;
}

/** Security headers mirrored from `timelister/public/_headers`. */
export const SECURITY_HEADERS: Readonly<Record<string, string>> = {
  'Strict-Transport-Security': 'max-age=31536000',
  'X-Frame-Options': 'DENY',
  'Content-Security-Policy':
    "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'; upgrade-insecure-requests",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=()',
  'Cross-Origin-Opener-Policy': 'same-origin-allow-popups',
  'Cross-Origin-Resource-Policy': 'same-site',
};

export const NO_STORE_CACHE_CONTROL = 'no-store';

export function isHashedAssetPath(pathname: string): boolean {
  return pathname.startsWith('/_astro/');
}

function applyErrorHeaders(headers: Headers): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    if (!headers.has(name)) headers.set(name, value);
  }
  headers.set('Cache-Control', NO_STORE_CACHE_CONTROL);
  headers.delete('ETag');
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
  applyErrorHeaders(headers);
  return new Response(method === 'HEAD' ? null : text, { status, headers });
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

  if (isHashedAssetPath(pathname)) {
    return plainErrorResponse(method, 404, 'Not Found');
  }

  // Fetch `/404` rather than `/404.html`: under Cloudflare Static Assets'
  // default `auto-trailing-slash` handling, `/404.html` redirects to `/404`.
  const pageResponse = await env.ASSETS.fetch(
    new Request(new URL('/404', request.url), { method }),
  );
  if (!pageResponse.ok) {
    void pageResponse.body?.cancel();
    return plainErrorResponse(method, 404, 'Not Found');
  }

  const out = new Response(method === 'HEAD' ? null : pageResponse.body, {
    status: 404,
    headers: pageResponse.headers,
  });
  applyErrorHeaders(out.headers);
  return out;
}

export default {
  fetch: handleRequest,
};

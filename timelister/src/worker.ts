/**
 * Edge Cloudflare Worker for `timelister.myntos.no` static assets.
 *
 * Why this exists:
 * 1. Open-redirect and malformed-path protection:
 *    Blocks protocol-relative (`//evil.example`), backslash, and control-char
 *    paths before Cloudflare Static Assets' `auto-trailing-slash` handler runs,
 *    and validates every 3xx `Location` header stays strictly same-origin.
 * 2. Safe caching of hashed assets (`/_astro/*`) and error responses:
 *    Attaches `Cache-Control: public, max-age=31536000, immutable` ONLY to
 *    successful (2xx/304) non-HTML `/_astro/*` files, while every 4xx/5xx
 *    response carries `Cache-Control: no-store` and no `ETag`.
 * 3. Missing-page handling (`not_found_handling: "none"`):
 *    Serves `/404` HTML with status 404 and `Cache-Control: no-store` for
 *    missing pages, and plain-text 404 for missing `/_astro/*` chunks.
 */

export interface AssetsBinding {
  fetch(request: Request): Promise<Response>;
}

export interface WorkerEnv {
  readonly ASSETS: AssetsBinding;
}

/**
 * Security headers mirrored from `timelister/public/_headers`.
 *
 * Cloudflare Workers Static Assets does not apply `_headers` to responses
 * returned through a `run_worker_first` Worker, so we enforce the exact same
 * header set here on every response.
 */
export const SECURITY_HEADERS: Readonly<Record<string, string>> = {
  'Strict-Transport-Security': 'max-age=31536000',
  'X-Frame-Options': 'DENY',
  'Content-Security-Policy':
    "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'; connect-src 'self' https://api.myntos.no; img-src 'self' data: blob:; font-src 'self'; frame-src 'none'; worker-src 'none'; upgrade-insecure-requests",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=()',
  'Cross-Origin-Opener-Policy': 'same-origin-allow-popups',
  'Cross-Origin-Resource-Policy': 'same-site',
};

export const IMMUTABLE_CACHE_CONTROL = 'public, max-age=31536000, immutable';
export const NO_STORE_CACHE_CONTROL = 'no-store';

const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;

export function isHashedAssetPath(pathname: string): boolean {
  return pathname.replace(/^\/+/, '/').startsWith('/_astro/');
}

/**
 * True when a 3xx `Location` header stays strictly on the same origin and
 * cannot act as a protocol-relative (`//evil.example`) or backslash open
 * redirect.
 */
export function isSafeSameOriginRedirectLocation(location: string, requestUrl: string): boolean {
  const trimmed = location.trim();
  if (!trimmed || CONTROL_CHARS_RE.test(trimmed) || trimmed.includes('\\')) return false;
  if (trimmed.startsWith('//') || /^\/(?:%2f|%5c)/i.test(trimmed)) return false;
  try {
    const req = new URL(requestUrl);
    const resolved = new URL(trimmed, req.origin);
    if (resolved.origin !== req.origin) return false;
    if (resolved.pathname.startsWith('//') || resolved.pathname.includes('\\')) return false;
    return true;
  } catch {
    return false;
  }
}

function applySecurityHeaders(
  headers: Headers,
  opts: { status: number; isHtml: boolean; isHashedAsset: boolean },
): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    headers.set(name, value);
  }
  if (opts.status >= 400) {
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
  applySecurityHeaders(headers, { status, isHtml: false, isHashedAsset: false });
  return new Response(method === 'HEAD' ? null : text, { status, headers });
}

async function serveNotFoundPage(parsedUrl: URL, method: string, env: WorkerEnv): Promise<Response> {
  // Fetch `/404` rather than `/404.html`: under Cloudflare Static Assets'
  // default `auto-trailing-slash` handling, `/404.html` redirects to `/404`.
  const pageResponse = await env.ASSETS.fetch(
    new Request(new URL('/404', parsedUrl), { method }),
  );
  if (!pageResponse.ok) {
    void pageResponse.body?.cancel();
    return plainErrorResponse(method, 404, 'Not Found');
  }

  const contentType = pageResponse.headers.get('content-type') ?? '';
  const isHtml = contentType.toLowerCase().includes('text/html');
  const out = new Response(method === 'HEAD' ? null : pageResponse.body, {
    status: 404,
    headers: pageResponse.headers,
  });
  applySecurityHeaders(out.headers, { status: 404, isHtml, isHashedAsset: false });
  return out;
}

export async function handleRequest(request: Request, env: WorkerEnv): Promise<Response> {
  const method = request.method.toUpperCase();
  if (method !== 'GET' && method !== 'HEAD') {
    return plainErrorResponse(method, 405, 'Method Not Allowed', { Allow: 'GET, HEAD' });
  }

  let parsedUrl: URL;
  try {
    parsedUrl = new URL(request.url);
  } catch {
    return plainErrorResponse(method, 400, 'Bad Request');
  }

  const { pathname } = parsedUrl;
  if (
    request.url.includes('\\') ||
    pathname.startsWith('//') ||
    pathname.includes('\\') ||
    /^\/(?:%2f|%5c)/i.test(pathname) ||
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
    return serveNotFoundPage(parsedUrl, method, env);
  }

  if (assetResponse.status >= 300 && assetResponse.status < 400) {
    const location = assetResponse.headers.get('location');
    if (location !== null && !isSafeSameOriginRedirectLocation(location, request.url)) {
      void assetResponse.body?.cancel();
      return plainErrorResponse(method, 404, 'Not Found');
    }
  }

  const out = new Response(method === 'HEAD' ? null : assetResponse.body, assetResponse);
  const contentType = out.headers.get('content-type') ?? '';
  const isHtml = contentType.toLowerCase().includes('text/html');
  applySecurityHeaders(out.headers, {
    status: out.status,
    isHtml,
    isHashedAsset:
      ((out.status >= 200 && out.status < 300) || out.status === 304) && hashedAsset && !isHtml,
  });
  return out;
}

export default {
  fetch: handleRequest,
};

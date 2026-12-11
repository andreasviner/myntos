/**
 * Edge Cloudflare Worker for `myntos.no` static assets.
 *
 * Why this exists:
 * Google Ads' "Test connection" and automated site scanner look for the
 * official `<script src="https://www.googletagmanager.com/gtag/js?id=AW-…">`
 * tag in the initial `<head>` HTML of `myntos.no`. At the same time, `/` serves
 * both the signed-out marketing page and the signed-in accounting dashboard,
 * and SEC-31 forbids loading any Google script for signed-in users (even with
 * cleared `localStorage` or when arriving from `ansatt.myntos.no` /
 * `timelister.myntos.no` via the shared `.myntos.no` session cookie) or on URLs
 * carrying tokens/PII query parameters (`/registrer/?epost=…`).
 *
 * Prerendered public marketing pages therefore include the Advanced Consent
 * Mode v2 (`denied` by default, `ads_data_redaction: true`) `<head>` snippet
 * marked with `data-myntos-google-tag-init` and `data-myntos-google-tag`.
 * Whenever a request arrives with the `myntos_session` cookie or sensitive
 * query parameters, this Worker strips both `<script>` elements at the edge
 * with streaming `HTMLRewriter` before a single byte reaches the browser.
 *
 * Static assets (`/_astro/*`, icons, images, sitemaps, etc.) bypass this Worker
 * completely via negative `run_worker_first` rules in `wrangler.deploy.jsonc`.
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

const GOOGLE_TAG_SELECTOR = 'script[data-myntos-google-tag], script[data-myntos-google-tag-init]';
const SESSION_COOKIE_PATTERN = /(?:^|;\s*)myntos_session=/;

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

function applySecurityHeaders(headers: Headers, isHtml: boolean, stripped: boolean): void {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    if (!headers.has(name)) headers.set(name, value);
  }
  if (isHtml) {
    const vary = headers.get('Vary') ?? '';
    if (!/\bcookie\b/i.test(vary)) {
      headers.set('Vary', vary ? `${vary}, Cookie` : 'Cookie');
    }
    if (stripped) {
      headers.set('Cache-Control', 'private, no-store');
    } else if (!headers.has('Cache-Control')) {
      headers.set('Cache-Control', 'public, max-age=0, must-revalidate');
    }
  }
}

function stripGoogleTagFallback(html: string): string {
  return html
    .replace(/<script\b[^>]*\bdata-myntos-google-tag-init\b[^>]*>[\s\S]*?<\/script>/gi, '')
    .replace(/<script\b[^>]*\bdata-myntos-google-tag\b[^>]*>[\s\S]*?<\/script>/gi, '');
}

export async function handleRequest(request: Request, env: WorkerEnv): Promise<Response> {
  const assetResponse = await env.ASSETS.fetch(request);
  const contentType = assetResponse.headers.get('content-type') ?? '';
  const isHtml = contentType.toLowerCase().includes('text/html');
  const strip = isHtml && shouldStripGoogleTag(request);

  if (!strip || request.method === 'HEAD') {
    const out = new Response(assetResponse.body, assetResponse);
    applySecurityHeaders(out.headers, isHtml, strip);
    return out;
  }

  const Rewriter = (globalThis as { HTMLRewriter?: HTMLRewriterCtor }).HTMLRewriter;
  let transformed: Response;
  if (typeof Rewriter === 'function') {
    transformed = new Rewriter()
      .on(GOOGLE_TAG_SELECTOR, {
        element(el) {
          el.remove();
        },
      })
      .transform(assetResponse);
  } else {
    // Non-workerd fallback (Vitest / Node unit tests).
    const html = await assetResponse.text();
    transformed = new Response(stripGoogleTagFallback(html), assetResponse);
  }

  const out = new Response(transformed.body, transformed);
  out.headers.delete('content-length');
  out.headers.delete('etag');
  applySecurityHeaders(out.headers, true, true);
  return out;
}

export default {
  fetch: handleRequest,
};

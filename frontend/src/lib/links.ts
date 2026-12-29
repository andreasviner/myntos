/**
 * Reading a token out of a link Myntos mailed to somebody.
 *
 * The confirmation and reset links carry their token in the fragment
 * (`/nytt-passord/#token=…`) rather than the query string. A fragment never
 * leaves the browser: it is not in the frontend host's access log, not in a
 * Referer header, and not in anything a proxy records. A reset link is a
 * password for half an hour, so that matters.
 *
 * Kept here rather than in the pages so it is tested: a page that reads the
 * wrong half of the URL fails silently, with every link "invalid".
 */

import { el, setStatus, show } from './dom';
import { t } from './i18n';

/** The `token` in a `#token=…` fragment, or null when there is none. */
export function tokenFromFragment(hash: string): string | null {
  const fragment = hash.startsWith('#') ? hash.slice(1) : hash;
  const token = new URLSearchParams(fragment).get('token');
  return token === null || token.trim() === '' ? null : token.trim();
}

/**
 * Take the token off the address bar once it has been read.
 *
 * So it does not sit in the browser's history, or get copied along with the
 * URL by somebody sharing their screen to ask for help.
 */
export function forgetFragment(): void {
  try {
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
  } catch {
    // An address bar we may not rewrite is not a reason to stop: the token is
    // already read, and the page works either way.
  }
}

/** Switch an email-token auth page into its expired/invalid-link state. */
export function showDeadTokenLink(form: HTMLElement, status: HTMLElement): void {
  forgetFragment();
  el('#head-title').textContent = t('Lenken virker ikke lenger', 'This link no longer works');
  show(el('#head-lead'), false);
  show(el('#head-mascot'), false);
  show(form, false);
  setStatus(status, '');
  show(el('#dead'), true);
}

const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;
const ENCODED_SLASH_PREFIX_RE = /^\/(?:%2f|%5c)/i;
const ENCODED_UNSAFE_PATH_RE = /(?:%5c|%0[0-9a-f]|%1[0-9a-f]|%7f)/i;
// Fallback origin when running without `window.location.origin` (e.g. Vitest).
const FALLBACK_RELATIVE_ORIGIN = 'https://myntos.invalid';

function relativeBaseOrigin(): string {
  return typeof window !== 'undefined' &&
    window.location !== undefined &&
    typeof window.location.origin === 'string' &&
    /^https?:\/\//i.test(window.location.origin)
    ? window.location.origin
    : FALLBACK_RELATIVE_ORIGIN;
}

/**
 * Validate that an external link from the API uses `https://` with a host,
 * no backslashes, no control characters, and no embedded credentials,
 * returning the normalised URL or `null`.
 */
export function safeExternalHttpsUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed || CONTROL_CHARS_RE.test(trimmed) || trimmed.includes('\\')) return null;
  if (!/^https:\/\//i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:' || !parsed.hostname) return null;
    if (parsed.username !== '' || parsed.password !== '') return null;
    return parsed.href;
  } catch {
    return null;
  }
}

/**
 * Validate a site-relative internal path (`/…`), rejecting empty/non-string
 * values, leading/trailing whitespace, ASCII control characters, backslashes,
 * protocol-relative prefixes (`//`), encoded slash prefixes (`/%2f`, `/%5c`),
 * external schemes (`javascript:`, `https:`), and dot-segment tricks (like
 * `/a/..//evil.com` or `/.//evil.com`) that resolve to `//evil.com` on the same
 * origin before the browser navigates.
 *
 * Returns the normalized path+query+hash, or `null` when invalid.
 */
export function safeInternalPath(raw: unknown): string | null {
  if (typeof raw !== 'string' || raw.length === 0) return null;
  if (
    raw !== raw.trim() ||
    CONTROL_CHARS_RE.test(raw) ||
    raw.includes('\\') ||
    !raw.startsWith('/') ||
    raw.startsWith('//') ||
    ENCODED_SLASH_PREFIX_RE.test(raw)
  ) {
    return null;
  }

  let base: URL;
  let parsed: URL;
  try {
    base = new URL(relativeBaseOrigin());
    parsed = new URL(raw, base);
  } catch {
    return null;
  }
  if (
    parsed.origin !== base.origin ||
    !parsed.pathname.startsWith('/') ||
    parsed.pathname.startsWith('//') ||
    parsed.pathname.includes('\\') ||
    ENCODED_SLASH_PREFIX_RE.test(parsed.pathname) ||
    ENCODED_UNSAFE_PATH_RE.test(parsed.pathname)
  ) {
    return null;
  }
  const resolved = parsed.pathname + parsed.search + parsed.hash;
  if (!resolved.startsWith('/') || resolved.startsWith('//') || resolved.includes('\\')) {
    return null;
  }
  return resolved;
}

/**
 * Validate a relative redirect path (`?neste=`, internal links) so a crafted
 * link can never turn login or signup into an open redirect.
 *
 * Returns `fallback` when rejected.
 */
export function safeRedirectPath(raw: unknown, fallback = '/'): string {
  return safeInternalPath(raw) ?? fallback;
}

/**
 * Validate a backend-returned link that may be `https://`, `http://` (local
 * dev), or a safe site-relative `/...` path, rejecting `javascript:`, `data:`,
 * embedded credentials, control chars, backslashes, and protocol-relative or
 * dot-segment-collapsed origins.
 */
export function safePortalLinkUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed || CONTROL_CHARS_RE.test(trimmed) || trimmed.includes('\\')) return null;
  if (trimmed.startsWith('/')) {
    return safeInternalPath(trimmed);
  }
  if (!/^https?:\/\//i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;
    if (!parsed.hostname || parsed.username !== '' || parsed.password !== '') return null;
    return parsed.href;
  } catch {
    return null;
  }
}

/**
 * Serialize a value as JSON safe for embedding inside an inline HTML
 * `<script type="application/json">` or `<script type="application/ld+json">`
 * element. Escapes `<`, `>`, `&`, and Unicode line/paragraph separators so
 * embedded strings can never break out of `</script>`, `<!--`, `-->`, or
 * JavaScript parsers.
 */
export function safeJsonForScript(value: unknown): string {
  return JSON.stringify(value)
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e')
    .replace(/&/g, '\\u0026')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

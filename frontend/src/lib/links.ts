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

/**
 * Validate that an external link from the API uses ``https:`` with a host and
 * no embedded credentials, returning the normalised URL or ``null``.
 */
export function safeExternalHttpsUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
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
 * Validate a backend-returned site-relative internal path (`/…`), rejecting
 * protocol-relative URLs (`//…`), backslashes (`/\…`), ASCII control characters
 * (`/\t/…`), and external schemes (`javascript:`, `https:`). Returns the
 * normalized path+query+hash, or `null` when invalid.
 */
export function safeInternalPath(raw: string | null | undefined): string | null {
  if (typeof raw !== 'string' || !raw.startsWith('/')) return null;
  if (/[\u0000-\u001f\u007f\\]/.test(raw)) return null;
  const base = 'https://myntos.invalid';
  try {
    const parsed = new URL(raw, base);
    if (parsed.origin !== base) return null;
    return parsed.pathname + parsed.search + parsed.hash;
  } catch {
    return null;
  }
}

/**
 * Validate a backend-returned link that may be `https:`, `http:` (local dev),
 * or a safe site-relative `/...` path, rejecting `javascript:`, `data:`,
 * embedded credentials, control chars, and protocol-relative origins.
 */
export function safePortalLinkUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed || /[\u0000-\u001f\u007f]/.test(trimmed)) return null;
  if (trimmed.startsWith('/')) {
    if (trimmed.startsWith('//') || trimmed.startsWith('/\\')) return null;
    try {
      const base = 'https://myntos.invalid';
      const parsed = new URL(trimmed, base);
      if (parsed.origin !== base) return null;
      return parsed.pathname + parsed.search + parsed.hash;
    } catch {
      return null;
    }
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;
    if (!parsed.hostname || parsed.username !== '' || parsed.password !== '') return null;
    return parsed.href;
  } catch {
    return null;
  }
}

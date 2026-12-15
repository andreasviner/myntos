/**
 * Decides whether `/` should render the public front page even when signed in.
 *
 * `/` serves both the public front page (crawlers and signed-out visitors) and
 * the signed-in accounting overview («Oversikt»). Without an explicit opt-in,
 * signed-in users could not read the public front page of myntos.no without
 * signing out or opening another browser profile.
 *
 * Keeping the opt-in on `/` itself (`/?forside=1`, plus anchors that belong to
 * the public front page such as `/#kronel`) keeps one canonical homepage for
 * search engines, preserves the daily `/` -> «Oversikt» habit for signed-in
 * users, and keeps `html[data-auth="inn"]` intact so SEC-31 (no Google Ads tag
 * or consent banner for signed-in sessions) still holds without exception.
 */

export const PUBLIC_HOME_HREF = '/?forside=1';

const PUBLIC_HOME_HASHES = new Set(['#kronel']);
const DISABLED_VALUES = new Set(['0', 'false', 'nei']);

/**
 * True when the current URL on `/` explicitly asks for the public front page
 * rather than the signed-in overview.
 */
export function isPublicHomeRequest(pathname: string, search: string, hash = ''): boolean {
  const cleanPath = pathname === '' ? '/' : pathname;
  if (cleanPath !== '/') return false;

  const query = search.startsWith('?') ? search.slice(1) : search;
  if (query !== '') {
    const params = new URLSearchParams(query);
    if (params.has('forside')) {
      const value = (params.get('forside') ?? '').trim().toLowerCase();
      return !DISABLED_VALUES.has(value);
    }
  }

  const normalizedHash = hash.trim().toLowerCase();
  return PUBLIC_HOME_HASHES.has(normalizedHash);
}

/**
 * True when a `hashchange` on `/` while `data-home-view="public"` is active
 * should exit the public front page and return to the signed-in dashboard.
 *
 * Jumping to another in-page anchor (such as the `#innhold` skip link) must
 * keep the reader on the public front page rather than yanking them back into
 * the accounting overview; only clearing both query and hash (e.g. Back from
 * `/#kronel` to `/`) or an explicit `?forside=0`/`false`/`nei` opt-out exits.
 */
export function shouldExitPublicHomeOnHashChange(
  pathname: string,
  search: string,
  hash: string,
): boolean {
  if (isPublicHomeRequest(pathname, search, hash)) return false;

  const query = search.startsWith('?') ? search.slice(1) : search;
  if (query !== '') {
    const params = new URLSearchParams(query);
    if (params.has('forside')) {
      const value = (params.get('forside') ?? '').trim().toLowerCase();
      return DISABLED_VALUES.has(value);
    }
    return false;
  }

  return hash.trim() === '';
}

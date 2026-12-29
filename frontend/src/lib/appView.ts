/**
 * Chromeless mobile-app reading mode (`?app=1`) for legal pages.
 *
 * When the native mobile app opens Privacy Policy or Terms of Service inside an
 * in-app browser sheet, passing `?app=1` hides the website header, footer,
 * promotional banners, and non-legal navigation links (such as `/registrer/` or
 * `/priser/`), keeping only the legal document itself plus cross-links between
 * legal documents.
 */

export const APP_VIEW_LEGAL_PATHS: readonly string[] = [
  '/personvern/',
  '/vilkar/',
  '/databehandleravtale/',
  '/ansvar/',
];

export type AppViewLinkAction =
  | { kind: 'keep' }
  | { kind: 'legal'; href: string }
  | { kind: 'delink' };

/** Normalize a pathname to leading + single trailing slash form (e.g. `/personvern/`). */
export function normalizeAppViewPath(pathname: string): string {
  const trimmed = pathname.trim().toLowerCase();
  if (trimmed === '' || /^\/+$/.test(trimmed)) return '/';
  const stripped = trimmed.replace(/^\/+|\/+$/g, '');
  return `/${stripped}/`;
}

/** True when `?app=1` is present in the URL query string. */
export function isAppViewQuery(search: string): boolean {
  const query = search.startsWith('?') ? search.slice(1) : search;
  if (query === '') return false;
  return new URLSearchParams(query).get('app') === '1';
}

/** True when the current path + query should render in chromeless app legal mode. */
export function isAppLegalView(pathname: string, search: string): boolean {
  if (!isAppViewQuery(search)) return false;
  return APP_VIEW_LEGAL_PATHS.includes(normalizeAppViewPath(pathname));
}

function readOptionalThemeParam(search: string): 'light' | 'dark' | null {
  const query = search.startsWith('?') ? search.slice(1) : search;
  if (query === '') return null;
  const theme = new URLSearchParams(query).get('theme');
  return theme === 'light' || theme === 'dark' ? theme : null;
}

function readOptionalLangParam(search: string): 'nb' | 'en' | null {
  const query = search.startsWith('?') ? search.slice(1) : search;
  if (query === '') return null;
  const lang = new URLSearchParams(query).get('lang');
  return lang === 'nb' || lang === 'en' ? lang : null;
}

/**
 * Decide how a link inside a chromeless legal document should behave:
 * - Same-page `#anchor`, `mailto:`, and third-party reference links stay clickable.
 * - Links to sibling Myntos legal pages preserve `?app=1` (and optional `theme`).
 * - Links to non-legal internal Myntos pages (`/priser/`, `/planer/`, `/registrer/`,
 *   `/konto/`, etc.) are de-linked into plain text so the in-app legal sheet
 *   cannot navigate out into account registration or commercial pages.
 */
export function classifyAppViewLink(
  rawHref: string,
  options?: { currentOrigin?: string; currentSearch?: string },
): AppViewLinkAction {
  const href = rawHref.trim();
  if (href === '' || href.startsWith('#')) {
    return { kind: 'keep' };
  }
  const lower = href.toLowerCase();
  if (lower.startsWith('mailto:')) {
    return { kind: 'keep' };
  }

  const baseOrigin = options?.currentOrigin || 'https://myntos.no';
  let parsed: URL;
  try {
    parsed = new URL(href, baseOrigin);
  } catch {
    return { kind: 'delink' };
  }

  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') {
    return { kind: 'delink' };
  }

  const isSameSite =
    parsed.origin === baseOrigin ||
    parsed.hostname === 'myntos.no' ||
    parsed.hostname === 'www.myntos.no';
  if (!isSameSite) {
    return { kind: 'keep' };
  }

  const normalizedPath = normalizeAppViewPath(parsed.pathname);
  if (APP_VIEW_LEGAL_PATHS.includes(normalizedPath)) {
    const params = new URLSearchParams(parsed.search);
    params.set('app', '1');
    const theme = readOptionalThemeParam(options?.currentSearch ?? '');
    if (theme && !params.has('theme')) {
      params.set('theme', theme);
    }
    const lang = readOptionalLangParam(options?.currentSearch ?? '');
    if (lang && !params.has('lang')) {
      params.set('lang', lang);
    }
    return {
      kind: 'legal',
      href: `${normalizedPath}?${params.toString()}${parsed.hash}`,
    };
  }

  return { kind: 'delink' };
}

/**
 * Apply chromeless app-view behavior to the current legal document in the DOM.
 * Returns `true` when app legal view is active.
 */
export function initAppLegalView(): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false;
  const active = isAppLegalView(window.location.pathname, window.location.search);
  if (!active) return false;

  document.documentElement.dataset.appView = '1';

  const theme = readOptionalThemeParam(window.location.search);
  if (theme === 'dark') {
    document.documentElement.dataset.theme = 'dark';
    const tc = document.querySelector('meta[name="theme-color"]');
    if (tc !== null) tc.setAttribute('content', '#131416');
  } else if (theme === 'light') {
    delete document.documentElement.dataset.theme;
    const tc = document.querySelector('meta[name="theme-color"]');
    if (tc !== null) tc.setAttribute('content', '#ffffff');
  }

  const main = document.querySelector('main');
  if (!main) return true;

  for (const banner of main.querySelectorAll<HTMLElement>('.kronel-banner')) {
    banner.hidden = true;
  }

  const anchors = Array.from(main.querySelectorAll<HTMLAnchorElement>('a[href]'));
  for (const anchor of anchors) {
    const rawHref = anchor.getAttribute('href') ?? '';
    const action = classifyAppViewLink(rawHref, {
      currentOrigin: window.location.origin,
      currentSearch: window.location.search,
    });
    if (action.kind === 'legal') {
      anchor.setAttribute('href', action.href);
    } else if (action.kind === 'delink') {
      const span = document.createElement('span');
      span.className = 'app-view-delink';
      while (anchor.firstChild) {
        span.appendChild(anchor.firstChild);
      }
      anchor.replaceWith(span);
    }
  }

  return true;
}

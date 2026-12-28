/**
 * Session, company resolution, permission checks, and theme management for Timelister.
 */

import {
  ANSATT_BASE_URL,
  ApiError,
  MYNTOS_BASE_URL,
  api,
  clearPendingIdempotencyKeys,
  type Company,
  type Session,
} from './api';
import { setClientErrorReportingEnabled } from './clienterrors';
import { LANG_EVENT, syncLanguageFromSession, t, withLangParam } from './i18n';
import {
  hidePortalLogoutError,
  performPortalLogout,
  showPortalLogoutError,
} from './logout';
import {
  activeCompany,
  clearActiveCompany,
  companyChangedInOtherTab,
  forgetActiveCompanyName,
  setActiveCompany,
} from './tenant';

const THEME_KEY = 'myntos.theme';
const KI_HINT_KEY = 'myntos.features.ki';
const LOGO_CACHE_PREFIX = 'myntos.logo.';
const SAFE_LOGO_DATA_URL_RE = /^data:image\/(?:jpeg|png);base64,[A-Za-z0-9+/=]+$/;
const NEXT_BASE = 'https://myntos.invalid';
let portalLinksListener: (() => void) | null = null;
let storageListenerBound = false;

function readPortalLogoCache(companyId: number, version: string): string | null {
  try {
    const raw = window.sessionStorage.getItem(`${LOGO_CACHE_PREFIX}${companyId}`);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { v?: unknown; d?: unknown };
    if (parsed.v !== version || typeof parsed.d !== 'string') return null;
    return SAFE_LOGO_DATA_URL_RE.test(parsed.d) ? parsed.d : null;
  } catch {
    return null;
  }
}

function writePortalLogoCache(companyId: number, version: string, dataUrl: string): void {
  if (!SAFE_LOGO_DATA_URL_RE.test(dataUrl)) return;
  try {
    window.sessionStorage.setItem(
      `${LOGO_CACHE_PREFIX}${companyId}`,
      JSON.stringify({ v: version, d: dataUrl }),
    );
  } catch {
    // Ignore storage failures.
  }
}

function clearPortalLogoCache(): void {
  try {
    const keys: string[] = [];
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i);
      if (k !== null && k.startsWith(LOGO_CACHE_PREFIX)) keys.push(k);
    }
    for (const k of keys) window.sessionStorage.removeItem(k);
  } catch {
    // Ignore storage failures.
  }
}

/**
 * Scrub cached company selection, logo cache, error reporting toggle, and auth
 * state when signing out of the timesheet portal.
 */
export function clearPortalSessionState(options: { keepPendingInvite?: boolean } = {}): void {
  clearActiveCompany();
  clearPortalLogoCache();
  clearPendingIdempotencyKeys();
  setClientErrorReportingEnabled(false);
  try {
    const keys: string[] = [];
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i);
      if (k !== null && k.startsWith('myntos_hide_agent_invite_warning:')) keys.push(k);
    }
    for (const k of keys) window.localStorage.removeItem(k);
  } catch {
    // Ignore storage failures.
  }
  if (!options.keepPendingInvite) {
    try {
      window.sessionStorage.removeItem('myntos.pending-invite');
    } catch {
      // Ignore storage failures.
    }
  }
  if (typeof document !== 'undefined') {
    delete document.documentElement.dataset.auth;
  }
}

function paintPortalCompanyLogo(company: Company | null): void {
  const slot = document.getElementById('chrome-company-logo');
  if (!slot) return;
  const setImg = (dataUrl: string | null) => {
    if (dataUrl && SAFE_LOGO_DATA_URL_RE.test(dataUrl)) {
      const img = document.createElement('img');
      img.src = dataUrl;
      img.alt = '';
      img.decoding = 'async';
      slot.replaceChildren(img);
      slot.hidden = false;
    } else {
      slot.replaceChildren();
      slot.hidden = true;
    }
  };
  if (!company || !company.has_logo || !company.logo_version) {
    setImg(null);
    return;
  }
  const cached = readPortalLogoCache(company.id, company.logo_version);
  if (cached) {
    setImg(cached);
    return;
  }
  setImg(null);
  void api
    .getCompanyLogos([company.id])
    .then((res) => {
      const item = res.logos.find((entry) => entry.company_id === company.id);
      if (!item || !SAFE_LOGO_DATA_URL_RE.test(item.data_url)) return;
      writePortalLogoCache(item.company_id, item.logo_version, item.data_url);
      if (activeCompany()?.id === company.id) setImg(item.data_url);
    })
    .catch(() => undefined);
}

const REDIRECT_CONTROL_RE = /[\u0000-\u001f\u007f]/;
const ENCODED_SLASH_PREFIX_RE = /^\/(?:%2f|%5c)/i;

/**
 * Validate a relative `?neste=` redirect target or internal link path.
 *
 * Rejects control characters, whitespace padding, backslashes, protocol-relative
 * prefixes (`//`), encoded slash prefixes (`/%2f`, `/%5c`), and dot-segment
 * collapses (such as `/a/..//evil.example`) that otherwise resolve to `//host`
 * on the same origin and become open redirects when assigned to `location`.
 */
export function safeRedirectPath(raw: unknown, fallback = '/'): string {
  if (typeof raw !== 'string' || raw.length === 0) return fallback;
  if (
    raw !== raw.trim() ||
    REDIRECT_CONTROL_RE.test(raw) ||
    raw.includes('\\') ||
    !raw.startsWith('/') ||
    raw.startsWith('//') ||
    ENCODED_SLASH_PREFIX_RE.test(raw)
  ) {
    return fallback;
  }
  const baseOrigin =
    typeof window !== 'undefined' &&
    window.location !== undefined &&
    typeof window.location.origin === 'string' &&
    /^https?:\/\//i.test(window.location.origin)
      ? window.location.origin
      : NEXT_BASE;
  let base: URL;
  let parsed: URL;
  try {
    base = new URL(baseOrigin);
    parsed = new URL(raw, base);
  } catch {
    return fallback;
  }
  if (
    parsed.origin !== base.origin ||
    !parsed.pathname.startsWith('/') ||
    parsed.pathname.startsWith('//') ||
    parsed.pathname.includes('\\') ||
    ENCODED_SLASH_PREFIX_RE.test(parsed.pathname)
  ) {
    return fallback;
  }
  const resolved = parsed.pathname + parsed.search + parsed.hash;
  if (!resolved.startsWith('/') || resolved.startsWith('//') || resolved.includes('\\')) {
    return fallback;
  }
  return resolved;
}

/** Backwards-compatible alias for `safeRedirectPath`. */
export function safeNext(value: string | null | undefined, fallback = '/'): string {
  return safeRedirectPath(value, fallback);
}

/**
 * Validate a post-login `?neste=` redirect target and prevent redirecting back
 * onto `/logg-inn` (self-redirect loop).
 */
export function safeLoginContinuePath(value: unknown, fallback = '/'): string {
  const resolved = safeRedirectPath(value, fallback);
  return /^\/logg-inn(?:\/|$|\?|#)/i.test(resolved) ? fallback : resolved;
}

export function canInCompany(company: Company | null | undefined, perm: string): boolean {
  return Boolean(company && Array.isArray(company.permissions) && company.permissions.includes(perm));
}

export function isKiAvailable(session?: Session | null): boolean {
  if (session?.features !== undefined) return session.features.ki === true;
  if (typeof document !== 'undefined' && document.documentElement.dataset.ki === 'off') {
    return false;
  }
  try {
    if (window.sessionStorage.getItem(KI_HINT_KEY) === '0') return false;
  } catch {
    // Ignore storage errors.
  }
  return true;
}

function applyPortalFeatures(features?: Record<string, boolean>): boolean {
  if (features === undefined) return isKiAvailable();
  const available = features.ki === true;
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.ki = available ? 'on' : 'off';
  }
  try {
    window.sessionStorage.setItem(KI_HINT_KEY, available ? '1' : '0');
  } catch {
    // Ignore storage errors.
  }
  return available;
}

function syncThemeChrome(dark: boolean): void {
  const themeMeta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (themeMeta) themeMeta.content = dark ? '#131416' : '#ffffff';
  const btn = document.getElementById('btn-theme');
  if (btn) {
    const isEn = document.documentElement.dataset.lang === 'en';
    const label = isEn
      ? dark
        ? 'Switch to light theme'
        : 'Switch to dark theme'
      : `Bytt til ${dark ? 'lyst' : 'mørkt'} tema`;
    btn.setAttribute('aria-label', label);
    btn.title = label;
  }
}

export function initTheme(): void {
  try {
    const saved = window.localStorage.getItem(THEME_KEY);
    if (saved === 'dark') {
      document.documentElement.dataset.theme = 'dark';
    } else {
      delete document.documentElement.dataset.theme;
    }
  } catch {
    // Ignore storage access errors.
  }
  syncThemeChrome(document.documentElement.dataset.theme === 'dark');
  document.addEventListener(LANG_EVENT, () => {
    syncThemeChrome(document.documentElement.dataset.theme === 'dark');
  });
}

export function toggleTheme(): string {
  const dark = document.documentElement.dataset.theme !== 'dark';
  if (dark) {
    document.documentElement.dataset.theme = 'dark';
  } else {
    delete document.documentElement.dataset.theme;
  }
  const next = dark ? 'dark' : 'light';
  try {
    window.localStorage.setItem(THEME_KEY, next);
  } catch {
    // Ignore.
  }
  syncThemeChrome(dark);
  return next;
}

export interface PortalContext {
  session: Session;
  companies: Company[];
  company: Company | null;
}

const SESSION_RETRY_MAX_ELAPSED_MS = 4000;
const SESSION_RETRY_DELAY_MS = 1200;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

async function fetchPortalSession(): Promise<Session> {
  const startedAt = Date.now();
  try {
    return await api.me();
  } catch (err) {
    if (
      err instanceof ApiError &&
      err.isTransient &&
      Date.now() - startedAt < SESSION_RETRY_MAX_ELAPSED_MS
    ) {
      await sleep(SESSION_RETRY_DELAY_MS);
      return await api.me();
    }
    throw err;
  }
}

export async function requirePortalContext(): Promise<PortalContext | null> {
  let session: Session;
  try {
    session = await fetchPortalSession();
  } catch (err) {
    if (err instanceof ApiError && err.isUnauthenticated) {
      forgetActiveCompanyName();
      clearPortalLogoCache();
      clearPendingIdempotencyKeys();
      setClientErrorReportingEnabled(false);
      if (typeof document !== 'undefined') {
        delete document.documentElement.dataset.auth;
      }
      const next = `${window.location.pathname}${window.location.search}`;
      window.location.replace(`/logg-inn/?neste=${encodeURIComponent(next)}`);
      return null;
    }
    throw err;
  }

  const companies = await api.listCompanies();
  const saved = activeCompany();
  let chosen: Company | null = null;
  if (saved) {
    chosen = companies.find((c) => c.id === saved.id) ?? null;
  }
  if (!chosen && companies.length > 0) {
    chosen = companies[0];
  }
  if (chosen) {
    setActiveCompany(chosen);
    setClientErrorReportingEnabled(Boolean(chosen.data_sharing && chosen.data_sharing !== 'none'));
  } else {
    clearActiveCompany();
    setClientErrorReportingEnabled(false);
  }
  paintChrome({ session, companies, company: chosen });
  return { session, companies, company: chosen };
}

function paintChrome(ctx: PortalContext): void {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.auth = 'inn';
  }
  applyPortalFeatures(ctx.session.features);
  syncLanguageFromSession(ctx.session.user.preferred_language);

  const userEl = document.getElementById('chrome-user');
  if (userEl) userEl.textContent = ctx.session.user.full_name || ctx.session.user.email;

  const isTestCo = (c: Company | null | undefined): boolean =>
    Boolean(c && (c.is_test === true || /^999\d{6}$/.test((c.orgnr ?? '').replace(/\s+/g, ''))));

  const picker = document.getElementById('chrome-company-select') as HTMLSelectElement | null;
  const single = document.getElementById('chrome-company-name');
  if (picker && single) {
    if (ctx.companies.length > 1) {
      picker.replaceChildren();
      for (const c of ctx.companies) {
        const opt = document.createElement('option');
        opt.value = String(c.id);
        opt.textContent = isTestCo(c) ? `${c.name} (${t('Testforetak', 'Test company')})` : c.name;
        if (ctx.company && c.id === ctx.company.id) opt.selected = true;
        picker.appendChild(opt);
      }
      picker.hidden = false;
      single.hidden = true;
      picker.onchange = () => {
        const next = ctx.companies.find((c) => c.id === Number(picker.value));
        if (next) {
          setActiveCompany(next);
          window.location.reload();
        }
      };
    } else if (ctx.company) {
      single.textContent = ctx.company.name;
      single.hidden = false;
      picker.hidden = true;
    }
    const existingBadge = document.getElementById('chrome-company-test');
    if (isTestCo(ctx.company)) {
      const badge = existingBadge ?? document.createElement('span');
      badge.id = 'chrome-company-test';
      badge.className = 'company-test-badge';
      badge.textContent = t('Testforetak', 'Test company');
      if (!existingBadge) {
        if (userEl) userEl.insertAdjacentElement('beforebegin', badge);
        else picker.insertAdjacentElement('afterend', badge);
      }
    } else if (existingBadge) {
      existingBadge.remove();
    }
  }
  paintPortalCompanyLogo(ctx.company);

  const mgrNav = document.getElementById('nav-godkjenning');
  if (mgrNav) {
    const canManage =
      canInCompany(ctx.company, 'ledger:close') || canInCompany(ctx.company, 'member:manage');
    mgrNav.hidden = !canManage;
  }

  const booksLink = document.getElementById('link-regnskap') as HTMLAnchorElement | null;
  if (booksLink) {
    booksLink.hidden = !canInCompany(ctx.company, 'ledger:read');
  }

  const ansattLink = document.getElementById('link-ansatt') as HTMLAnchorElement | null;

  const updatePortalLinks = () => {
    if (booksLink) {
      booksLink.href = withLangParam(`${MYNTOS_BASE_URL}/`);
    }
    if (ansattLink) {
      ansattLink.href = withLangParam(`${ANSATT_BASE_URL}/`);
    }
  };
  updatePortalLinks();
  if (portalLinksListener !== null) {
    document.removeEventListener(LANG_EVENT, portalLinksListener);
  }
  portalLinksListener = updatePortalLinks;
  document.addEventListener(LANG_EVENT, portalLinksListener);

  const logoutBtn = document.getElementById('btn-logout') as HTMLButtonElement | null;
  if (logoutBtn) {
    const runLogout = async () => {
      logoutBtn.disabled = true;
      hidePortalLogoutError();
      const res = await performPortalLogout();
      if (!res.ok) {
        logoutBtn.disabled = false;
        showPortalLogoutError(res.message, () => {
          void runLogout();
        });
        return;
      }
      clearPortalSessionState();
      window.location.replace('/logg-inn/');
    };
    logoutBtn.onclick = () => {
      void runLogout();
    };
  }

  // Watch for company switches in other tabs (consistency wall).
  if (!storageListenerBound) {
    storageListenerBound = true;
    window.addEventListener('storage', () => {
      const banner = document.getElementById('other-tab-banner');
      if (banner && companyChangedInOtherTab()) {
        banner.hidden = false;
      }
    });
  }
}

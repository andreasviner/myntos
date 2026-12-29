/**
 * Shared session, company resolution, permission checks, redirect validation,
 * and chrome/theme management for Myntos standalone portals
 * (`ansatt.myntos.no` and `timelister.myntos.no`).
 */

import { ApiError, type PortalTranslate } from './api_core';
import type { PortalLogoutResult } from './logout';
import type { TenantStore } from './tenant';

const THEME_KEY = 'myntos.theme';
const KI_HINT_KEY = 'myntos.features.ki';
const LOGO_CACHE_PREFIX = 'myntos.logo.';
const AGENT_INVITE_WARNING_PREFIX = 'myntos_hide_agent_invite_warning:';
const SAFE_LOGO_DATA_URL_RE = /^data:image\/(?:jpeg|png);base64,[A-Za-z0-9+/=]+$/;
const NEXT_BASE = 'https://myntos.invalid';
const REDIRECT_CONTROL_RE = /[\u0000-\u001f\u007f]/;
const ENCODED_SLASH_PREFIX_RE = /^\/(?:%2f|%5c)/i;
const SESSION_RETRY_MAX_ELAPSED_MS = 4000;
const SESSION_RETRY_DELAY_MS = 1200;

export interface PortalSessionUser {
  full_name: string;
  email: string;
  preferred_language?: string;
}

export interface PortalSessionData {
  user: PortalSessionUser;
  features?: Record<string, boolean>;
}

export interface PortalSessionCompany {
  id: number;
  name: string;
  orgnr: string | null;
  verified: boolean;
  is_test?: boolean;
  data_sharing?: string;
  has_logo?: boolean;
  logo_version?: string | null;
  permissions: string[];
}

export interface PortalCompanyLogosResponse {
  logos: {
    company_id: number;
    logo_version: string;
    data_url: string;
  }[];
}

export interface PortalContext<
  TCompany extends PortalSessionCompany = PortalSessionCompany,
  TSession extends PortalSessionData = PortalSessionData,
> {
  session: TSession;
  companies: TCompany[];
  company: TCompany | null;
}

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

function clearAgentInviteWarningHints(): void {
  try {
    const keys: string[] = [];
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i);
      if (k !== null && k.startsWith(AGENT_INVITE_WARNING_PREFIX)) keys.push(k);
    }
    for (const k of keys) window.localStorage.removeItem(k);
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

export function canInCompany(
  company: Pick<PortalSessionCompany, 'permissions'> | null | undefined,
  perm: string,
): boolean {
  return Boolean(company && Array.isArray(company.permissions) && company.permissions.includes(perm));
}

export function isKiAvailable(session?: Pick<PortalSessionData, 'features'> | null): boolean {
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

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

export interface PortalSessionDeps<
  TCompany extends PortalSessionCompany,
  TSession extends PortalSessionData,
> {
  preferredPermission: string;
  myntosBaseUrl: string;
  langEvent: string;
  t: PortalTranslate;
  withLangParam: (url: string) => string;
  syncLanguageFromSession: (preferred?: string | null) => void;
  api: {
    me: () => Promise<TSession>;
    listCompanies: () => Promise<TCompany[]>;
    getCompanyLogos: (companyIds: number[]) => Promise<PortalCompanyLogosResponse>;
  };
  tenant: TenantStore<TCompany>;
  clearPendingIdempotencyKeys: () => void;
  setClientErrorReportingEnabled: (enabled: boolean) => void;
  logout: {
    hidePortalLogoutError: () => void;
    performPortalLogout: () => Promise<PortalLogoutResult>;
    showPortalLogoutError: (message: string, onRetry?: () => void) => void;
  };
  /** Optional portal-specific chrome setup returning a callback to refresh links on language change. */
  paintExtraChrome?: (ctx: PortalContext<TCompany, TSession>) => (() => void) | void;
}

export function createPortalSession<
  TCompany extends PortalSessionCompany,
  TSession extends PortalSessionData,
>(deps: PortalSessionDeps<TCompany, TSession>) {
  const {
    preferredPermission,
    myntosBaseUrl,
    langEvent,
    t,
    withLangParam,
    syncLanguageFromSession,
    api,
    tenant,
    clearPendingIdempotencyKeys,
    setClientErrorReportingEnabled,
    logout,
    paintExtraChrome,
  } = deps;

  let portalLinksListener: (() => void) | null = null;
  let themeLangListenerBound = false;
  let storageListenerBound = false;

  function clearPortalSessionState(options: { keepPendingInvite?: boolean } = {}): void {
    tenant.clearActiveCompany();
    clearPortalLogoCache();
    clearAgentInviteWarningHints();
    clearPendingIdempotencyKeys();
    setClientErrorReportingEnabled(false);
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

  function paintPortalCompanyLogo(company: TCompany | null): void {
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
        if (tenant.activeCompany()?.id === company.id) setImg(item.data_url);
      })
      .catch(() => undefined);
  }

  function initTheme(): void {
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
    if (!themeLangListenerBound) {
      themeLangListenerBound = true;
      document.addEventListener(langEvent, () => {
        syncThemeChrome(document.documentElement.dataset.theme === 'dark');
      });
    }
  }

  function toggleTheme(): string {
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
      // Ignore storage errors.
    }
    syncThemeChrome(dark);
    return next;
  }

  async function fetchPortalSession(): Promise<TSession> {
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

  function myntosReturnUrl(company: TCompany | null | undefined): string {
    if (canInCompany(company, 'ledger:read')) {
      return withLangParam(`${myntosBaseUrl}/`);
    }
    if (canInCompany(company, 'invoices:read')) {
      return withLangParam(`${myntosBaseUrl}/faktura/`);
    }
    if (canInCompany(company, 'quotes:read')) {
      return withLangParam(`${myntosBaseUrl}/tilbud/`);
    }
    return withLangParam(`${myntosBaseUrl}/`);
  }

  function showNoPortalAccess(company: TCompany | null | undefined): void {
    const card = document.getElementById('no-portal-access');
    if (card) card.hidden = false;
    const link = document.getElementById('no-portal-access-link') as HTMLAnchorElement | null;
    if (link) link.href = myntosReturnUrl(company);
  }

  function paintChrome(ctx: PortalContext<TCompany, TSession>): void {
    if (typeof document !== 'undefined') {
      document.documentElement.dataset.auth = 'inn';
    }
    applyPortalFeatures(ctx.session.features);
    syncLanguageFromSession(ctx.session.user.preferred_language);

    const userEl = document.getElementById('chrome-user');
    if (userEl) userEl.textContent = ctx.session.user.full_name || ctx.session.user.email;

    const isTestCo = (c: TCompany | null | undefined): boolean =>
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
            tenant.setActiveCompany(next);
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

    const allowKi = isKiAvailable(ctx.session) && canInCompany(ctx.company, 'employee:ki');
    document.querySelectorAll<HTMLElement>('[data-ki-only]').forEach((el) => {
      el.hidden = !allowKi;
    });

    const booksLink = document.getElementById('link-regnskap') as HTMLAnchorElement | null;
    if (booksLink) {
      booksLink.hidden = !canInCompany(ctx.company, 'ledger:read');
    }

    const updateExtraLinks = paintExtraChrome?.(ctx);

    const updatePortalLinks = () => {
      const mainOrigin = myntosBaseUrl.replace(/\/+$/, '');
      if (mainOrigin) {
        const footerHome = document.getElementById('portal-footer-home') as HTMLAnchorElement | null;
        if (footerHome) {
          footerHome.href = withLangParam(`${mainOrigin}/?forside=1`);
          try {
            footerHome.textContent = new URL(mainOrigin).host;
          } catch {
            // Keep default label
          }
        }
        const footerPrivacy = document.getElementById(
          'portal-footer-privacy',
        ) as HTMLAnchorElement | null;
        if (footerPrivacy) {
          footerPrivacy.href = withLangParam(`${mainOrigin}/personvern/`);
        }
      }
      if (booksLink) {
        booksLink.href = withLangParam(`${myntosBaseUrl}/`);
        booksLink.hidden = !canInCompany(ctx.company, 'ledger:read');
      }
      const noAccessLink = document.getElementById('no-portal-access-link') as HTMLAnchorElement | null;
      if (noAccessLink) {
        noAccessLink.href = myntosReturnUrl(ctx.company);
      }
      const testBadge = document.getElementById('chrome-company-test');
      if (testBadge) {
        testBadge.textContent = t('Testforetak', 'Test company');
      }
      if (picker && !picker.hidden && ctx.companies.length > 1) {
        for (const opt of Array.from(picker.options)) {
          const match = ctx.companies.find((c) => String(c.id) === opt.value);
          if (match) {
            opt.textContent = isTestCo(match)
              ? `${match.name} (${t('Testforetak', 'Test company')})`
              : match.name;
          }
        }
      }
      updateExtraLinks?.();
    };
    updatePortalLinks();
    if (portalLinksListener !== null) {
      document.removeEventListener(langEvent, portalLinksListener);
    }
    portalLinksListener = updatePortalLinks;
    document.addEventListener(langEvent, portalLinksListener);

    const logoutBtn = document.getElementById('btn-logout') as HTMLButtonElement | null;
    if (logoutBtn) {
      const runLogout = async () => {
        logoutBtn.disabled = true;
        logout.hidePortalLogoutError();
        const res = await logout.performPortalLogout();
        if (!res.ok) {
          logoutBtn.disabled = false;
          logout.showPortalLogoutError(res.message, () => {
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

    if (!storageListenerBound) {
      storageListenerBound = true;
      window.addEventListener('storage', () => {
        const banner = document.getElementById('other-tab-banner');
        if (banner && tenant.companyChangedInOtherTab()) {
          banner.hidden = false;
        }
      });
    }
  }

  function handleUnauthenticated(): null {
    tenant.forgetActiveCompanyName();
    clearPortalLogoCache();
    clearAgentInviteWarningHints();
    clearPendingIdempotencyKeys();
    setClientErrorReportingEnabled(false);
    if (typeof document !== 'undefined') {
      delete document.documentElement.dataset.auth;
    }
    const next = safeLoginContinuePath(`${window.location.pathname}${window.location.search}`);
    window.location.replace(`/logg-inn/?neste=${encodeURIComponent(next)}`);
    return null;
  }

  async function requirePortalContext(): Promise<PortalContext<TCompany, TSession> | null> {
    let session: TSession;
    try {
      session = await fetchPortalSession();
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthenticated) {
        return handleUnauthenticated();
      }
      throw err;
    }

    let companies: TCompany[];
    try {
      companies = await api.listCompanies();
    } catch (err) {
      if (err instanceof ApiError && err.isUnauthenticated) {
        return handleUnauthenticated();
      }
      throw err;
    }
    const saved = tenant.activeCompany();
    let chosen: TCompany | null = null;
    if (saved) {
      chosen = companies.find((c) => c.id === saved.id) ?? null;
    }
    if (!chosen && companies.length > 0) {
      chosen = companies.find((c) => canInCompany(c, preferredPermission)) ?? companies[0];
    }
    if (chosen) {
      tenant.setActiveCompany(chosen);
      setClientErrorReportingEnabled(Boolean(chosen.data_sharing && chosen.data_sharing !== 'none'));
    } else {
      tenant.clearActiveCompany();
      setClientErrorReportingEnabled(false);
    }

    paintChrome({ session, companies, company: chosen });
    return { session, companies, company: chosen };
  }

  return {
    clearPortalSessionState,
    initTheme,
    toggleTheme,
    requirePortalContext,
    myntosReturnUrl,
    showNoPortalAccess,
  };
}

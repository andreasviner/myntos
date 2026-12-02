/**
 * Session, company resolution, permission checks, and theme management for Timelister.
 */

import { ANSATT_BASE_URL, ApiError, MYNTOS_BASE_URL, api, type Company, type Session } from './api';
import { setClientErrorReportingEnabled } from './clienterrors';
import { LANG_EVENT, syncLanguageFromSession, withLangParam } from './i18n';
import {
  activeCompany,
  clearActiveCompany,
  companyChangedInOtherTab,
  forgetActiveCompanyName,
  setActiveCompany,
} from './tenant';

const THEME_KEY = 'myntos.theme';
const NEXT_BASE = 'https://myntos.invalid';
let portalLinksListener: (() => void) | null = null;
let storageListenerBound = false;

/**
 * Validate a relative `?neste=` redirect target or internal link path.
 *
 * Uses the URL parser rather than string prefixes because browsers normalize
 * backslashes and strip ASCII control characters, turning `/\evil.example` or
 * `/\t/evil.example` into cross-origin navigations.
 */
export function safeNext(value: string | null | undefined, fallback = '/'): string {
  if (!value || !value.startsWith('/')) return fallback;
  let url: URL;
  try {
    url = new URL(value, NEXT_BASE);
  } catch {
    return fallback;
  }
  if (url.origin !== NEXT_BASE) return fallback;
  return url.pathname + url.search + url.hash;
}

export function canInCompany(company: Company | null | undefined, perm: string): boolean {
  return Boolean(company && Array.isArray(company.permissions) && company.permissions.includes(perm));
}

export function initTheme(): void {
  try {
    const saved = window.localStorage.getItem(THEME_KEY);
    if (saved === 'dark' || saved === 'light') {
      document.documentElement.dataset.theme = saved;
    }
  } catch {
    // Ignore storage access errors.
  }
}

export function toggleTheme(): string {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  try {
    window.localStorage.setItem(THEME_KEY, next);
  } catch {
    // Ignore.
  }
  return next;
}

export interface PortalContext {
  session: Session;
  companies: Company[];
  company: Company | null;
}

export async function requirePortalContext(): Promise<PortalContext | null> {
  let session: Session;
  try {
    session = await api.me();
  } catch (err) {
    forgetActiveCompanyName();
    if (typeof document !== 'undefined') {
      delete document.documentElement.dataset.auth;
    }
    if (err instanceof ApiError && err.isUnauthenticated) {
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

export function paintChrome(ctx: PortalContext): void {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.auth = 'inn';
  }
  syncLanguageFromSession(ctx.session.user.preferred_language);

  const userEl = document.getElementById('chrome-user');
  if (userEl) userEl.textContent = ctx.session.user.full_name || ctx.session.user.email;

  const picker = document.getElementById('chrome-company-select') as HTMLSelectElement | null;
  const single = document.getElementById('chrome-company-name');
  if (picker && single) {
    if (ctx.companies.length > 1) {
      picker.innerHTML = '';
      for (const c of ctx.companies) {
        const opt = document.createElement('option');
        opt.value = String(c.id);
        opt.textContent = c.name;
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
  }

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

  const logoutBtn = document.getElementById('btn-logout');
  if (logoutBtn) {
    logoutBtn.onclick = async () => {
      try {
        await api.logout();
      } finally {
        clearActiveCompany();
        setClientErrorReportingEnabled(false);
        delete document.documentElement.dataset.auth;
        try {
          window.sessionStorage.removeItem('myntos.pending-invite');
        } catch {
          // Ignore storage failures.
        }
        window.location.replace('/logg-inn/');
      }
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

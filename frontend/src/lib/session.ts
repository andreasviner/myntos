/**
 * Client-side session state and the page chrome that depends on it.
 *
 * The site is prerendered, so the server that hands out the HTML has no idea
 * who is asking. The signed-out page is therefore what ships in the file, which is good
 * for search engines and correct when JavaScript never runs. The signed-in
 * view is revealed here.
 *
 * To avoid a flash of the wrong page for a returning user, a **hint** is kept in
 * `localStorage` and read by an inline script in the document head, before the
 * first paint. The hint is not a credential and grants nothing: the real answer
 * comes from `/auth/me` a moment later and overrules it either way. The session
 * itself lives in an httpOnly cookie no script can touch.
 */

import {
  ApiError,
  clearPendingIdempotencyKeys,
  getSession,
  type Company,
  type Session,
  type User,
} from './api';
import { hydrateSignedInChrome } from './chrome';
import { reportUnexpectedError, setClientErrorReportingEnabled } from './clienterrors';
import { safeLocalStorage as storage, safeSessionStorage } from './storage';
import { clearCompanyLogoCache, renderCompanyAvatar } from './companylogo';
import { applyFeatures, loadFeatures } from './features';
import { syncLanguageFromSession, t } from './i18n';
import { safeRedirectPath } from './links';
import { runLogoutFlow } from './logout';
import {
  activeCompany,
  activeCompanyMovedElsewhere,
  clearActiveCompany,
  forgetActiveCompanyName,
  setActiveCompany as writeActiveCompany,
} from './tenant';

const HINT_KEY = 'myntos.signed-in';
const CHROME_KEY = 'myntos.chrome';

/** Fired on `document` once the session is known. */
export const SESSION_EVENT = 'myntos:session';

export type AuthState = 'inn' | 'ut';

export type SessionStatus = 'pending' | 'authenticated' | 'unauthenticated' | 'unreachable';

/**
 * A fast gateway/restart failure (such as a 1-3 s deploy restart returning 502)
 * finishes almost immediately and is worth one short retry before disturbing
 * the user. A full TCP timeout (~20 s) has already waited long enough.
 */
const SESSION_RETRY_MAX_ELAPSED_MS = 4000;
const SESSION_RETRY_DELAY_MS = 1200;

export function rememberAuth(state: AuthState): void {
  const store = storage();
  if (store === null) return;
  try {
    if (state === 'inn') store.setItem(HINT_KEY, '1');
    else store.removeItem(HINT_KEY);
  } catch {
    // Locked-down or full storage must not break sign-in or sign-out.
  }
}

export function setAuthState(state: AuthState): void {
  document.documentElement.dataset.auth = state;
}

/**
 * Whether this browser was signed in last time it looked.
 *
 * The same hint the inline script in the head reads, exposed so a page can
 * start a request it is *probably* allowed to make instead of waiting for
 * /auth/me to confirm it. Never a permission: a wrong answer here costs one 401
 * and no more, because the API decides.
 */
export function signedInHint(): boolean {
  try {
    return storage()?.getItem(HINT_KEY) === '1';
  } catch {
    return false;
  }
}

let pending: Promise<Session | null> | null = null;
let lastSession: Session | null = null;
let lastStatus: SessionStatus = 'pending';
let sessionGeneration = 0;
let retryingConnection = false;
let unreachableListenersBound = false;
let foreignSwitchBound = false;
const sessionClearHooks = new Set<() => void>();

/**
 * Register a module-level cache reset to run on `clearClientSessionState()`
 * without introducing circular imports back into `session.ts`.
 */
export function registerSessionClearHook(hook: () => void): void {
  sessionClearHooks.add(hook);
}

/** Outcome of the latest `/auth/me` check on this page load. */
export function sessionStatus(): SessionStatus {
  return lastStatus;
}

/** True when `/auth/me` failed transiently (network/timeout/5xx) rather than returning 401. */
export function isSessionUnreachable(): boolean {
  return lastStatus === 'unreachable';
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

async function fetchSession(): Promise<Session | null> {
  const gen = ++sessionGeneration;
  lastStatus = 'pending';
  const startedAt = Date.now();
  try {
    const session = await getSession();
    if (gen !== sessionGeneration) return lastSession;
    lastSession = session;
    lastStatus = 'authenticated';
    if (session.features !== undefined) applyFeatures(session.features);
    return session;
  } catch (error) {
    if (gen !== sessionGeneration) return lastSession;
    // 401 is the ordinary answer for a visitor or an expired cookie, not a failure.
    if (error instanceof ApiError && error.isUnauthenticated) {
      lastSession = null;
      lastStatus = 'unauthenticated';
      return null;
    }

    // Absorb brief deploy restarts (fast 502/503 or connection reset) with one
    // short retry before surfacing the connection-unavailable notice.
    if (
      error instanceof ApiError &&
      error.isTransient &&
      Date.now() - startedAt < SESSION_RETRY_MAX_ELAPSED_MS
    ) {
      await sleep(SESSION_RETRY_DELAY_MS);
      if (gen !== sessionGeneration) return lastSession;
      try {
        const session = await getSession();
        if (gen !== sessionGeneration) return lastSession;
        lastSession = session;
        lastStatus = 'authenticated';
        if (session.features !== undefined) applyFeatures(session.features);
        return session;
      } catch (retryError) {
        if (gen !== sessionGeneration) return lastSession;
        if (retryError instanceof ApiError && retryError.isUnauthenticated) {
          lastSession = null;
          lastStatus = 'unauthenticated';
          return null;
        }
        reportUnexpectedError(retryError);
        lastStatus = 'unreachable';
        return null;
      }
    }

    reportUnexpectedError(error);
    lastStatus = 'unreachable';
    return null;
  }
}

/**
 * Reveal the shared connection-unavailable banner in `BaseLayout`.
 *
 * When `hideLoading` is set, also hides initial `.loading-box` placeholders
 * inside `main.page` so authenticated pages that exited early before hiding
 * their loader do not spin forever beneath the banner.
 */
export function showSessionUnreachableNotice(options: { hideLoading?: boolean } = {}): void {
  if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
  const notice = document.querySelector<HTMLElement>('[data-session-unreachable]');
  if (notice !== null) {
    notice.hidden = false;
  }
  if (options.hideLoading) {
    const main = document.querySelector<HTMLElement>('main.page');
    if (main !== null) {
      for (const loader of main.querySelectorAll<HTMLElement>('.loading-box')) {
        loader.hidden = true;
      }
    }
  }
}

function hideSessionUnreachableNotice(): void {
  if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
  const notice = document.querySelector<HTMLElement>('[data-session-unreachable]');
  if (notice !== null) notice.hidden = true;
}

/**
 * Probe `/auth/me` once and reload as soon as the API answers again (200 or
 * 401). Keeps the current page in place without a jarring reload if the API is
 * still unreachable.
 */
export async function retrySessionConnection(): Promise<boolean> {
  if (retryingConnection) return false;
  retryingConnection = true;

  const notice =
    typeof document !== 'undefined' && typeof document.querySelector === 'function'
      ? document.querySelector<HTMLElement>('[data-session-unreachable]')
      : null;
  const button = notice?.querySelector<HTMLButtonElement>('[data-session-retry]') ?? null;
  const detail = notice?.querySelector<HTMLElement>('[data-session-unreachable-detail]') ?? null;

  if (button !== null) {
    button.disabled = true;
    button.textContent = t('Prøver igjen …', 'Retrying …');
  }

  try {
    await getSession();
    window.location.reload();
    return true;
  } catch (error) {
    if (error instanceof ApiError && error.isUnauthenticated) {
      // The API is back and confirmed the session really did expire.
      window.location.reload();
      return true;
    }
    if (detail !== null) {
      detail.textContent = t(
        'Fortsatt ingen kontakt med serveren. Prøv igjen om et øyeblikk.',
        'Still unable to reach the server. Please try again in a moment.',
      );
    }
    if (button !== null) {
      button.disabled = false;
      button.textContent = t('Prøv igjen', 'Try again');
    }
    return false;
  } finally {
    retryingConnection = false;
  }
}

/**
 * The current session, fetched once per page load.
 *
 * Every page shares this promise, so a page with three widgets still makes one
 * request.
 */
export function loadSession(force = false): Promise<Session | null> {
  if (pending === null || force) pending = fetchSession();
  return pending;
}

/** Update an in-memory user preference on the cached session after a successful save. */
export function patchCachedSessionUser(
  patch: Partial<
    Pick<
      User,
      | 'hide_agent_invite_warning'
      | 'hide_psd2_payment_fee_confirm'
      | 'mottak_direct_account'
      | 'favorite_nav_paths'
    >
  >,
): void {
  if (lastSession !== null) {
    lastSession = {
      ...lastSession,
      user: { ...lastSession.user, ...patch },
    };
    pending = Promise.resolve(lastSession);
  }
}

/** Reveal the right half of the page and fill in the header. */
export function applyChrome(session: Session | null): void {
  if (session === null && lastStatus === 'unreachable') {
    // Do not wipe the signed-in hint, chrome hint, or company name when the API
    // could not be reached: the httpOnly session cookie was never rejected, and
    // flipping to `data-auth="ut"` would look like a forced sign-out. Keep the
    // current shell and show a calm retry notice when this browser was signed
    // in.
    if (signedInHint()) {
      setAuthState('inn');
      showSessionUnreachableNotice();
    }
    return;
  }

  hideSessionUnreachableNotice();
  if (session !== null) {
    // Public pages keep signed-in header controls inside `<template>` so search
    // crawlers never see `noindex` app links; unwrap them before filling slots
    // or dispatching SESSION_EVENT to `bootstrapHeaderCompany`.
    if (hydrateSignedInChrome()) {
      bindSignOutButtons();
    }
  }
  setAuthState(session === null ? 'ut' : 'inn');
  rememberAuth(session === null ? 'ut' : 'inn');

  if (session === null) {
    void loadFeatures();
    // Nothing to remember about a header nobody is looking at, and a stale hint
    // would paint the previous account's person and company on the next visit.
    // The company's *id* is kept (see `forgetActiveCompanyName`): a regnskapsfører
    // whose cookie expired returns to the same client after signing back in.
    resetTransientSessionHints();
    forgetChrome();
    forgetActiveCompanyName();
    clearCompanyLogoCache();
    showCompanyName('');
    for (const node of document.querySelectorAll<HTMLElement>('[data-session-name]')) {
      node.textContent = '';
    }
  } else {
    if (session.features !== undefined) {
      applyFeatures(session.features);
    } else {
      void loadFeatures();
    }
    syncLanguageFromSession(session.user.preferred_language);
    for (const node of document.querySelectorAll<HTMLElement>('[data-session-name]')) {
      node.textContent = session.user.full_name || session.user.email;
    }
    // The header is company-first: the business is what the books are about,
    // and the person is who happens to be logged into them. The company takes a
    // second request, so something has to stand in the slot meanwhile.
    //
    // The stored choice is that stand-in, and it has already been painted by
    // the inline script in the head. Nothing to do here but leave it alone:
    // `currentCompany` confirms or corrects it the moment /companies answers,
    // and whatever is written there arrived with its own id (`lib/tenant.ts`),
    // so it cannot be another company's name.
    //
    // An account with no books has no company to name, so the slot is emptied
    // rather than filled with something else. It used to be filled with the
    // account's own name, which is exactly the habit this application had to
    // break: an account is routinely called after one of its companies, and a
    // name like that in the company slot is indistinguishable from the wrong
    // company being on screen. The header shows the person instead.
    //
    // Emptied and not left alone, because the pre-paint may have written a name
    // from a stored choice that no longer exists.
    if (activeCompany() === null) showCompanyName('');
  }
  document.documentElement.dataset.sessionReady = 'true';
  document.dispatchEvent(new CustomEvent<Session | null>(SESSION_EVENT, { detail: session }));
}

/**
 * Whether an organisation number belongs to the synthetic test/sandbox range
 * (`999xxxxxx`, never a real Brønnøysund entity).
 */
export function isSandboxOrgnr(orgnr: string | null | undefined): boolean {
  return /^999\d{6}$/.test((orgnr ?? '').replace(/\s+/g, ''));
}

/** Whether a company is a practice test company (`is_test` or synthetic `999xxxxxx`). */
export function isTestCompany(
  company: Pick<Company, 'is_test' | 'orgnr'> | null | undefined,
): boolean {
  return company?.is_test === true || isSandboxOrgnr(company?.orgnr);
}

function bindSignOutButtons(): void {
  for (const signOutButton of document.querySelectorAll<HTMLButtonElement>(
    '[data-sign-out], [data-logout]',
  )) {
    if (signOutButton.dataset.signOutBound === 'true') continue;
    signOutButton.dataset.signOutBound = 'true';
    signOutButton.addEventListener('click', () => {
      signOutButton.disabled = true;
      void signOut().then((ok) => {
        if (!ok) signOutButton.disabled = false;
      });
    });
  }
}

/** Wire up the shared header. Called once from the layout on every page. */
export function bootstrapChrome(): void {
  bindSignOutButtons();
  watchForForeignSwitch();
  watchSessionUnreachable();
  void loadSession()
    .then(applyChrome)
    .catch((error: unknown) => reportUnexpectedError(error));
}

function watchSessionUnreachable(): void {
  if (unreachableListenersBound) return;
  const notice = document.querySelector<HTMLElement>('[data-session-unreachable]');
  if (notice === null) return;
  unreachableListenersBound = true;
  notice.querySelector<HTMLButtonElement>('[data-session-retry]')?.addEventListener('click', () => {
    void retrySessionConnection();
  });
  window.addEventListener('online', () => {
    if (!notice.hidden) {
      void retrySessionConnection();
    }
  });
}

/**
 * Notice when another tab switches company, and say so rather than follow.
 *
 * A regnskapsfører with two clients open in two tabs is an ordinary Tuesday,
 * and switching company in one of them rewrites the choice both share. This
 * page does not re-read it (`lib/tenant.ts` freezes it per page load), so
 * everything on screen stays the company it was drawn for, which is the only
 * self-consistent answer. But «the company you are looking at» has quietly
 * stopped being «the company this site is set to», and the next click on a link
 * lands somewhere else. The honest response is a line saying so, with the way
 * to catch up.
 *
 * `storage` fires only in the *other* tabs, which is exactly the audience.
 */
function watchForForeignSwitch(): void {
  if (foreignSwitchBound) return;
  const notice = document.querySelector<HTMLElement>('[data-company-switched]');
  if (notice === null) return;
  foreignSwitchBound = true;
  notice.querySelector('[data-company-reload]')?.addEventListener('click', () => {
    window.location.reload();
  });
  window.addEventListener('storage', (event: StorageEvent) => {
    if (event.key !== null && event.key !== 'myntos.company') return;
    if (!activeCompanyMovedElsewhere()) return;
    notice.hidden = false;
  });
}

function clearAnalyseCache(): void {
  const store = storage();
  if (store === null) return;
  try {
    const stale: string[] = [];
    for (let i = 0; i < store.length; i += 1) {
      const key = store.key(i);
      if (key !== null && key.startsWith('myntos.analyse.')) stale.push(key);
    }
    for (const key of stale) store.removeItem(key);
  } catch {
    // Ignore locked-down storage errors.
  }
}

function clearSessionStorageKeys(options: { keepPendingInvite?: boolean } = {}): void {
  const sess = safeSessionStorage();
  if (sess === null) return;
  try {
    if (!options.keepPendingInvite) {
      sess.removeItem('myntos.pending-invite');
    }
    sess.removeItem('myntos.ki.handoff');
    sess.removeItem('myntos.etter-id-porten');
    sess.removeItem('myntos.ehf-oppsett');
    sess.removeItem('myntos.operator-key');
    sess.removeItem('myntos.bekreft-selskap');
    sess.removeItem('myntos_psd2_return_ctx');
    const psd2Keys: string[] = [];
    for (let i = 0; i < sess.length; i += 1) {
      const key = sess.key(i);
      if (key !== null && key.startsWith('myntos.psd2-auto-fetch:')) {
        psd2Keys.push(key);
      }
    }
    for (const key of psd2Keys) sess.removeItem(key);
  } catch {
    // Ignore locked-down storage errors.
  }
}

function resetTransientSessionHints(): void {
  clearPendingIdempotencyKeys();
  for (const hook of sessionClearHooks) {
    try {
      hook();
    } catch {
      // Cache reset hooks must never block sign-out or 401 cleanup.
    }
  }
  if (typeof document !== 'undefined') {
    const ds = document.documentElement.dataset;
    delete ds.books;
    delete ds.company;
    delete ds.portalOnly;
    delete ds.salesOnly;
    delete ds.quotesOnly;
  }
  if (typeof window !== 'undefined') {
    const win = window as unknown as { myntosCompany?: unknown; myntosHint?: unknown };
    delete win.myntosCompany;
    delete win.myntosHint;
  }
}

/**
 * Scrub all client-side session hints and caches when sessions end (sign-out,
 * password reset, account erasure, or switching login method).
 */
export function clearClientSessionState(
  options: { keepCompanyId?: boolean; keepPendingInvite?: boolean } = {},
): void {
  sessionGeneration += 1;
  pending = null;
  lastSession = null;
  lastStatus = 'unauthenticated';
  resetTransientSessionHints();
  hideSessionUnreachableNotice();
  rememberAuth('ut');
  if (typeof document !== 'undefined') setAuthState('ut');
  if (options.keepCompanyId) forgetActiveCompanyName();
  else clearActiveCompany();
  forgetChrome();
  clearAnalyseCache();
  try {
    const store = storage();
    store?.removeItem('myntos.altinn-return');
    if (!options.keepCompanyId && store) {
      store.removeItem('myntos.first-run-dismissed');
      store.removeItem('myntos.import-invite-dismissed');
      store.removeItem('myntos.ehf-nudge-skjult');
      store.removeItem('myntos.ki-niva');
      store.removeItem('myntos.community-card-dismissed');
      const scopedKeys: string[] = [];
      for (let i = 0; i < store.length; i += 1) {
        const key = store.key(i);
        if (
          key !== null &&
          (key.startsWith('myntos.mottak.') ||
            key.startsWith('myntos.favorites.') ||
            key.startsWith('myntos.faktura-list-state.') ||
            key.startsWith('myntos.setup-dismissed.') ||
            key.startsWith('myntos_hide_agent_invite_warning:') ||
            key.startsWith('myntos_hide_psd2_fee_confirm:'))
        ) {
          scopedKeys.push(key);
        }
      }
      for (const key of scopedKeys) store.removeItem(key);
    }
  } catch {
    // Ignore locked-down storage errors.
  }
  clearCompanyLogoCache();
  clearSessionStorageKeys({ keepPendingInvite: options.keepPendingInvite });
  setClientErrorReportingEnabled(false);
}

export function signOut(): Promise<boolean> {
  return runLogoutFlow({
    onSuccess: () => {
      clearClientSessionState();
      window.location.href = '/';
    },
    retry: () => {
      void signOut();
    },
  });
}

/**
 * Sign out and straight back in, to come back to this page with a fresh login.
 *
 * Unlike `signOut`, the company *id* survives, the way it does when a session
 * expires (`forgetActiveCompanyName`): the person comes back to the same
 * company, not the first one on the list, while its name is cleared.
 */
export function signInAgain(): Promise<boolean> {
  const target = window.location.pathname + window.location.search;
  return runLogoutFlow({
    onSuccess: () => {
      clearClientSessionState({ keepCompanyId: true });
      window.location.href = `/logg-inn/?neste=${encodeURIComponent(target)}`;
    },
    retry: () => {
      void signInAgain();
    },
  });
}

/**
 * Send a visitor to the login page, remembering where they were headed.
 *
 * Refuses to bounce the user to `/logg-inn/` when `/auth/me` failed because the
 * server was unreachable (network timeout or 5xx): their httpOnly session
 * cookie was never rejected, so keeping them in place with a retry notice
 * avoids throwing them out of an active workspace during a brief outage.
 */
export function redirectToLogin(options: { force?: boolean } = {}): void {
  if (!options.force && lastStatus === 'unreachable') {
    showSessionUnreachableNotice({ hideLoading: true });
    return;
  }
  const target = window.location.pathname + window.location.search;
  window.location.href = `/logg-inn/?neste=${encodeURIComponent(target)}`;
}

export { safeRedirectPath };

/**
 * Where `?neste=` may send someone: our own pages, and nowhere else.
 *
 * Backwards-compatible alias for `safeRedirectPath`.
 */
export function safeNext(value: string | null | undefined, fallback = '/'): string {
  return safeRedirectPath(value, fallback);
}

/**
 * Validate a post-login `?neste=` target and prevent redirecting back onto
 * `/logg-inn` or `/registrer` (self-redirect loop).
 */
export function safeLoginContinuePath(value: unknown, fallback = '/'): string {
  const resolved = safeRedirectPath(value, fallback);
  return /^\/(?:logg-inn|registrer)(?:\/|$|\?|#)/i.test(resolved) ? fallback : resolved;
}

// --- Which company the user is looking at ---------------------------------------
//
// The choice itself lives in `lib/tenant.ts`, in one record with the name and
// the confirmation mark that go with it. What is here is the half that touches
// the page: writing the choice and painting it are the same call, so a screen
// naming one company while the requests name another is not a state this code
// can be left in. See the comment at the top of that module.

/**
 * The company being worked on: chosen, stored, and on screen, in one call.
 *
 * The name is the loud half of the header and the signed-in person is the quiet
 * half beneath it, because every page is about a set of books rather than about
 * an account: a regnskapsfører switching client has to see *which* client at a
 * glance, and their own name never changes.
 *
 * The «ubekreftet» mark is a link rather than a label. An unconfirmed company
 * is not broken (the books work, and nothing is hidden), it is a claim nobody
 * has evidenced yet, and the one thing worth offering is the way to evidence
 * it.
 *
 * Takes a `Company` and never an id: that is what stops the name on screen and
 * the id in the URL from being set by two different call sites, one of which
 * eventually forgets. `/nytt-selskap/` was that call site.
 */
export function setActiveCompany(company: Company): void {
  writeActiveCompany(company);
  setClientErrorReportingEnabled(Boolean(company.data_sharing && company.data_sharing !== 'none'));
  const isTest = isTestCompany(company);
  const hideUnverified =
    company.verified || company.orgnr === null || company.is_private === true || isTest;
  paintCompany(company.name, hideUnverified, isTest);
}

/**
 * Put a name in the company slot without claiming it is a company.
 *
 * For the one account that has no books at all, where the organization's own
 * name is the only true thing to show. Nothing is stored, because nothing has
 * been chosen: the next page load must not read this back as a company.
 */
export function showCompanyName(name: string): void {
  paintCompany(name, true, false);
  if (name === '') paintCompanyLogo(null);
}

/** Paint or clear the active company's logo badge in the header chrome. */
export function paintCompanyLogo(dataUrl: string | null, companyName = ''): void {
  if (typeof document === 'undefined') return;
  for (const slot of document.querySelectorAll<HTMLElement>('[data-session-company-logo]')) {
    renderCompanyAvatar(slot, {
      name: companyName,
      dataUrl,
      showInitialsFallback: false,
    });
  }
}

function paintCompany(name: string, verified: boolean, testCompany = false): void {
  if (typeof document === 'undefined') return;
  for (const node of document.querySelectorAll<HTMLElement>('[data-session-company]')) {
    node.textContent = name;
  }
  for (const mark of document.querySelectorAll<HTMLElement>('[data-session-unverified]')) {
    // Hidden when there is no company at all: there is nothing to confirm yet,
    // and «ubekreftet» about nothing reads as a fault.
    mark.hidden = verified || name === '';
  }
  for (const badge of document.querySelectorAll<HTMLElement>('[data-session-sandbox]')) {
    badge.hidden = !testCompany || name === '';
  }
  for (const banner of document.querySelectorAll<HTMLElement>('[data-test-company-banner]')) {
    banner.hidden = !testCompany || name === '';
  }
}

/** True when the caller's role in this organization carries the permission. */
export function can(session: Session | null, organizationId: number, permission: string): boolean {
  const membership = session?.memberships.find((m) => m.organization_id === organizationId);
  return membership?.permissions.includes(permission) ?? false;
}

/**
 * Whether the caller may do this to *these* books.
 *
 * The one to reach for. `can` above answers about an account, and an account
 * now carries exactly one decision worth asking about: whether a new company
 * may be added to it. Everything else is per company, because access is a row
 * per person per company: the same person can own their own books and merely
 * read a client's, and a page that asked the account would offer them the wrong
 * buttons on one of the two.
 *
 * Reads `permissions` and never `role`, so the role to permission table stays
 * in one place, which is the backend (`domain/identity/access.py`).
 */
export function canInCompany(company: Company | null | undefined, permission: string): boolean {
  return company?.permissions.includes(permission) ?? false;
}

// --- The chrome hint --------------------------------------------------------
//
// What the header said last time about the *account*, kept so it can say the
// same thing again before the first paint instead of a third of a second after
// it.
//
// The site is prerendered, so the file that arrives knows nothing about the
// reader; the header used to fill in only once /auth/me and /companies had both
// answered, which is two round trips to Frankfurt and back.
//
// Only account-level facts live here, and that is a rule and not an accident.
// Everything about the company on screen lives in the one record `lib/tenant.ts`
// owns, next to the id it belongs to. When the company's name and confirmation
// mark were kept *here* instead, they were written by different call sites than
// the id was, and a page that set one without the other left the next page load
// painting one company's name above another company's figures. There is no way
// to write half of that record now, and nothing company-shaped may be added to
// this one.
//
// Like the signed-in hint above it, this grants nothing: it is a cache of
// something that was on screen a moment ago, cleared on sign-out and overwritten
// by the truth as soon as the truth arrives.

/** What the page chrome showed last about the account, per browser. */
export interface ChromeHint {
  /** The signed-in person, as the header writes them. */
  user: string;
  /**
   * How many companies the account had.
   *
   * Read by the head script to decide whether a dashboard is coming, so the
   * overview can be laid out at its finished size instead of growing into it.
   */
  companies: number;
}

/**
 * Record what the header is about to show about the account.
 *
 * Takes no company, on purpose: the company is written by `setActiveCompany`,
 * which cannot be called without one. A company switch therefore has one write
 * to get right instead of two to keep in step.
 */
export function rememberChrome(session: Session, companyCount: number): void {
  const hint: ChromeHint = {
    user: session.user.full_name || session.user.email,
    companies: companyCount,
  };
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.books = companyCount > 0 ? 'ja' : 'nei';
  }
  try {
    storage()?.setItem(CHROME_KEY, JSON.stringify(hint));
  } catch {
    // A full or refused storage costs a returning visitor one flash. Not worth
    // an error anywhere.
  }
}

export function forgetChrome(): void {
  try {
    storage()?.removeItem(CHROME_KEY);
  } catch {
    // Ignore locked-down storage errors.
  }
}

/**
 * Which company the user is currently looking at.
 *
 * One Myntos account keeps books for as many companies as it likes: a sole
 * trader has one, a regnskapsfører has one per client. Every working page is
 * therefore about *a* company rather than about the account, and they all have
 * to agree on which one. Otherwise the invoice form and the cash-flow register
 * end up on different sets of books without saying so.
 *
 * The answer lives in `localStorage` rather than in the URL, because it is a
 * preference and not a location: a link to /faktura/ sent to a colleague should
 * open *their* current company, not the sender's. It is not a permission
 * either. Every request still names the company id, and the backend answers 404
 * for one the caller cannot reach, so a tampered value gains nothing.
 *
 * The record itself, and the wall that keeps one company's data off another
 * company's page, are in `lib/tenant.ts`. This module is the part that decides
 * *which* company that record should name: the remembered one, the first one,
 * or the one just picked from the menu.
 */

import {
  TIMELISTER_BASE_URL,
  getIncomingCounts,
  listApprovals,
  listCompanies,
  type Company,
  type Session,
} from './api';
import { isWaiting, waitingBadge } from './approvals';
import { closeMenus } from './chrome';
import { reportUnexpectedError } from './clienterrors';
import {
  ensureCompanyLogos,
  evictCachedCompanyLogo,
  readCachedCompanyLogo,
  renderCompanyAvatar,
  writeCachedCompanyLogo,
} from './companylogo';
import { syncFavoritesForCompany } from './favorites';
import { orgnummer } from './format';
import { watchCompanyHeaderBadges } from './header_badges';
import { PUBLIC_HOME_HREF, isPublicHomeRequest } from './homeview';
import { LANG_EVENT, currentLanguage, t, type AppLanguage } from './i18n';
import { isIndexable } from './indexing';
import { incomingBadge, incomingBadgeTitle } from './mottak';
import {
  isTestCompany,
  loadSession,
  paintCompanyLogo,
  rememberChrome,
  setActiveCompany,
  signedInHint,
} from './session';
import { setupBadge, setupBadgeTitle, visiblePendingSetupSteps } from './setup';
import { activeCompanyId } from './tenant';

/** Routes on myntos.no an employee-only (`ansatt`) account is allowed to stay on. */
const ALLOWED_WITHOUT_BOOKS = new Set([
  '/konto/',
  '/invitasjon/',
  '/logg-inn/',
  '/registrer/',
  '/timelister/',
  '/min-lonn/',
  '/glemt-passord/',
  '/nytt-passord/',
  '/bekreft-epost/',
  '/frigjor-epost/',
  '/bytt-til-epost/',
  '/oauth-godkjenn/',
  '/vis-dokument/',
  '/fullfor-registrering/',
]);

export function hasBooksAccess(company: Company | null | undefined): boolean {
  return Boolean(
    company && Array.isArray(company.permissions) && company.permissions.includes('ledger:read'),
  );
}

/**
 * Build the Timelister portal entry URL, preserving `?lang=en` when English is
 * active. Returns an empty string when `PUBLIC_TIMELISTER_BASE_URL` is unset
 * (for example in self-hosted single-origin Docker builds without a separate
 * employee portal subdomain).
 */
export function timelisterPortalUrl(
  lang: AppLanguage = currentLanguage(),
  baseUrl: string = TIMELISTER_BASE_URL,
): string {
  const trimmed = baseUrl.trim();
  if (!trimmed) return '';
  const base = trimmed.endsWith('/') ? trimmed : `${trimmed}/`;
  try {
    const url = new URL(base);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return '';
    if (lang === 'en') url.searchParams.set('lang', 'en');
    return url.toString();
  } catch {
    return '';
  }
}

export function shouldRedirectEmployeeToTimelister(
  pathname: string,
  search = '',
  hash = '',
  isNotFound = false,
): boolean {
  if (isNotFound) return false;
  if (isPublicHomeRequest(pathname, search, hash)) return false;
  const path = pathname.endsWith('/') ? pathname : `${pathname}/`;
  if (path === '/') return true;
  if (ALLOWED_WITHOUT_BOOKS.has(path)) return false;
  return !isIndexable(path);
}

let portalLangBound = false;

/** Sync any `[data-timelister-link]` anchor hrefs with the current UI language. */
export function syncPortalReturnLinks(root: ParentNode = document): void {
  const href = timelisterPortalUrl();
  for (const link of root.querySelectorAll<HTMLAnchorElement>('[data-timelister-link]')) {
    if (href) {
      link.href = href;
      link.hidden = false;
    } else {
      link.hidden = true;
    }
  }
}

/**
 * Adapt shared header/banner chrome for employee-only (`ansatt`) sessions
 * reading public pages or `/konto/` on myntos.no so no link bounces them into
 * a redirect loop back to `timelister.myntos.no`.
 */
export function applyPortalOnlyChrome(isEmployeeOnly: boolean): void {
  if (typeof document === 'undefined') return;
  if (isEmployeeOnly) {
    document.documentElement.dataset.portalOnly = 'true';
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null) brand.setAttribute('href', PUBLIC_HOME_HREF);
    syncPortalReturnLinks();
    if (!portalLangBound) {
      portalLangBound = true;
      document.addEventListener(LANG_EVENT, () => {
        if (document.documentElement.dataset.portalOnly === 'true') {
          syncPortalReturnLinks();
        }
      });
    }
  } else {
    delete document.documentElement.dataset.portalOnly;
    const brand = document.querySelector<HTMLAnchorElement>('a.brand');
    if (brand !== null && brand.getAttribute('href') === PUBLIC_HOME_HREF) {
      brand.setAttribute('href', '/');
    }
  }
}

let pending: Promise<Company[]> | null = null;

/**
 * The companies on the account, fetched once per page load.
 *
 * Shared for the same reason `loadSession` is: the header needs the current
 * company's name, and so does the page under it, and two requests for one
 * answer is one request too many. `force` is for after a company is created or
 * renamed, where the cached list is now behind what the user just did.
 */
export function loadCompanies(force = false): Promise<Company[]> {
  if (pending === null || force) pending = listCompanies();
  return pending;
}

/**
 * Ask for the companies now, without waiting to hear who is asking.
 *
 * /companies needs the session cookie, which the browser attaches by itself; it
 * does not need /auth/me to have answered first. Waiting for it anyway made
 * every signed-in page start with two full round trips in single file before a
 * single figure could be requested, and on this deployment one round trip is a
 * TLS hop to the API plus half a dozen queries to a database in Frankfurt.
 *
 * Gated on the signed-in hint rather than fired unconditionally, because a
 * visitor reading /priser/ should not collect a 401 in their console for a list
 * they were never going to see. A wrong hint costs one wasted request and
 * nothing else: `loadCompanies` hands the same promise to whoever asks next,
 * and its rejection is caught wherever it is finally awaited.
 */
export function prefetchCompanies(): void {
  if (!signedInHint()) return;
  // Swallowed here only so a rejection with no listener yet is not reported as
  // unhandled; the memoised promise is kept, and the real caller still sees it.
  void loadCompanies().catch(() => undefined);
}

/**
 * Put the current company in the page header, on every page.
 *
 * Gated on the session rather than on the request failing: an anonymous visitor
 * reading /priser/ should not cause a 401 in their console, and the marketing
 * pages have no header to fill.
 */
export function bootstrapHeaderCompany(): void {
  void loadSession()
    .then(async (session) => {
      if (session === null) return;
      const companies = await loadCompanies();
      const isEmployeeOnly = companies.length > 0 && !companies.some(hasBooksAccess);
      const isNotFound = document.querySelector('[data-not-found]') !== null;
      if (
        isEmployeeOnly &&
        shouldRedirectEmployeeToTimelister(
          window.location.pathname,
          window.location.search,
          window.location.hash,
          isNotFound,
        )
      ) {
        const portalHref = timelisterPortalUrl();
        if (portalHref) {
          window.location.replace(portalHref);
          return;
        }
      }
      applyPortalOnlyChrome(isEmployeeOnly);
      // currentCompany fills the header name as a side effect; the answer is
      // needed here too, to mark the row the menu is already showing.
      const current = currentCompany(companies);
      // Now that the header is right, record what it says about the account.
      // The company half was already written by `currentCompany`, in one record
      // with its id; this is the person and the number of companies, which is
      // what the next page load paints and lays itself out from.
      rememberChrome(session, companies.length);
      mountChromeCompanyMenu(companies, current, session);
      syncFavoritesForCompany(current, companies);
      syncActiveCompanyLogo(current);
      mountApprovalsLink(current);
      mountIncomingBadge(current);
      mountSetupBadge(current);
      watchHeaderBadges(current);
    })
    // Silent in UI: the header still carries whatever was stored last time, and
    // an error banner about a subtitle would be louder than what it describes,
    // while unexpected JS runtime bugs still reach /drift/.
    .catch((error: unknown) => reportUnexpectedError(error));
}

/**
 * «Godkjenning» in the menu, for a company whose keys are switched on.
 *
 * Without keys there is nothing that could wait for approval, so the link is
 * not shown at all. With them, one request for what waits, and the count only
 * when it is more than nothing: a badge that always says 0 is a badge nobody
 * reads (docs/frontend-conventions.md, a mark on every row is not a mark).
 * Silent on failure, like the rest of the header.
 */
function mountApprovalsLink(current: Company | undefined): void {
  const link = document.querySelector<HTMLElement>('[data-approvals]');
  const badge = document.querySelector<HTMLElement>('[data-approvals-count]');
  if (link === null || badge === null) return;
  link.hidden = !hasBooksAccess(current) || current?.agent_access_enabled !== true;
  if (current === undefined || link.hidden) return;
  void listApprovals(current.id, 'pending')
    .then((found) => showWaitingCount(found.filter(isWaiting).length))
    .catch((error: unknown) => reportUnexpectedError(error));
}

/**
 * Set the count beside «Godkjenning» to what waits now.
 *
 * Exported for /godkjenning/, which knows the moment a request is decided. The
 * header reads the count once, when the page loads, so approving the only
 * request left the (1) standing beside the menu item while the page under it
 * said nothing waited.
 */
export function showWaitingCount(count: number): void {
  const badge = document.querySelector<HTMLElement>('[data-approvals-count]');
  if (badge === null) return;
  badge.textContent = waitingBadge(count);
  badge.hidden = badge.textContent === '';
}

/**
 * Unhandled («Nye») incoming invoices beside «Mottatt» in the menu.
 *
 * `GET /api/v1/companies` already carries `unbooked_incoming_count`, so the
 * initial paint costs zero extra round trips; falls back to `GET …/mottak/antall`
 * only if the field is absent. Hidden at 0, matching «Godkjenning»
 * (docs/frontend-conventions.md, a mark on every row is not a mark).
 */
function mountIncomingBadge(current: Company | undefined): void {
  const badge = document.querySelector<HTMLElement>('[data-incoming-count]');
  if (badge === null) return;
  if (current === undefined || !hasBooksAccess(current)) {
    showIncomingCount(0);
    return;
  }
  if (typeof current.unbooked_incoming_count === 'number') {
    showIncomingCount(current.unbooked_incoming_count);
    return;
  }
  void getIncomingCounts(current.id)
    .then((counts) => showIncomingCount(counts.total))
    .catch((error: unknown) => reportUnexpectedError(error));
}

/**
 * Set the count beside «Mottatt» to how many unhandled invoices wait now.
 *
 * Exported for /innkommende/, which knows the moment an EHF or e-mail invoice
 * is booked, dismissed, or reopened. Without this, booking the last invoice
 * would leave the red (1) standing beside «Mottatt» until the next navigation.
 */
export function showIncomingCount(count: number): void {
  const badge = document.querySelector<HTMLElement>('[data-incoming-count]');
  if (badge === null) return;
  const text = incomingBadge(count);
  const label = incomingBadgeTitle(count);
  badge.textContent = text;
  badge.hidden = text === '';
  if (label === '') {
    badge.removeAttribute('title');
    badge.removeAttribute('aria-label');
  } else {
    badge.title = label;
    badge.setAttribute('aria-label', label);
  }
}

let lastSetupPendingSteps: string[] = [];
let setupLangBound = false;

/**
 * Red pending-setup counter next to «Innstillinger for selskapet» inside the
 * right-side company menu, for owners/admins whose company still has remaining
 * setup steps (including live Bankintegrasjon once a paid tier is active).
 * Kept out of the primary top bar so the header stays uncrowded.
 *
 * `GET /api/v1/companies` already carries `setup_pending_steps`, so initial
 * paint costs zero extra round trips. Hidden at 0 once setup is done or skipped.
 */
function mountSetupBadge(current: Company | undefined): void {
  if (!setupLangBound) {
    setupLangBound = true;
    document.addEventListener(LANG_EVENT, () => {
      showSetupSteps(lastSetupPendingSteps);
    });
  }
  refreshSetupBadge(current);
}

/** Recompute and repaint the company-menu setup badge for `company`. */
export function refreshSetupBadge(
  company: Pick<Company, 'id' | 'setup_pending_steps'> | undefined,
): void {
  showSetupSteps(visiblePendingSetupSteps(company));
}

/** Update the company-menu setup badge, closed-button dot, and link target from visible pending step codes. */
export function showSetupSteps(steps: readonly string[]): void {
  lastSetupPendingSteps = [...steps];
  const trigger = document.querySelector<HTMLElement>('[data-company-trigger]');
  const triggerDot = document.querySelector<HTMLElement>('[data-setup-trigger-dot]');
  const menuLink = document.querySelector<HTMLAnchorElement>('[data-setup-menu-link]');
  const menuBadge = document.querySelector<HTMLElement>('[data-setup-menu-count]');
  const text = setupBadge(steps.length);
  const label = setupBadgeTitle(steps);
  const hasPending = text !== '';

  if (triggerDot !== null) {
    triggerDot.hidden = !hasPending;
  }
  if (trigger !== null) {
    if (label === '') trigger.removeAttribute('title');
    else trigger.title = label;
  }
  if (menuLink !== null) {
    menuLink.setAttribute('href', hasPending ? '/organisasjon/#oppsett' : '/organisasjon/#selskap');
    if (label === '') menuLink.removeAttribute('title');
    else menuLink.title = label;
  }
  if (menuBadge !== null) {
    menuBadge.textContent = text;
    menuBadge.hidden = !hasPending;
    if (label === '') {
      menuBadge.removeAttribute('title');
      menuBadge.removeAttribute('aria-label');
    } else {
      menuBadge.title = label;
      menuBadge.setAttribute('aria-label', label);
    }
  }
}

/**
 * Keep the «Mottatt» (and «Godkjenning») badges fresh while the user is active.
 *
 * Delegates to `watchCompanyHeaderBadges` in `header_badges.ts`, which pauses
 * polling after 10 minutes of user inactivity so unattended desktop tabs never
 * keep serverless Postgres awake overnight or prevent the 24-hour idle session
 * timeout from expiring.
 */
function watchHeaderBadges(current: Company | undefined): void {
  watchCompanyHeaderBadges(current, {
    hasBooksAccess,
    onIncomingCount: showIncomingCount,
    onWaitingCount: showWaitingCount,
  });
}

/** The permission /organisasjon/ requires before it will set up a company. */
const MANAGE = 'organization:manage';

/**
 * Show «Legg til selskap» to the people who could act on it.
 *
 * An account can hold several organizations with a different role in each, and
 * the link is offered as soon as *one* of them would take it: /organisasjon/
 * decides which organization the books land in, and gating on the current one
 * would leave the owner of the other with no way in. Read from the cached
 * session rather than passed in, so a caller that has just created a company
 * can redraw the menu without carrying the session around.
 */
function showAddLink(): void {
  const add = document.querySelector<HTMLElement>('[data-company-add]');
  if (add === null) return;
  void loadSession()
    .then((session) => {
      add.hidden = !(session?.memberships ?? []).some((membership) =>
        membership.permissions.includes(MANAGE),
      );
    })
    .catch((error: unknown) => reportUnexpectedError(error));
}

/**
 * The company switcher in the header.
 *
 * Every company on the account, on every page, because switching client is
 * something a regnskapsfører does between two glances at the same screen and
 * not an errand worth a detour through a settings page. The name in the header
 * was already the answer to "which books am I in"; this makes it the answer to
 * "and how do I get to the others".
 *
 * This is now the only company switcher on the site; the five per-page
 * `<select>`s that used to duplicate it are gone (see the note further down).
 *
 * Picking a company reloads rather than re-deriving the page: the invoice
 * draft, the party list and the catalogue on screen all belong to the company
 * that was showing, and half of one company's state surviving into another's is
 * the failure worth spending a page load to avoid. The choice is stored first,
 * so it is the new company that comes back.
 */
let lastMenuCompanies: Company[] = [];
let lastMenuCurrentId: number | undefined;
let lastMenuSession: Session | null = null;
let menuLogoHydrationPending = false;
let menuTriggerHydrationBound = false;

/** Paint the active company's logo in the header from cache, fetching once if missing. */
function syncActiveCompanyLogo(current: Company | undefined): void {
  if (current === undefined || !current.has_logo) {
    if (current !== undefined) evictCachedCompanyLogo(current.id);
    paintCompanyLogo(null);
    return;
  }
  const cached =
    current.logo_version != null ? readCachedCompanyLogo(current.id, current.logo_version) : null;
  if (cached !== null) {
    paintCompanyLogo(cached, current.name);
    return;
  }
  void ensureCompanyLogos([current])
    .then((logos) => {
      // Guard against a company switch completing while the request was in flight.
      if (activeCompanyId() !== current.id) return;
      const dataUrl = logos.get(current.id) ?? null;
      paintCompanyLogo(dataUrl, current.name);
      paintMenuRowAvatar(current, dataUrl);
    })
    .catch((error: unknown) => reportUnexpectedError(error));
}

function menuShowsAvatars(companies: readonly Company[]): boolean {
  return companies.length > 1 || companies.some((company) => company.has_logo === true);
}

function paintMenuRowAvatar(company: Company, dataUrl: string | null): void {
  const avatar = document.querySelector<HTMLElement>(`[data-company-avatar="${company.id}"]`);
  if (avatar === null) return;
  renderCompanyAvatar(avatar, {
    name: company.name,
    dataUrl,
    showInitialsFallback: true,
  });
}

function hydrateMenuLogos(): void {
  if (menuLogoHydrationPending) return;
  const targets = lastMenuCompanies.filter(
    (company) =>
      company.has_logo === true &&
      (company.logo_version == null ||
        readCachedCompanyLogo(company.id, company.logo_version) === null),
  );
  if (targets.length === 0) return;
  menuLogoHydrationPending = true;
  void ensureCompanyLogos(targets)
    .then((logos) => {
      for (const company of targets) {
        const dataUrl = logos.get(company.id) ?? null;
        if (dataUrl === null) continue;
        paintMenuRowAvatar(company, dataUrl);
        if (company.id === lastMenuCurrentId && activeCompanyId() === company.id) {
          paintCompanyLogo(dataUrl, company.name);
        }
      }
    })
    .catch((error: unknown) => reportUnexpectedError(error))
    .finally(() => {
      menuLogoHydrationPending = false;
    });
}

function bindMenuLogoHydration(): void {
  if (menuTriggerHydrationBound) return;
  const trigger = document.querySelector<HTMLElement>('[data-company-trigger]');
  if (trigger === null) return;
  menuTriggerHydrationBound = true;
  const load = (): void => hydrateMenuLogos();
  trigger.addEventListener('pointerenter', load);
  trigger.addEventListener('focus', load);
  trigger.addEventListener('click', load);
}

/**
 * Update the cached logo and header/company-switcher chrome right after an
 * upload or deletion on `/organisasjon/` or `/faktura/`.
 */
export function syncUploadedCompanyLogo(
  company: Company,
  logoVersion: string | null,
  dataUrl: string | null,
): void {
  const hasLogo = dataUrl !== null && logoVersion !== null;
  company.has_logo = hasLogo;
  company.logo_version = hasLogo ? logoVersion : null;

  if (hasLogo) {
    writeCachedCompanyLogo(company.id, logoVersion, dataUrl);
  } else {
    evictCachedCompanyLogo(company.id);
  }

  // Keep any in-memory list copy in sync so subsequent opens/redraws agree.
  if (lastMenuCompanies.length > 0) {
    lastMenuCompanies = lastMenuCompanies.map((item) =>
      item.id === company.id
        ? { ...item, has_logo: hasLogo, logo_version: hasLogo ? logoVersion : null }
        : item,
    );
    const current = lastMenuCompanies.find((item) => item.id === lastMenuCurrentId);
    mountChromeCompanyMenu(lastMenuCompanies, current, lastMenuSession);
  }

  if (activeCompanyId() === company.id) {
    paintCompanyLogo(hasLogo ? dataUrl : null, company.name);
  }

  // Invalidate memoised /companies fetch so any subsequent page script sees the new flag.
  pending = null;
}

export function mountChromeCompanyMenu(
  companies: Company[],
  current: Company | undefined,
  session: Session | null = null,
): void {
  const list = document.querySelector<HTMLElement>('[data-company-list]');
  if (list === null) return;
  lastMenuCompanies = companies;
  lastMenuCurrentId = current?.id;
  lastMenuSession = session;
  showAddLink();
  bindMenuLogoHydration();

  list.replaceChildren();
  if (companies.length === 0) {
    // Not an error and not empty: an account whose books have not been set up
    // yet, with the one thing left to do sitting right below this line.
    const empty = document.createElement('p');
    empty.className = 'nav-menu-tom';
    empty.textContent = 'Ingen selskaper ennå.';
    list.append(empty);
    return;
  }

  const showAvatars = menuShowsAvatars(companies);
  // Alphabetical, because the order the API happens to return is creation
  // order, and a list of a dozen clients is searched by eye.
  const sorted = [...companies].sort((a, b) => a.name.localeCompare(b.name, 'nb'));
  for (const company of sorted) {
    list.append(
      companyRow(company, company.id === current?.id, session, companies.length, showAvatars),
    );
  }
}

/** One row: optional logo/initials badge, the name, the orgnr under it, and a tick when active. */
function companyRow(
  company: Company,
  isCurrent: boolean,
  session: Session | null,
  companyCount: number,
  showAvatars: boolean,
): HTMLButtonElement {
  const row = document.createElement('button');
  row.type = 'button';
  row.className = 'nav-selskap-rad';
  // aria-current rather than a disabled button: the row is still worth reading
  // and worth reaching from the keyboard, it just has nowhere to take you.
  if (isCurrent) row.setAttribute('aria-current', 'true');

  if (showAvatars) {
    const avatar = document.createElement('span');
    avatar.className = 'nav-selskap-avatar';
    avatar.dataset.companyAvatar = String(company.id);
    avatar.setAttribute('aria-hidden', 'true');
    const cached =
      company.has_logo && company.logo_version != null
        ? readCachedCompanyLogo(company.id, company.logo_version)
        : null;
    renderCompanyAvatar(avatar, {
      name: company.name,
      dataUrl: cached,
      showInitialsFallback: true,
    });
    row.append(avatar);
  }

  const text = document.createElement('span');
  text.className = 'nav-selskap-tekst';

  const name = document.createElement('span');
  name.className = 'nav-selskap-navn';
  const label = document.createElement('span');
  label.textContent = company.name;
  name.append(label);
  const isTest = isTestCompany(company);
  if (isTest) {
    const badge = document.createElement('span');
    badge.className = 'nav-sandbox-badge';
    badge.dataset.testCompanyBadge = 'true';
    badge.textContent = t('Testforetak', 'Test company');
    badge.title = t(
      'Testforetak for øving og testing (fakturaer uten fakturanummer, ingen innsending til Altinn).',
      'Test company for practice and testing (invoices without statutory numbers, no Altinn submissions).',
    );
    name.append(badge);
  }
  // The same dot the header carries, meaning the same thing: nobody has proved
  // in Altinn that they may act for this company. Suppressed on test companies,
  // which never go through Altinn verification.
  if (!company.verified && company.orgnr !== null && !isTest) {
    const dot = document.createElement('span');
    dot.className = 'nav-dot';
    dot.setAttribute('role', 'img');
    dot.setAttribute('aria-label', t('Ikke bekreftet', 'Unconfirmed'));
    dot.title = t(
      'Ingen har bekreftet i Altinn at de kan opptre for dette selskapet ennå.',
      'No one has confirmed in Altinn that they may act for this company yet.',
    );
    name.append(dot);
  }

  const orgnr = document.createElement('span');
  orgnr.className = 'nav-selskap-orgnr';
  orgnr.textContent = company.orgnr ? orgnummer(company.orgnr) : 'Privatperson';

  text.append(name, orgnr);
  row.append(text);

  if (isCurrent) {
    row.append(tick());
    // Nothing to switch to, so the only honest response is the one a menu
    // gives when its work is done.
    row.addEventListener('click', closeMenus);
    return row;
  }

  row.addEventListener('click', () => {
    // Written *before* the reload, and this is the whole fix for the switch
    // flicker: the page that comes back paints its header from what is stored,
    // and a record left naming the company being left behind is precisely what
    // showed the old company for a third of a second. One call, so the id and
    // the name cannot be left disagreeing.
    setActiveCompany(company);
    if (session !== null) rememberChrome(session, companyCount);
    window.location.reload();
  });
  return row;
}

function tick(): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'nav-selskap-hake');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M3 8.5 6.2 12 13 4.5');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '2');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

/**
 * The company to open a page with: the remembered one, or the first.
 *
 * The choice is stamped back into storage, so the first page load after a
 * signup settles the question for every page that follows.
 */
export function currentCompany(companies: Company[]): Company | undefined {
  const remembered = activeCompanyId();
  // Prefer companies with accounting access on myntos.no so an account that is
  // both an employee elsewhere and a bookkeeper here lands on its books.
  const booksCompanies = companies.filter(hasBooksAccess);
  const pool = booksCompanies.length > 0 ? booksCompanies : companies;
  const current = pool.find((company) => company.id === remembered) ?? pool[0];
  // Every page settles on its company here, so this is the one place that knows
  // what the header should say, including on pages that never touch the header
  // themselves. Writing it back on every page load is what keeps the stored
  // record honest through the two cases that outrun it: a company renamed or
  // confirmed elsewhere, and a remembered one that no longer exists, where the
  // fallback to the first company is the real answer.
  if (current !== undefined) setActiveCompany(current);
  return current;
}

// Here lived fillCompanyPicker and mountCompanyPicker, a `<select>` of the
// account's companies that five pages each mounted for themselves.
//
// They are gone because the question they asked now has one place to be
// answered: the company menu in the header, on every page. Five controls for
// one fact is five controls that can disagree, and on a page like /ki/, where
// the answer decides whether documents leave the building, disagreeing is not
// a cosmetic problem. It also read wrong: a settings page opening with "which
// company?" asks you to choose before it lets you act, when you had already
// chosen by being on the page.
//
// What the pickers did carefully is what the header menu still does: remember
// the choice, update the chrome hint *before* reloading so the page that comes
// back does not paint the company being left, and reload rather than re-derive,
// because /faktura/ holds a draft and a catalogue that both belong to the
// company that was showing. See `companyRow` above.

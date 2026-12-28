/**
 * Account-level pinned navigation shortcuts (Favorites bar, feedback #46) and
 * automatic compaction of rarely used «Mer» tools.
 *
 * The Favorites bar stays completely hidden (0 px) until the user stars at
 * least one page inside «Mer». Pinned paths sync cross-device via
 * `PATCH /api/v1/account/preferences` (`favorite_nav_paths`) and are mirrored
 * in user-scoped `localStorage` (scrubbed in `clearClientSessionState()`).
 */

import { updateAccountPreferences, type Company, type Session } from './api';
import { CHROME_HYDRATED_EVENT } from './chrome';
import { isKiAvailable } from './features';
import { LANG_EVENT, t } from './i18n';
import {
  MAX_FAVORITE_NAV_PATHS,
  displayNavLabel,
  findNavItemByHref,
  isActiveNavPath,
  isSpecialtyCompacted,
  type NavCompanyContext,
  type NavModuleItem,
  type NavSpecialtyRule,
} from './quicknav';
import { SESSION_EVENT, patchCachedSessionUser, signedInHint } from './session';

const STORAGE_PREFIX = 'myntos.favorites.';
const LAST_USER_KEY = `${STORAGE_PREFIX}last`;

let activeUserId: number | null = null;
let favorites: string[] = [];
let activeCompanyCtx: {
  orgForm: string | null;
  vatRegistered: boolean;
  companyCount: number;
  agentAccessEnabled: boolean;
} = {
  orgForm: null,
  vatRegistered: false,
  companyCount: 0,
  agentAccessEnabled: false,
};
let listenersBound = false;
let saving = false;

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function normalizeFavoritesList(paths: readonly unknown[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const raw of paths) {
    if (typeof raw !== 'string') continue;
    const path = raw.trim();
    if (!path || seen.has(path) || findNavItemByHref(path) === undefined) continue;
    seen.add(path);
    out.push(path);
    if (out.length >= MAX_FAVORITE_NAV_PATHS) break;
  }
  return out;
}

function readCachedFavorites(userId: number | null): string[] {
  const store = storage();
  if (store === null) return [];
  const key = userId !== null ? `${STORAGE_PREFIX}${userId}` : LAST_USER_KEY;
  try {
    const raw = store.getItem(key);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? normalizeFavoritesList(parsed) : [];
  } catch {
    return [];
  }
}

function writeCachedFavorites(userId: number | null, paths: readonly string[]): void {
  const store = storage();
  if (store === null) return;
  try {
    const encoded = JSON.stringify(paths);
    if (userId !== null) {
      store.setItem(`${STORAGE_PREFIX}${userId}`, encoded);
    }
    store.setItem(LAST_USER_KEY, encoded);
  } catch {
    // Locked-down or full storage must never disrupt navigation.
  }
}

function visibleFavoriteItems(paths: readonly string[]): NavModuleItem[] {
  const kiOk = isKiAvailable();
  const out: NavModuleItem[] = [];
  for (const href of paths) {
    const item = findNavItemByHref(href);
    if (item === undefined) continue;
    if (item.kiOnly && !kiOk) continue;
    if (item.href === '/godkjenning/' && !activeCompanyCtx.agentAccessEnabled) continue;
    out.push(item);
  }
  return out;
}

function buildRemoveIcon(): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M4.5 4.5 11.5 11.5M11.5 4.5 4.5 11.5');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.7');
  path.setAttribute('stroke-linecap', 'round');
  svg.append(path);
  return svg;
}

/** Repaint the slim Favorites bar below `.site-header` (hidden at 0 pins). */
export function renderFavoritesBar(): void {
  const bar = document.querySelector<HTMLElement>('[data-favorites-bar]');
  const list = bar?.querySelector<HTMLElement>('[data-favorites-list]') ?? null;
  if (bar === null || list === null) return;

  const isPortal = document.documentElement.dataset.portalOnly === 'true';
  const isSalesOnly = document.documentElement.dataset.salesOnly === 'true';
  const isQuotesOnly = document.documentElement.dataset.quotesOnly === 'true';
  const noBooks = document.documentElement.dataset.books === 'nei';
  const items =
    isPortal || isSalesOnly || isQuotesOnly || noBooks ? [] : visibleFavoriteItems(favorites);

  if (items.length === 0) {
    bar.hidden = true;
    list.replaceChildren();
    return;
  }

  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/';
  list.replaceChildren();
  for (const item of items) {
    const label = displayNavLabel(item);
    const chip = document.createElement('span');
    chip.className = 'favorites-chip';

    const link = document.createElement('a');
    link.className = 'favorites-chip-link';
    link.href = item.href;
    link.textContent = label;
    if (isActiveNavPath(pathname, item.href)) {
      link.setAttribute('aria-current', 'page');
    }

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'favorites-chip-remove';
    removeBtn.setAttribute(
      'aria-label',
      t(`Fjern ${label} fra favoritter`, `Remove ${label} from favorites`),
    );
    removeBtn.title = t('Fjern fra favoritter', 'Remove from favorites');
    removeBtn.append(buildRemoveIcon());
    removeBtn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      void toggleFavoritePath(item.href);
    });

    chip.append(link, removeBtn);
    list.append(chip);
  }
  bar.hidden = false;
}

/** Update every star button in `#meny-mer` to reflect current favorites. */
function syncMerStarButtons(): void {
  const favSet = new Set(favorites);
  const atLimit = favorites.length >= MAX_FAVORITE_NAV_PATHS;
  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-fav-toggle]')) {
    const href = btn.dataset.favToggle ?? '';
    const pinned = favSet.has(href);
    const item = findNavItemByHref(href);
    const label = item ? displayNavLabel(item) : href;
    btn.setAttribute('aria-pressed', String(pinned));
    btn.dataset.favActive = String(pinned);
    if (pinned) {
      const text = t(`Fjern ${label} fra favoritter`, `Remove ${label} from favorites`);
      btn.setAttribute('aria-label', text);
      btn.title = t('Fjern fra favoritter', 'Remove from favorites');
    } else if (atLimit) {
      const text = t(
        `Maks ${MAX_FAVORITE_NAV_PATHS} favoritter er valgt`,
        `Maximum of ${MAX_FAVORITE_NAV_PATHS} favorites reached`,
      );
      btn.setAttribute('aria-label', text);
      btn.title = text;
    } else {
      const text = t(`Legg til ${label} i favoritter`, `Pin ${label} to favorites`);
      btn.setAttribute('aria-label', text);
      btn.title = t('Fest i hurtigmenyen', 'Pin to quick bar');
    }
  }
}

/**
 * Auto-compact specialty modules in `#meny-mer` into `<details data-mer-specialty>`
 * while keeping starred favorites, the current page, and company-relevant tools
 * directly visible in their primary category cards.
 */
export function applyMerCompaction(): void {
  const container = document.getElementById('meny-mer');
  if (container === null) return;
  const specialtyDetails = container.querySelector<HTMLDetailsElement>('[data-mer-specialty]');
  const specialtyGrid = container.querySelector<HTMLElement>('[data-mer-specialty-grid]');
  const specialtyCount = container.querySelector<HTMLElement>('[data-mer-specialty-count]');
  if (specialtyDetails === null || specialtyGrid === null) return;

  const ctx: NavCompanyContext = {
    orgForm: activeCompanyCtx.orgForm,
    vatRegistered: activeCompanyCtx.vatRegistered,
    companyCount: activeCompanyCtx.companyCount,
    favoritePaths: new Set(favorites),
    currentPathname: typeof window !== 'undefined' ? window.location.pathname : '/',
  };

  const rows = [...container.querySelectorAll<HTMLElement>('[data-mer-row]')];
  const homeLists = new Map<string, HTMLElement>();
  for (const group of container.querySelectorAll<HTMLElement>('[data-mer-group]')) {
    const gid = group.dataset.merGroupId ?? '';
    const list = group.querySelector<HTMLElement>('[data-mer-group-list]');
    if (gid && list !== null) homeLists.set(gid, list);
  }

  const byGroup = new Map<string, HTMLElement[]>();
  const compactedRows: HTMLElement[] = [];

  for (const row of rows) {
    const href = row.dataset.merHref ?? '';
    const specialty = (row.dataset.merSpecialty || undefined) as NavSpecialtyRule | undefined;
    const homeGroupId = row.dataset.merHomeGroup ?? '';
    if (isSpecialtyCompacted({ href, specialty }, ctx)) {
      compactedRows.push(row);
    } else {
      const bucket = byGroup.get(homeGroupId) ?? [];
      bucket.push(row);
      byGroup.set(homeGroupId, bucket);
    }
  }

  // Restore promoted/everyday rows to their home groups in original order.
  for (const [gid, list] of homeLists.entries()) {
    const groupRows = byGroup.get(gid) ?? [];
    groupRows.sort(
      (a, b) => Number(a.dataset.merOrder ?? 0) - Number(b.dataset.merOrder ?? 0),
    );
    list.replaceChildren(...groupRows);
    const groupEl = list.closest<HTMLElement>('[data-mer-group]');
    if (groupEl !== null) {
      groupEl.dataset.merBaseEmpty = String(groupRows.length === 0);
      groupEl.hidden = groupRows.length === 0;
      const countText = String(groupRows.length);
      for (const countEl of groupEl.querySelectorAll<HTMLElement>(
        '[data-mer-group-count], [data-mer-desktop-count]',
      )) {
        countEl.textContent = countText;
      }
    }
  }

  compactedRows.sort(
    (a, b) => Number(a.dataset.merOrder ?? 0) - Number(b.dataset.merOrder ?? 0),
  );
  specialtyGrid.replaceChildren(...compactedRows);
  specialtyDetails.hidden = compactedRows.length === 0;
  if (specialtyCount !== null) {
    specialtyCount.textContent = String(compactedRows.length);
  }

  // Re-run active search filter if the user currently has text in the box.
  const filterInput = container.querySelector<HTMLInputElement>('[data-mer-filter]');
  if (filterInput !== null && filterInput.value.trim() !== '') {
    filterInput.dispatchEvent(new Event('input'));
  }
}

function setMerNote(message: string): void {
  const note = document.querySelector<HTMLElement>('[data-mer-fav-note]');
  if (note === null) return;
  note.textContent = message;
  note.hidden = message === '';
}

/** Star or unstar a navigation route and persist it to the signed-in account. */
export async function toggleFavoritePath(href: string): Promise<void> {
  if (findNavItemByHref(href) === undefined) return;
  const previous = [...favorites];
  const exists = favorites.includes(href);
  let next: string[];
  if (exists) {
    next = favorites.filter((p) => p !== href);
    setMerNote('');
  } else {
    if (favorites.length >= MAX_FAVORITE_NAV_PATHS) {
      setMerNote(
        t(
          `Du kan ha høyst ${MAX_FAVORITE_NAV_PATHS} favoritter i hurtigmenyen. Fjern en først.`,
          `You can pin at most ${MAX_FAVORITE_NAV_PATHS} shortcuts. Remove one first.`,
        ),
      );
      return;
    }
    next = [...favorites, href];
    setMerNote('');
  }

  favorites = next;
  writeCachedFavorites(activeUserId, favorites);
  renderFavoritesBar();
  syncMerStarButtons();
  applyMerCompaction();

  if (saving) return;
  saving = true;
  try {
    const saved = await updateAccountPreferences({ favorite_nav_paths: favorites });
    favorites = normalizeFavoritesList(saved.favorite_nav_paths);
    writeCachedFavorites(activeUserId, favorites);
    patchCachedSessionUser({ favorite_nav_paths: favorites });
    renderFavoritesBar();
    syncMerStarButtons();
    applyMerCompaction();
  } catch {
    favorites = previous;
    writeCachedFavorites(activeUserId, favorites);
    renderFavoritesBar();
    syncMerStarButtons();
    applyMerCompaction();
    setMerNote(
      t(
        'Kunne ikke lagre favoritter akkurat nå. Prøv igjen.',
        'Could not save favorites right now. Please try again.',
      ),
    );
  } finally {
    saving = false;
  }
}

function bindStarButtons(): void {
  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-fav-toggle]')) {
    if (btn.dataset.favBound === 'true') continue;
    btn.dataset.favBound = 'true';
    btn.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      const href = btn.dataset.favToggle;
      if (href) void toggleFavoritePath(href);
    });
  }
}

function applySession(session: Session | null): void {
  if (session === null) {
    activeUserId = null;
    favorites = [];
    renderFavoritesBar();
    syncMerStarButtons();
    return;
  }
  activeUserId = session.user.id;
  favorites = normalizeFavoritesList(session.user.favorite_nav_paths ?? []);
  writeCachedFavorites(activeUserId, favorites);
  bindStarButtons();
  renderFavoritesBar();
  syncMerStarButtons();
  applyMerCompaction();
}

/** Update company-aware compaction and visibility once `/companies` resolves. */
export function syncFavoritesForCompany(
  current: Company | undefined,
  companies: readonly Company[],
): void {
  activeCompanyCtx = {
    orgForm: current?.organisation_form ?? null,
    vatRegistered: current?.vat_registered === true,
    companyCount: companies.length,
    agentAccessEnabled: current?.agent_access_enabled === true,
  };
  bindStarButtons();
  renderFavoritesBar();
  syncMerStarButtons();
  applyMerCompaction();
}

/** Wire up the Favorites bar and «Mer» star toggles + specialty compaction. */
export function initFavoritesChrome(): void {
  if (signedInHint()) {
    favorites = readCachedFavorites(activeUserId);
  }
  bindStarButtons();
  renderFavoritesBar();
  syncMerStarButtons();
  applyMerCompaction();

  if (listenersBound) return;
  listenersBound = true;
  document.addEventListener(SESSION_EVENT, (event) => {
    const session = (event as CustomEvent<Session | null>).detail ?? null;
    applySession(session);
  });
  document.addEventListener(CHROME_HYDRATED_EVENT, () => {
    bindStarButtons();
    renderFavoritesBar();
    syncMerStarButtons();
    applyMerCompaction();
  });
  document.addEventListener(LANG_EVENT, () => {
    renderFavoritesBar();
    syncMerStarButtons();
  });
}

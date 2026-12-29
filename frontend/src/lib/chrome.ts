/**
 * Theme and navigation behaviour for the shared page chrome.
 *
 * The theme is light by default and stored only when the visitor actively
 * chooses one, so a fresh browser gets light without a flash and a returning
 * visitor gets what they picked. The *first* application happens in an inline
 * script in the document head, before first paint, because doing it here
 * would show the wrong palette for a frame. This module only handles the
 * toggle afterwards.
 */

import { isKiAvailable } from './features';
import { shouldShowFeedbackFab } from './feedback';
import { openFeedbackDialog } from './feedbackwidget';
import { isEnglish, LANG_EVENT, t, translateSubtree } from './i18n';
import {
  ALL_QUICK_NAV_ITEMS,
  displayNavGroup,
  displayNavLabel,
  filterQuickNav,
  type NavModuleItem,
} from './quicknav';
import { safeLocalStorage as storage } from './storage';

/** Fired after deferred signed-in chrome templates are unwrapped into the live DOM. */
export const CHROME_HYDRATED_EVENT = 'myntos:chrome-hydrated';

/** Return true when the signed-in global quick-nav palette (Cmd/Ctrl+K) is permitted. */
export function isQuickNavAllowed(dataset: Record<string, string | undefined>): boolean {
  if (dataset.auth !== 'inn') return false;
  return (
    dataset.portalOnly !== 'true' &&
    dataset.salesOnly !== 'true' &&
    dataset.quotesOnly !== 'true' &&
    dataset.books !== 'nei'
  );
}

let navDocumentListenersBound = false;
let quickNavBound = false;
let themeLangListenerBound = false;
let openQuickNavDialog: (() => void) | null = null;

/**
 * Unwrap any `<template data-auth-inn-template>` blocks placed on public pages
 * to keep `noindex` application links out of crawler-visible HTML.
 *
 * Safe to call multiple times: returns `true` only when at least one template
 * was actually unwrapped so callers can re-bind newly inserted controls once.
 */
export function hydrateSignedInChrome(): boolean {
  const templates = [...document.querySelectorAll<HTMLTemplateElement>('template[data-auth-inn-template]')];
  if (templates.length === 0) return false;
  const english = isEnglish();
  for (const template of templates) {
    const fragment = template.content.cloneNode(true);
    if (english) translateSubtree(fragment);
    template.replaceWith(fragment);
  }
  document.dispatchEvent(new CustomEvent(CHROME_HYDRATED_EVENT));
  return true;
}

export type Theme = 'dark' | 'light';

const THEME_KEY = 'myntos.theme';

export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

export function applyTheme(theme: Theme, remember = true): void {
  // Light is the default, so it is the *absence* of the attribute. Keeping it
  // that way means the CSS has one palette in :root and one override, rather
  // than two overrides fighting each other.
  if (theme === 'dark') document.documentElement.dataset.theme = 'dark';
  else delete document.documentElement.dataset.theme;

  const themeMeta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (themeMeta !== null) themeMeta.content = theme === 'dark' ? '#131416' : '#ffffff';

  // Only an actual choice is stored. Writing on every page load would turn the
  // default into a decision the visitor never made, and make a later change of
  // default invisible to everyone who had ever loaded the site.
  if (remember) {
    try {
      storage()?.setItem(THEME_KEY, theme);
    } catch {
      // Locked-down or full storage must not break theme toggling.
    }
  }

  for (const button of document.querySelectorAll<HTMLButtonElement>('[data-theme-toggle]')) {
    const label = isEnglish()
      ? theme === 'dark'
        ? 'Switch to light theme'
        : 'Switch to dark theme'
      : `Bytt til ${theme === 'dark' ? 'lyst' : 'mørkt'} tema`;
    button.setAttribute('aria-label', label);
    button.title = label;
  }
}

export function initThemeToggle(): void {
  applyTheme(currentTheme(), false);
  for (const button of document.querySelectorAll<HTMLButtonElement>('[data-theme-toggle]')) {
    if (button.dataset.themeBound === 'true') continue;
    button.dataset.themeBound = 'true';
    button.addEventListener('click', () => {
      applyTheme(currentTheme() === 'dark' ? 'light' : 'dark');
    });
  }
  if (!themeLangListenerBound) {
    themeLangListenerBound = true;
    document.addEventListener(LANG_EVENT, () => {
      applyTheme(currentTheme(), false);
    });
  }
}

function triggers(): HTMLButtonElement[] {
  return [...document.querySelectorAll<HTMLButtonElement>('[data-menu-trigger]')];
}

function menuFor(trigger: HTMLButtonElement): HTMLElement | null {
  return document.getElementById(trigger.getAttribute('aria-controls') ?? '');
}

function setOpen(trigger: HTMLButtonElement, open: boolean): void {
  const menu = menuFor(trigger);
  trigger.setAttribute('aria-expanded', String(open));
  if (menu === null) return;
  // A panel marked data-collapse is only collapsible at narrow widths, and the
  // header nav is one. Using the `hidden` attribute on it would hide the
  // whole navigation from screen readers on desktop, where it is plainly
  // visible; a data attribute lets CSS decide per breakpoint instead.
  if (menu.dataset.collapse === undefined) menu.hidden = !open;
  else menu.dataset.open = String(open);
}

/**
 * Shut every dropdown.
 *
 * Exported because a menu whose contents are built elsewhere still has to close
 * the way the ones in the markup do. The company switcher fills itself in from
 * the API, and its one row that acts without navigating away (the company
 * already on screen) would otherwise leave the panel hanging open.
 */
export function closeMenus(): void {
  for (const trigger of triggers()) setOpen(trigger, false);
  const merFilter = document.querySelector<HTMLInputElement>('[data-mer-filter]');
  if (merFilter !== null && merFilter.value !== '') {
    merFilter.value = '';
    merFilter.dispatchEvent(new Event('input'));
  }
}

/**
 * Open the company switcher in the header from somewhere else on the page.
 *
 * The switcher is one control in one place, which is the whole reason the five
 * per-page pickers were removed. A page that has its own reason to offer the
 * switch (the dashboard says which company it is showing, and «Bytt selskap»
 * belongs next to that) therefore points at the real control rather than
 * growing a second one, and the trigger is focused so the keyboard lands in the
 * menu it just opened.
 *
 * The event has to stop here, and that is not a detail: the caller is a button
 * *outside* the menu, so the click that opens the panel goes on to reach the
 * dismiss-on-click-outside listener below, which closes it again in the same
 * tick. The menu opened and shut so fast that the button looked dead.
 */
export function openCompanyMenu(event?: Event): void {
  event?.stopPropagation();
  const trigger = document.querySelector<HTMLButtonElement>('[data-company-trigger]');
  if (trigger === null) return;
  closeMenus();
  // On a narrow screen the switcher itself is inside the collapsed navigation
  // panel, so opening its dropdown alone would reveal nothing at all. Open
  // whatever contains it first, from the markup rather than by name, so this
  // keeps working if the header is rearranged.
  const panel = trigger.closest<HTMLElement>('[data-collapse]');
  if (panel !== null) {
    const opener = triggers().find((item) => item.getAttribute('aria-controls') === panel.id);
    if (opener !== undefined) setOpen(opener, true);
  }
  setOpen(trigger, true);
  trigger.focus();
}

/**
 * The header menus: one dropdown per trigger, plus the mobile panel.
 *
 * Both are plain buttons with `aria-expanded`, so they work from the keyboard
 * and announce their state. Everything closes on Escape and on a click that
 * lands outside: the two things people expect and libraries usually forget.
 */
export function initNav(): void {
  for (const trigger of triggers()) {
    if (trigger.dataset.navBound === 'true') continue;
    trigger.dataset.navBound = 'true';
    setOpen(trigger, false);
    trigger.addEventListener('click', (event) => {
      event.stopPropagation();
      const willOpen = trigger.getAttribute('aria-expanded') !== 'true';
      for (const other of triggers()) {
        if (other === trigger) continue;
        // Never close a panel that contains the trigger being used: on mobile
        // the Funksjoner dropdown lives inside the nav panel, and closing its
        // own container would make the menu impossible to open.
        const menu = menuFor(other);
        if (menu !== null && menu.contains(trigger)) continue;
        setOpen(other, false);
      }
      setOpen(trigger, willOpen);
    });
  }

  if (!navDocumentListenersBound) {
    navDocumentListenersBound = true;
    document.addEventListener('click', (event) => {
      const target = event.target;
      if (target instanceof Node) {
        // A click inside an open menu is navigation, not dismissal.
        const insideMenu = [...document.querySelectorAll('[data-menu]')].some((menu) =>
          menu.contains(target),
        );
        if (insideMenu) return;
      }
      closeMenus();
    });

    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      const open = triggers().find((trigger) => trigger.getAttribute('aria-expanded') === 'true');
      if (open === undefined) return;
      closeMenus();
      open.focus();
    });
  }

  initMerFilter();
  initQuickNavPalette();
}

/** Live keyword filtering and mobile accordion inside the signed-in «Mer» module menu. */
function initMerFilter(): void {
  const input = document.querySelector<HTMLInputElement>('[data-mer-filter]');
  const container = document.getElementById('meny-mer');
  if (input === null || container === null) return;
  if (container.dataset.merBound === 'true') return;
  container.dataset.merBound = 'true';
  const empty = container.querySelector<HTMLElement>('[data-mer-empty]');
  const groups = [...container.querySelectorAll<HTMLElement>('[data-mer-group]')];
  const specialtyDetails = container.querySelector<HTMLDetailsElement>('[data-mer-specialty]');
  const specialtyGrid = container.querySelector<HTMLElement>('[data-mer-specialty-grid]');
  const specialtyCount = container.querySelector<HTMLElement>('[data-mer-specialty-count]');

  function setGroupOpen(group: HTMLElement, open: boolean): void {
    group.dataset.merOpen = String(open);
    const toggle = group.querySelector<HTMLButtonElement>('[data-mer-group-toggle]');
    toggle?.setAttribute('aria-expanded', String(open));
  }

  for (const group of groups) {
    const toggle = group.querySelector<HTMLButtonElement>('[data-mer-group-toggle]');
    toggle?.addEventListener('click', (event) => {
      event.stopPropagation();
      const currentlyOpen = group.dataset.merOpen === 'true';
      setGroupOpen(group, !currentlyOpen);
    });
  }

  // Focus the filter gently when opening on wide desktop viewports.
  const trigger = document.querySelector<HTMLButtonElement>('[aria-controls="meny-mer"]');
  trigger?.addEventListener('click', () => {
    if (trigger.getAttribute('aria-expanded') === 'true' && window.innerWidth >= 992) {
      window.requestAnimationFrame(() => input.focus());
    }
  });

  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    const tokens = q === '' ? [] : q.split(/\s+/).filter(Boolean);
    const filtering = tokens.length > 0;
    let shownCount = 0;

    for (const group of groups) {
      const rows = [...group.querySelectorAll<HTMLElement>('[data-mer-row]')];
      let groupVisible = 0;
      for (const row of rows) {
        const hay = (row.dataset.merSearch ?? row.textContent ?? '').toLowerCase();
        const match = tokens.every((token) => hay.includes(token));
        row.hidden = !match;
        if (match) groupVisible += 1;
      }
      group.hidden = groupVisible === 0;
      const countText = String(filtering ? groupVisible : rows.length);
      for (const countEl of group.querySelectorAll<HTMLElement>(
        '[data-mer-group-count], [data-mer-desktop-count]',
      )) {
        countEl.textContent = countText;
      }
      if (filtering) {
        if (groupVisible > 0) setGroupOpen(group, true);
      } else {
        setGroupOpen(group, group.dataset.merDefaultOpen === 'true');
      }
      shownCount += groupVisible;
    }

    if (specialtyDetails !== null && specialtyGrid !== null) {
      const specRows = [...specialtyGrid.querySelectorAll<HTMLElement>('[data-mer-row]')];
      let specVisible = 0;
      for (const row of specRows) {
        const hay = (row.dataset.merSearch ?? row.textContent ?? '').toLowerCase();
        const match = tokens.every((token) => hay.includes(token));
        row.hidden = !match;
        if (match) specVisible += 1;
      }
      specialtyDetails.hidden = specVisible === 0;
      if (specialtyCount !== null) {
        specialtyCount.textContent = String(filtering ? specVisible : specRows.length);
      }
      if (filtering) {
        if (specVisible > 0) specialtyDetails.open = true;
      } else {
        specialtyDetails.open = false;
      }
      shownCount += specVisible;
    }

    if (empty !== null) empty.hidden = shownCount > 0;
  });
}

function bindQuickNavTriggers(): void {
  if (openQuickNavDialog === null) return;
  const open = openQuickNavDialog;
  for (const button of document.querySelectorAll<HTMLButtonElement>('[data-quicknav-trigger]')) {
    if (button.dataset.quicknavBound === 'true') continue;
    button.dataset.quicknavBound = 'true';
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      open();
    });
  }
}

/** Global Cmd/Ctrl+K quick-jump palette for signed-in users. */
function initQuickNavPalette(): void {
  if (quickNavBound) {
    bindQuickNavTriggers();
    return;
  }
  const dialog = document.getElementById('hurtigmeny') as HTMLDialogElement | null;
  if (dialog === null) return;
  const input = dialog.querySelector<HTMLInputElement>('[data-quicknav-input]');
  const list = dialog.querySelector<HTMLElement>('[data-quicknav-list]');
  const empty = dialog.querySelector<HTMLElement>('[data-quicknav-empty]');
  const countNote = dialog.querySelector<HTMLElement>('[data-quicknav-count]');
  if (input === null || list === null || empty === null) return;
  quickNavBound = true;

  let activeIndex = 0;
  let currentMatches: NavModuleItem[] = [];

  function paintSelection(): void {
    const rows = list!.querySelectorAll<HTMLAnchorElement>('[data-quicknav-row]');
    rows.forEach((row, index) => {
      const selected = index === activeIndex;
      row.dataset.selected = String(selected);
      if (selected) row.scrollIntoView({ block: 'nearest' });
    });
  }

  function render(query: string): void {
    const visibleItems = isKiAvailable()
      ? ALL_QUICK_NAV_ITEMS
      : ALL_QUICK_NAV_ITEMS.filter((item) => !item.kiOnly);
    const allMatches = filterQuickNav(visibleItems, query);
    currentMatches = allMatches.slice(0, 12);
    activeIndex = 0;
    list!.replaceChildren();
    empty!.hidden = currentMatches.length > 0;
    if (countNote !== null) {
      if (allMatches.length > 12) {
        countNote.textContent = t(
          `Viser 12 av ${allMatches.length}. Skriv for å filtrere`,
          `Showing 12 of ${allMatches.length}. Type to filter`,
        );
        countNote.hidden = false;
      } else {
        countNote.textContent = '';
        countNote.hidden = true;
      }
    }
    for (const [index, item] of currentMatches.entries()) {
      const a = document.createElement('a');
      a.className = 'quicknav-row';
      a.href = item.href;
      a.dataset.quicknavRow = '1';
      a.dataset.selected = String(index === 0);

      const label = document.createElement('span');
      label.className = 'quicknav-label';
      label.textContent = displayNavLabel(item);

      const group = document.createElement('span');
      group.className = 'quicknav-group';
      group.textContent = displayNavGroup(item);

      a.append(label, group);
      if (item.href === '/tilbakemelding/' && shouldShowFeedbackFab(window.location.pathname)) {
        a.addEventListener('click', (event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          dialog!.close();
          if (!openFeedbackDialog()) window.location.href = item.href;
        });
      }
      a.addEventListener('mouseenter', () => {
        activeIndex = index;
        paintSelection();
      });
      list!.append(a);
    }
  }

  function openPalette(): void {
    if (!isQuickNavAllowed(document.documentElement.dataset)) return;
    closeMenus();
    input!.value = '';
    render('');
    if (!dialog!.open) dialog!.showModal();
    input!.focus();
  }

  openQuickNavDialog = openPalette;
  bindQuickNavTriggers();

  dialog.querySelector('[data-quicknav-close]')?.addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });

  input.addEventListener('input', () => render(input.value));
  input.addEventListener('keydown', (event) => {
    if (currentMatches.length === 0) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      activeIndex = (activeIndex + 1) % currentMatches.length;
      paintSelection();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      activeIndex = (activeIndex - 1 + currentMatches.length) % currentMatches.length;
      paintSelection();
    } else if (event.key === 'Enter') {
      const chosen = currentMatches[activeIndex];
      if (chosen !== undefined) {
        event.preventDefault();
        if (chosen.href === '/tilbakemelding/' && shouldShowFeedbackFab(window.location.pathname)) {
          dialog.close();
          if (openFeedbackDialog()) return;
        }
        window.location.href = chosen.href;
      }
    }
  });

  document.addEventListener('keydown', (event) => {
    if (!isQuickNavAllowed(document.documentElement.dataset)) return;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      if (dialog.open) dialog.close();
      else openPalette();
    }
  });
}

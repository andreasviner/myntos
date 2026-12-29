/**
 * Tab navigation and URL-hash anchor routing for `/konto/`.
 */

import { el, show } from '../dom';

export type KontoTab = 'sikkerhet' | 'enheter' | 'slett';

const SCROLLABLE_TARGETS = new Set([
  'profil-navn-kort',
  'epost-kort',
  'epost-bytte-kort',
  'fristpaminnelser-epost',
  'innloggingsmater',
  'sprak-kort',
  'mottak-pref-kort',
  'tofaktor',
  'passnokler',
  'innlogginger',
  'mobilenheter',
  'slettede',
]);

/** Map a `/konto/#…` URL hash to the tab panel that owns it. */
export function kontoTabForHash(rawHash: string): KontoTab | null {
  const key = rawHash.replace(/^#/, '').toLowerCase();
  switch (key) {
    case 'sikkerhet':
    case 'profil':
    case 'profil-navn-kort':
    case 'epost':
    case 'epost-kort':
    case 'epost-bytte-kort':
    case 'fristpaminnelser':
    case 'fristpaminnelser-epost':
    case 'innloggingsmater':
    case 'sprak':
    case 'sprak-kort':
    case 'mottak-pref-kort':
    case 'bokforing':
    case 'tofaktor':
    case 'passnokler':
      return 'sikkerhet';
    case 'enheter':
    case 'innlogginger':
    case 'mobilenheter':
      return 'enheter';
    case 'slett':
    case 'sletting':
    case 'slettede':
    case 'konto':
      return 'slett';
    default:
      return null;
  }
}

/** True when a URL hash targets a specific card inside a `/konto/` tab panel. */
export function isScrollableKontoTarget(rawHash: string): boolean {
  return SCROLLABLE_TARGETS.has(rawHash.replace(/^#/, '').toLowerCase());
}

/** Wire tab clicks, arrow/Home/End keyboard navigation, and `hashchange` sync. */
export function mountKontoTabs(): {
  setTab(
    tab: KontoTab,
    options?: { updateHash?: boolean; focusTab?: boolean; scrollTarget?: string },
  ): void;
} {
  const kontoTabLinks = Array.from(
    document.querySelectorAll<HTMLAnchorElement>('[data-konto-tab]'),
  );
  const kontoPanels: Record<KontoTab, HTMLElement> = {
    sikkerhet: el<HTMLElement>('#panel-sikkerhet'),
    enheter: el<HTMLElement>('#panel-enheter'),
    slett: el<HTMLElement>('#panel-slett'),
  };

  function setTab(
    tab: KontoTab,
    options: { updateHash?: boolean; focusTab?: boolean; scrollTarget?: string } = {},
  ): void {
    for (const link of kontoTabLinks) {
      const selected = link.dataset.kontoTab === tab;
      link.setAttribute('aria-selected', String(selected));
      link.tabIndex = selected ? 0 : -1;
    }
    show(kontoPanels.sikkerhet, tab === 'sikkerhet');
    show(kontoPanels.enheter, tab === 'enheter');
    show(kontoPanels.slett, tab === 'slett');

    if (options.updateHash === true) {
      const nextHash = `#${tab}`;
      if (window.location.hash !== nextHash) {
        try {
          window.history.replaceState(
            null,
            '',
            `${window.location.pathname}${window.location.search}${nextHash}`,
          );
        } catch {
          // Restricted history contexts still switch tabs cleanly.
        }
      }
    }
    if (options.focusTab === true) {
      kontoTabLinks.find((link) => link.dataset.kontoTab === tab)?.focus();
    }
    if (options.scrollTarget !== undefined && isScrollableKontoTarget(options.scrollTarget)) {
      const key = options.scrollTarget.replace(/^#/, '').toLowerCase();
      const node = document.getElementById(key);
      if (node !== null && !node.hidden) {
        node.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }
  }

  for (const link of kontoTabLinks) {
    link.addEventListener('click', (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
        return;
      }
      event.preventDefault();
      const tab = link.dataset.kontoTab as KontoTab | undefined;
      if (tab !== undefined) setTab(tab, { updateHash: true });
    });

    link.addEventListener('keydown', (event) => {
      const index = kontoTabLinks.indexOf(link);
      if (index === -1) return;
      let nextIndex: number | null = null;
      if (event.key === 'ArrowRight') nextIndex = (index + 1) % kontoTabLinks.length;
      else if (event.key === 'ArrowLeft')
        nextIndex = (index - 1 + kontoTabLinks.length) % kontoTabLinks.length;
      else if (event.key === 'Home') nextIndex = 0;
      else if (event.key === 'End') nextIndex = kontoTabLinks.length - 1;
      if (nextIndex === null) return;
      event.preventDefault();
      const targetTab = kontoTabLinks[nextIndex]?.dataset.kontoTab as KontoTab | undefined;
      if (targetTab !== undefined) setTab(targetTab, { updateHash: true, focusTab: true });
    });
  }

  window.addEventListener('hashchange', () => {
    const next = kontoTabForHash(window.location.hash);
    if (next !== null) setTab(next, { scrollTarget: window.location.hash });
  });

  setTab(kontoTabForHash(window.location.hash) ?? 'sikkerhet', {
    scrollTarget: window.location.hash,
  });

  return { setTab };
}

/**
 * Searchable STYRK-98 (Yrkeskatalogen, SSB Klass 145) occupation picker for `/lonn/`.
 *
 * Uses lazy-loaded `yrkeskoder.json` via `../yrkeskoder`. Never fabricates a
 * default code: empty input stays `null` (required before A-melding submission).
 * Shows a calm verification notice whenever the selected code is the legacy
 * `1120105` ("Fylkesmann/statsforvalter") default.
 */

import { el, show } from '../dom';
import { t } from '../i18n';
import {
  LEGACY_DEFAULT_OCCUPATION_CODE,
  formatOccupationLabel,
  loadOccupations,
  searchOccupations,
  type Occupation,
} from '../yrkeskoder';

export interface OccupationPicker {
  setCode(code: string | null): void;
  getCode(): string;
  hasUnselectedSearchText(): boolean;
  closeResults(): void;
}

export function createOccupationPicker(): OccupationPicker {
  const hiddenInput = el<HTMLInputElement>('#af-occ');
  const searchInput = el<HTMLInputElement>('#af-occ-search');
  const resultsList = el<HTMLUListElement>('#af-occ-results');
  const selectedBox = el<HTMLDivElement>('#af-occ-selected');
  const selectedLabel = el<HTMLSpanElement>('#af-occ-selected-label');
  const clearBtn = el<HTMLButtonElement>('#af-occ-clear');
  const legacyWarn = el<HTMLParagraphElement>('#af-occ-legacy-warn');

  let occupations: readonly Occupation[] | null = null;
  let currentMatches: Occupation[] = [];
  let activeIndex = -1;
  let loadSeq = 0;

  function syncLegacyWarning(code: string): void {
    show(legacyWarn, code === LEGACY_DEFAULT_OCCUPATION_CODE);
  }

  function renderSelected(code: string): void {
    hiddenInput.value = code;
    if (code) {
      selectedLabel.textContent = formatOccupationLabel(code, occupations);
      show(selectedBox, true);
    } else {
      selectedLabel.textContent = '';
      show(selectedBox, false);
    }
    syncLegacyWarning(code);
  }

  function closeResults(): void {
    currentMatches = [];
    activeIndex = -1;
    resultsList.replaceChildren();
    show(resultsList, false);
    searchInput.setAttribute('aria-expanded', 'false');
    searchInput.removeAttribute('aria-activedescendant');
  }

  function selectOccupation(occ: Occupation): void {
    renderSelected(occ.code);
    searchInput.value = '';
    closeResults();
  }

  function highlightActive(): void {
    const buttons = resultsList.querySelectorAll<HTMLButtonElement>('button[role="option"]');
    buttons.forEach((btn, idx) => {
      const active = idx === activeIndex;
      btn.setAttribute('aria-selected', String(active));
      btn.classList.toggle('is-active', active);
      if (active) {
        searchInput.setAttribute('aria-activedescendant', btn.id);
        btn.scrollIntoView({ block: 'nearest' });
      }
    });
    if (activeIndex < 0) {
      searchInput.removeAttribute('aria-activedescendant');
    }
  }

  function renderMatches(matches: Occupation[], query: string): void {
    currentMatches = matches;
    activeIndex = matches.length > 0 ? 0 : -1;
    if (matches.length === 0) {
      const li = document.createElement('li');
      li.className = 'occ-empty';
      li.textContent = t(
        `Ingen yrker funnet for «${query}». Prøv et kortere søkeord eller en 7-sifret kode.`,
        `No occupations found for "${query}". Try a shorter keyword or a 7-digit code.`,
      );
      resultsList.replaceChildren(li);
      show(resultsList, true);
      searchInput.setAttribute('aria-expanded', 'true');
      searchInput.removeAttribute('aria-activedescendant');
      return;
    }

    resultsList.replaceChildren(
      ...matches.map((occ, idx) => {
        const li = document.createElement('li');
        li.setAttribute('role', 'presentation');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.tabIndex = -1;
        btn.id = `af-occ-opt-${idx}`;
        btn.className = 'occ-option';
        btn.setAttribute('role', 'option');
        btn.setAttribute('aria-selected', String(idx === 0));
        if (idx === 0) btn.classList.add('is-active');

        const codeSpan = document.createElement('span');
        codeSpan.className = 'occ-option-code';
        codeSpan.textContent = occ.code;

        const nameSpan = document.createElement('span');
        nameSpan.className = 'occ-option-name';
        nameSpan.textContent = occ.name;

        btn.append(codeSpan, nameSpan);
        btn.addEventListener('mousedown', (ev) => {
          ev.preventDefault();
          selectOccupation(occ);
        });
        btn.addEventListener('click', () => {
          selectOccupation(occ);
        });
        li.append(btn);
        return li;
      }),
    );
    show(resultsList, true);
    searchInput.setAttribute('aria-expanded', 'true');
    highlightActive();
  }

  async function ensureLoaded(): Promise<readonly Occupation[]> {
    if (occupations !== null) return occupations;
    const list = await loadOccupations();
    occupations = list;
    return list;
  }

  function runSearch(): void {
    const query = searchInput.value.trim();
    if (!query) {
      closeResults();
      return;
    }
    const seq = ++loadSeq;
    void ensureLoaded()
      .then((list) => {
        if (seq !== loadSeq) return;
        const currentQuery = searchInput.value.trim();
        if (!currentQuery) {
          closeResults();
          return;
        }
        renderMatches(searchOccupations(list, currentQuery, 25), currentQuery);
      })
      .catch(() => {
        if (seq !== loadSeq) return;
        const li = document.createElement('li');
        li.className = 'occ-empty';
        li.textContent = t(
          'Klarte ikke å laste yrkeslisten. Du kan skrive inn en 7-sifret STYRK-98-kode direkte.',
          'Could not load the occupation list. You can enter a 7-digit STYRK-98 code directly.',
        );
        resultsList.replaceChildren(li);
        show(resultsList, true);
        searchInput.setAttribute('aria-expanded', 'true');
        searchInput.removeAttribute('aria-activedescendant');
      });
  }

  searchInput.addEventListener('input', runSearch);
  searchInput.addEventListener('focus', () => {
    if (searchInput.value.trim()) runSearch();
  });
  searchInput.addEventListener('blur', () => {
    // Allow direct 7-digit code typing without requiring a dropdown click.
    const raw = searchInput.value.trim();
    if (/^\d{7}$/.test(raw)) {
      renderSelected(raw);
      searchInput.value = '';
    }
    closeResults();
  });
  searchInput.addEventListener('keydown', (ev) => {
    if (resultsList.hidden) return;
    if (ev.key === 'ArrowDown') {
      ev.preventDefault();
      if (currentMatches.length > 0) {
        activeIndex = (activeIndex + 1) % currentMatches.length;
        highlightActive();
      }
    } else if (ev.key === 'ArrowUp') {
      ev.preventDefault();
      if (currentMatches.length > 0) {
        activeIndex = (activeIndex - 1 + currentMatches.length) % currentMatches.length;
        highlightActive();
      }
    } else if (ev.key === 'Enter' && activeIndex >= 0 && currentMatches[activeIndex]) {
      ev.preventDefault();
      selectOccupation(currentMatches[activeIndex]!);
    } else if (ev.key === 'Escape') {
      ev.preventDefault();
      closeResults();
    }
  });

  clearBtn.addEventListener('click', () => {
    renderSelected('');
    searchInput.value = '';
    closeResults();
    searchInput.focus();
  });

  return {
    setCode(code: string | null): void {
      const clean = (code ?? '').trim();
      searchInput.value = '';
      closeResults();
      renderSelected(clean);
      if (clean && occupations === null) {
        void ensureLoaded()
          .then((list) => {
            if (hiddenInput.value === clean) {
              selectedLabel.textContent = formatOccupationLabel(clean, list);
            }
          })
          .catch(() => undefined);
      }
    },
    getCode(): string {
      const rawSearch = searchInput.value.trim();
      if (/^\d{7}$/.test(rawSearch)) {
        renderSelected(rawSearch);
        searchInput.value = '';
      }
      return hiddenInput.value.trim();
    },
    hasUnselectedSearchText(): boolean {
      const rawSearch = searchInput.value.trim();
      return rawSearch !== '' && !/^\d{7}$/.test(rawSearch);
    },
    closeResults,
  };
}

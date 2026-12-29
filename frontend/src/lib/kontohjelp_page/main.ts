/**
 * Client-side controller for `/kontohjelp/` (Kontohjelp & help center).
 *
 * Extracted from `kontohjelp.astro` so the page stays modular and the quick-
 * prompt language resolution can be regression-tested cleanly in Vitest.
 */

import {
  getCompanyKontohjelp,
  getPublicKontohjelp,
  type Company,
  type KontohjelpResponse,
  type KontohjelpScenario,
} from '../api';
import { createRequestSequence } from '../async_guards';
import { reportUnexpectedError } from '../clienterrors';
import { currentCompany, loadCompanies } from '../company';
import { createNode, el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { isEnglish, t } from '../i18n';
import { mountComposer } from '../ki_conversation/composer';
import type { Conversation } from '../ki_conversation/conversation';
import { mountKiInputs, type KiInputs } from '../kiinput';
import {
  OFFLINE_GLOSSARY,
  parseHelpFrontmatter,
  renderMarkdownToFragment,
  searchOfflineScenarios,
} from '../kontohjelp';
import { safeInternalPath } from '../links';
import { createLoaderElement } from '../mascot';
import { canInCompany, loadSession } from '../session';
import {
  copyAccountNumber,
  renderAccounts,
  renderCompanyBadges,
  renderGlossary,
  renderInstantHits,
  renderScenarios,
} from './render';

type TabId = 'scenario' | 'konto' | 'ordbok';

/**
 * Resolve the search/AI query for a `/kontohjelp/` quick-prompt chip.
 *
 * In English mode, use the visible translated chip label (so the input box,
 * search status, help-article hits, and any KI question stay in English instead
 * of injecting Norwegian `data-kh-example` strings). In Norwegian mode, keep
 * the concise `data-kh-example` query (e.g. `ehf` instead of `EHF e-faktura`).
 */
export function resolveQuickPromptQuery(
  button: Pick<HTMLElement, 'textContent'> & { dataset: { khExample?: string } },
  english: boolean = isEnglish(),
): string {
  if (english) return (button.textContent ?? '').trim();
  return (button.dataset.khExample ?? button.textContent ?? '').trim();
}

export function initKontohjelpPage(): void {
  const amaForm = el<HTMLFormElement>('#kh-ama-form');
  const amaInput = el<HTMLTextAreaElement>('#kh-ama-input');
  const amaSendBtn = el<HTMLButtonElement>('#kh-ama-send');
  const amaZone = el<HTMLElement>('#kh-ama-zone');
  const amaMessages = el<HTMLElement>('#kh-ama-messages');
  const amaError = el<HTMLParagraphElement>('#kh-ama-error');
  const amaResetBtn = el<HTMLButtonElement>('#kh-ama-reset');
  const amaCompanyTag = el<HTMLElement>('#kh-ama-company-tag');
  const kiOffNote = el<HTMLParagraphElement>('#kh-ki-off-note');

  const instantSection = el<HTMLElement>('#kh-instant');
  const instantHits = el<HTMLElement>('#kh-instant-hits');
  const statusEl = el<HTMLElement>('#kh-status');
  const clearBtn = el<HTMLButtonElement>('#kh-nullstill');

  const explorerSection = el<HTMLElement>('#kh-explorer');
  const explorerCloseBtn = el<HTMLButtonElement>('#kh-explorer-close');
  const searchInput = el<HTMLInputElement>('#kh-sok');
  const companyBar = el<HTMLElement>('#kh-company-bar');
  const companyNameEl = el<HTMLElement>('#kh-company-name');
  const companyBadgesEl = el<HTMLElement>('#kh-company-badges');
  const companyToggle = el<HTMLInputElement>('#kh-company-toggle');
  const formFilterWrap = el<HTMLElement>('#kh-form-filter');

  const scenarioList = el<HTMLElement>('#kh-scenario-liste');
  const scenarioMoreWrap = el<HTMLElement>('#kh-scenario-more-wrap');
  const scenarioMoreBtn = el<HTMLButtonElement>('#kh-scenario-more');
  const accountList = el<HTMLElement>('#kh-konto-liste');
  const glossaryList = el<HTMLElement>('#kh-ordbok-liste');

  const articleSearchInput = el<HTMLInputElement>('#kh-artikkel-sok');
  const articleAreaSelect = el<HTMLSelectElement>('#kh-area-select');
  const articlesList = el<HTMLElement>('#kh-artikler-liste');
  const articlesMoreWrap = el<HTMLElement>('#kh-areas-more-wrap');
  const showAllAreasBtn = el<HTMLButtonElement>('#kh-show-all-areas');
  const articlesEmpty = el<HTMLElement>('#kh-artikler-tom');
  const articlesSection = el<HTMLElement>('#hjelpeartikler');
  const articleReader = el<HTMLElement>('#kh-artikkel-leser');
  const articleCloseBtn = el<HTMLButtonElement>('#kh-artikkel-lukk');
  const articleRawLink = el<HTMLAnchorElement>('#kh-artikkel-raw');
  const articleTitleEl = el<HTMLElement>('#kh-artikkel-tittel');
  const articleBodyEl = el<HTMLElement>('#kh-artikkel-kropp');

  const countScenario = el<HTMLElement>('#kh-count-scenario');
  const countKonto = el<HTMLElement>('#kh-count-konto');
  const countOrdbok = el<HTMLElement>('#kh-count-ordbok');
  const countArtikler = el<HTMLElement>('#kh-count-artikler');

  const tabButtons = [...document.querySelectorAll<HTMLButtonElement>('[data-kh-tab]')];
  const formButtons = [...document.querySelectorAll<HTMLButtonElement>('[data-kh-form]')];
  const classButtons = [...document.querySelectorAll<HTMLButtonElement>('[data-kh-class]')];

  let activeCompany: Company | null = null;
  let kiInputs: KiInputs | null = null;
  let conversation: Conversation | null = null;
  let useCompanyContext = false;
  let activeTab: TabId | null = null;
  let showAllScenarios = false;
  let showAllArticleAreas = false;
  let selectedForm: '' | 'AS' | 'ENK' = '';
  let selectedAccountClass = '';
  let selectedArticleArea = '';
  const expandedGroups = new Set<string>();
  let lastResponse: KontohjelpResponse | null = null;
  let lastScenarios: readonly KontohjelpScenario[] = [];
  let debounceTimer: number | null = null;
  let activeRequestId = 0;

  function canUseLiveKi(): boolean {
    if (!isKiAvailable()) return false;
    if (activeCompany === null) return false;
    if (activeCompany.ki_enabled === false) return false;
    return canInCompany(activeCompany, 'ledger:write');
  }

  function setTab(tab: TabId | null, scrollIntoView = false): void {
    activeTab = tab;
    for (const btn of tabButtons) {
      const selected = tab !== null && btn.dataset.khTab === tab;
      btn.setAttribute('aria-selected', String(selected));
    }
    show(explorerSection, tab !== null);
    show(el('#kh-panel-scenario'), tab === 'scenario');
    show(el('#kh-panel-konto'), tab === 'konto');
    show(el('#kh-panel-ordbok'), tab === 'ordbok');
    if (tab !== null && scrollIntoView) {
      explorerSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  async function refreshSearch(queryOverride?: string): Promise<void> {
    const q = (queryOverride ?? (activeTab !== null ? searchInput.value : amaInput.value)).trim();
    const requestId = ++activeRequestId;

    let response: KontohjelpResponse | null = null;
    const companyId = useCompanyContext && activeCompany !== null ? activeCompany.id : null;
    try {
      if (companyId !== null) {
        response = await getCompanyKontohjelp(companyId, { q });
      } else {
        response = await getPublicKontohjelp({
          q,
          selskapsform: selectedForm === '' ? undefined : selectedForm,
        });
      }
    } catch {
      if (companyId !== null) {
        try {
          response = await getPublicKontohjelp({
            q,
            selskapsform: selectedForm === '' ? undefined : selectedForm,
          });
        } catch {
          response = null;
        }
      } else {
        response = null;
      }
    }

    if (requestId !== activeRequestId) return;

    const filtering = searchInput.value.trim() !== '' || amaInput.value.trim() !== '';
    const scenarioEls = { countScenario, scenarioList, scenarioMoreWrap, scenarioMoreBtn };
    const instantEls = { instantSection, instantHits, statusEl, clearBtn, articlesList };
    const instantOpts = {
      hasActiveTab: activeTab !== null,
      canUseLiveKi: canUseLiveKi(),
      onOpenArticle: (url: string, title: string) => void openHelpArticle(url, title),
    };

    if (response !== null) {
      lastResponse = response;
      lastScenarios = response.scenarios;
      if (response.company_context !== null && activeCompany !== null) {
        renderCompanyBadges(
          companyBadgesEl,
          activeCompany,
          response.company_context.active_account_count,
        );
      }
      renderScenarios(scenarioEls, response.scenarios, { filtering, showAllScenarios });
      renderAccounts({ countKonto, accountList }, response.accounts, selectedAccountClass);
      renderGlossary({ countOrdbok, glossaryList }, response.glossary);
      renderInstantHits(instantEls, q, response.scenarios, response.accounts, instantOpts);
    } else {
      const offlineScenarios = searchOfflineScenarios(q);
      lastScenarios = offlineScenarios;
      renderScenarios(scenarioEls, offlineScenarios, { filtering, showAllScenarios });
      renderAccounts({ countKonto, accountList }, [], selectedAccountClass);
      renderGlossary({ countOrdbok, glossaryList }, OFFLINE_GLOSSARY);
      renderInstantHits(instantEls, q, offlineScenarios, [], instantOpts);
    }
  }

  // --- Ask anything (shared KI conversation module) -------------------------

  const composer = mountComposer(amaForm, amaInput, () => void askKi());

  /** Loaded lazily on first question since most visitors only browse lookup tables. */
  async function openConversation(): Promise<Conversation> {
    if (conversation !== null) return conversation;
    const { mountConversation } = await import('../ki_conversation/styled');
    conversation ??= mountConversation({
      composer,
      send: amaSendBtn,
      sendLabel: () => t('Spør', 'Ask'),
      inputId: 'kontohjelp-ama',
      inputs: () => kiInputs,
      company: () => activeCompany ?? undefined,
      list: amaMessages,
      error: amaError,
      page: '/kontohjelp/',
      surface: 'help',
      compact: true,
      fullChat: el<HTMLAnchorElement>('#kh-ama-full'),
      onOpen: (open) => {
        amaCompanyTag.textContent = activeCompany?.name ?? '';
        show(amaZone, open);
      },
    });
    return conversation;
  }

  async function askKi(): Promise<void> {
    if (!canUseLiveKi()) {
      const words = composer.text;
      if (words === '') return;
      searchInput.value = words;
      articleSearchInput.value = words;
      filterArticleLinks();
      await refreshSearch(words);
      instantSection.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      return;
    }
    try {
      await (await openConversation()).ask();
    } catch (error) {
      reportUnexpectedError(error);
      show(amaZone, true);
      setStatus(
        amaError,
        t(
          'Fikk ikke lastet svarvisningen akkurat nå. Prøv igjen.',
          'Could not load the answer view just now. Try again.',
        ),
      );
    }
  }

  // --- Help articles (filtering + in-page reader) ---------------------------

  function filterArticleLinks(): void {
    const q = articleSearchInput.value.trim().toLowerCase();
    const tokens = q === '' ? [] : q.split(/\s+/).filter(Boolean);
    const filtering = selectedArticleArea !== '' || tokens.length > 0;
    let visibleCount = 0;
    let hiddenExtraGroups = 0;

    for (const groupEl of articlesList.querySelectorAll<HTMLElement>('[data-article-group]')) {
      const area = groupEl.dataset.articleGroup ?? '';
      const isExtraGroup = groupEl.dataset.articleGroupExtra === 'true';
      const areaMatches = selectedArticleArea === '' || selectedArticleArea === area;
      const expanded = expandedGroups.has(area) || filtering;
      let groupTotalMatched = 0;

      for (const li of groupEl.querySelectorAll<HTMLLIElement>('[data-article-row]')) {
        const link = li.querySelector<HTMLAnchorElement>('[data-open-article]');
        const hay = link?.dataset.articleSearch ?? '';
        const textMatches = areaMatches && tokens.every((tok) => hay.includes(tok));
        if (textMatches) groupTotalMatched += 1;
        const isExtra = li.dataset.articleExtra === 'true';
        const showRow = textMatches && (expanded || !isExtra);
        li.hidden = !showRow;
      }

      const hideForCollapse = isExtraGroup && !showAllArticleAreas && !filtering;
      if (hideForCollapse && groupTotalMatched > 0) hiddenExtraGroups += 1;
      groupEl.hidden = groupTotalMatched === 0 || hideForCollapse;
      const expandBtn = groupEl.querySelector<HTMLButtonElement>('[data-expand-group]');
      if (expandBtn !== null) {
        expandBtn.hidden = expanded || groupTotalMatched <= 5;
      }
      visibleCount += groupTotalMatched;
    }

    countArtikler.textContent = String(visibleCount);
    show(articlesMoreWrap, hiddenExtraGroups > 0);
    show(articlesEmpty, visibleCount === 0);
  }

  const articleSeq = createRequestSequence();
  async function openHelpArticle(url: string, fallbackTitle: string): Promise<void> {
    const safeUrl = safeInternalPath(url);
    if (safeUrl === null || !safeUrl.startsWith('/llms/help/') || !safeUrl.endsWith('.md')) return;
    const ticket = articleSeq.next();
    show(articleReader, true);
    articleTitleEl.textContent = fallbackTitle;
    articleRawLink.href = safeUrl;
    articleBodyEl.replaceChildren(
      createLoaderElement({
        variant: 'inline',
        size: 28,
        shadow: false,
        label: 'Laster hjelpeartikkel …',
      }),
    );
    articleReader.scrollIntoView({ behavior: 'smooth', block: 'start' });
    try {
      const res = await fetch(safeUrl, { credentials: 'same-origin' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const parsed = parseHelpFrontmatter(await res.text());
      if (!articleSeq.isCurrent(ticket) || articleReader.hidden) return;
      articleTitleEl.textContent = parsed.title || fallbackTitle;
      const bodyWithoutTitle = parsed.body.replace(/^#\s+[^\n]+\r?\n+/, '');
      articleBodyEl.replaceChildren(renderMarkdownToFragment(bodyWithoutTitle));
      for (const anchor of articleBodyEl.querySelectorAll<HTMLAnchorElement>('a[href]')) {
        const safeHref = safeInternalPath(anchor.getAttribute('href') ?? '');
        if (safeHref !== null && safeHref.startsWith('/llms/help/') && safeHref.endsWith('.md')) {
          anchor.addEventListener('click', (event) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            void openHelpArticle(safeHref, anchor.textContent || 'Hjelpeartikkel');
          });
        }
      }
    } catch {
      if (!articleSeq.isCurrent(ticket) || articleReader.hidden) return;
      articleBodyEl.replaceChildren(
        createNode('p', 'Kunne ikke laste hjelpeartikkelen.', 'kh-empty'),
      );
    }
  }

  // --- Event wiring ---------------------------------------------------------

  amaInput.addEventListener('input', () => {
    if (debounceTimer !== null) window.clearTimeout(debounceTimer);
    const val = amaInput.value.trim();
    if (val === '') {
      activeRequestId += 1;
      show(instantSection, false);
      return;
    }
    debounceTimer = window.setTimeout(() => {
      if (activeTab === null) {
        void refreshSearch(val);
      }
    }, 220);
  });

  amaResetBtn.addEventListener('click', () => {
    conversation?.clear();
    amaInput.focus();
  });

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-copy-konto]')) {
    const number = btn.dataset.copyKonto ?? '';
    btn.addEventListener('click', () => void copyAccountNumber(number, btn));
  }

  for (const btn of tabButtons) {
    btn.addEventListener('click', () => {
      const tab = btn.dataset.khTab as TabId | undefined;
      if (tab === undefined) return;
      if (activeTab === tab) {
        setTab(null);
      } else {
        show(instantSection, false);
        setTab(tab, true);
        if (lastResponse === null) void refreshSearch();
      }
    });
  }

  explorerCloseBtn.addEventListener('click', () => {
    setTab(null);
  });

  scenarioMoreBtn.addEventListener('click', () => {
    showAllScenarios = true;
    if (lastScenarios.length > 0) {
      renderScenarios(
        { countScenario, scenarioList, scenarioMoreWrap, scenarioMoreBtn },
        lastScenarios,
        {
          filtering: searchInput.value.trim() !== '' || amaInput.value.trim() !== '',
          showAllScenarios,
        },
      );
    }
  });

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-kh-example]')) {
    btn.addEventListener('click', () => {
      if (debounceTimer !== null) window.clearTimeout(debounceTimer);
      const query = resolveQuickPromptQuery(btn);
      composer.set(query);
      searchInput.value = query;
      setTab(null);
      void refreshSearch(query);
    });
  }

  for (const btn of formButtons) {
    btn.addEventListener('click', () => {
      selectedForm = (btn.dataset.khForm as '' | 'AS' | 'ENK') ?? '';
      for (const other of formButtons) {
        other.setAttribute('aria-pressed', String(other === btn));
      }
      void refreshSearch();
    });
  }

  for (const btn of classButtons) {
    btn.addEventListener('click', () => {
      selectedAccountClass = btn.dataset.khClass ?? '';
      for (const other of classButtons) {
        other.setAttribute('aria-pressed', String(other === btn));
      }
      if (lastResponse !== null) {
        renderAccounts({ countKonto, accountList }, lastResponse.accounts, selectedAccountClass);
      }
    });
  }

  searchInput.addEventListener('input', () => {
    if (debounceTimer !== null) window.clearTimeout(debounceTimer);
    debounceTimer = window.setTimeout(() => {
      void refreshSearch(searchInput.value);
    }, 160);
  });

  clearBtn.addEventListener('click', () => {
    amaInput.value = '';
    searchInput.value = '';
    show(instantSection, false);
    amaInput.focus();
    void refreshSearch('');
  });

  companyToggle.addEventListener('change', () => {
    useCompanyContext = companyToggle.checked && activeCompany !== null;
    show(formFilterWrap, !useCompanyContext);
    void refreshSearch();
  });

  articleSearchInput.addEventListener('input', () => {
    filterArticleLinks();
  });

  articleAreaSelect.addEventListener('change', () => {
    selectedArticleArea = articleAreaSelect.value;
    filterArticleLinks();
  });

  showAllAreasBtn.addEventListener('click', () => {
    showAllArticleAreas = true;
    filterArticleLinks();
  });

  for (const btn of document.querySelectorAll<HTMLButtonElement>('[data-expand-group]')) {
    btn.addEventListener('click', () => {
      const area = btn.dataset.expandGroup ?? '';
      if (area !== '') {
        expandedGroups.add(area);
        filterArticleLinks();
      }
    });
  }

  for (const link of articlesList.querySelectorAll<HTMLAnchorElement>('[data-open-article]')) {
    link.addEventListener('click', (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      void openHelpArticle(
        link.dataset.openArticle ?? link.getAttribute('href') ?? '',
        link.dataset.articleTitle ?? link.textContent ?? 'Hjelpeartikkel',
      );
    });
  }

  articleCloseBtn.addEventListener('click', () => {
    articleSeq.invalidate();
    show(articleReader, false);
    articlesSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });

  // Support deep links (?q=..., ?fane=scenario|konto|ordbok|artikler)
  const urlParams = new URLSearchParams(window.location.search);
  const initialQuery = urlParams.get('q');
  if (initialQuery !== null && initialQuery.trim() !== '') {
    composer.set(initialQuery.trim());
    searchInput.value = initialQuery.trim();
  }
  const initialTab = urlParams.get('fane');
  if (initialTab === 'scenario' || initialTab === 'konto' || initialTab === 'ordbok') {
    setTab(initialTab);
  } else if (initialTab === 'artikler') {
    window.requestAnimationFrame(() => {
      articlesSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  async function init(): Promise<void> {
    try {
      const session = await loadSession();
      if (session !== null) {
        const companies = await loadCompanies();
        const current = currentCompany(companies);
        if (current !== undefined) {
          activeCompany = current;
          useCompanyContext = true;
          companyNameEl.textContent = current.name;
          renderCompanyBadges(companyBadgesEl, current);
          companyToggle.checked = true;
          show(companyBar, true);
          show(formFilterWrap, false);

          if (canUseLiveKi()) {
            const companyId = current.id;
            kiInputs = mountKiInputs(() => companyId);
            await kiInputs.refresh();
          } else {
            for (const sel of ['[data-ki-attach]', '[data-ki-levels]', '[data-ki-hint]']) {
              const node = amaForm.querySelector<HTMLElement>(sel);
              if (node !== null) node.hidden = true;
            }
            kiOffNote.textContent =
              current.ki_enabled === false
                ? `KI er slått av for ${current.name}. Søkefeltet søker fortsatt i Kontohjelp og alle hjelpeartikler.`
                : 'Rollen din kan søke i Kontohjelp og hjelpeartikler, men ikke starte KI-chat.';
            show(kiOffNote, true);
          }
        }
      }
    } catch {
      // Signed out or offline: public lookup and help articles still work.
    }

    if (activeCompany === null) {
      const attach = amaForm.querySelector<HTMLElement>('[data-ki-attach]');
      if (attach !== null) attach.hidden = true;
    }

    await refreshSearch();
  }

  void init();
}

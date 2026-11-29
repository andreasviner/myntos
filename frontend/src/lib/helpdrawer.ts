/**
 * Contextual help slide-over drawer controller mounted from BaseLayout.
 *
 * Opens via the top-bar «? Hjelp» button or the bare `?` keyboard shortcut on
 * signed-in pages. Works instantaneously on open using build-time embedded
 * help-article metadata and offline route fallbacks, then enriches with
 * company-aware Kontohjelp results from `/api/v1/companies/{id}/kontohjelp`
 * (or public `/api/v1/kontohjelp` when no active company is set).
 */

import {
  getCompanyKontohjelp,
  getPublicKontohjelp,
  type KontohjelpAccount,
  type KontohjelpGlossaryTerm,
  type KontohjelpResponse,
  type KontohjelpScenario,
} from './api';
import { closeMenus } from './chrome';
import { show } from './dom';
import {
  appPathLabel,
  fallbackRouteHelp,
  normalizeRoutePath,
  parseHelpFrontmatter,
  renderMarkdownToFragment,
  searchOfflineScenarios,
  shouldHandleHelpShortcut,
  taxDeductibleLabel,
  type HelpArticleMeta,
} from './kontohjelp';
import { activeCompanyId } from './tenant';

const articleCache = new Map<string, string>();

function readEmbeddedArticles(): HelpArticleMeta[] {
  const node = document.querySelector<HTMLScriptElement>('script[data-page-help-articles]');
  if (node === null || node.textContent === null) return [];
  try {
    const parsed: unknown = JSON.parse(node.textContent);
    return Array.isArray(parsed) ? (parsed as HelpArticleMeta[]) : [];
  } catch {
    return [];
  }
}

async function copyAccountNumber(accountNumber: string, button: HTMLButtonElement): Promise<void> {
  const original = button.textContent ?? accountNumber;
  try {
    await navigator.clipboard.writeText(accountNumber);
    button.textContent = `Kopiert ${accountNumber}`;
    button.dataset.copied = 'true';
    window.setTimeout(() => {
      button.textContent = original;
      delete button.dataset.copied;
    }, 1500);
  } catch {
    // Clipboard unavailable (for example non-HTTPS context); ignore quietly.
  }
}

function buildScenarioCard(scenario: KontohjelpScenario): HTMLElement {
  const card = document.createElement('article');
  card.className = 'hjelp-kort';

  const top = document.createElement('div');
  top.className = 'hjelp-kort-topp';

  const title = document.createElement('h4');
  title.className = 'hjelp-kort-tittel';
  title.textContent = scenario.title;

  const kontoBtn = document.createElement('button');
  kontoBtn.type = 'button';
  kontoBtn.className = 'hjelp-konto-knapp';
  kontoBtn.textContent = `${scenario.recommended_account}`;
  kontoBtn.title = `Kopier kontonummer ${scenario.recommended_account} (${scenario.recommended_account_name})`;
  kontoBtn.setAttribute('aria-label', `Kopier konto ${scenario.recommended_account}`);
  kontoBtn.addEventListener('click', () => {
    void copyAccountNumber(scenario.recommended_account, kontoBtn);
  });

  top.append(title, kontoBtn);

  const kontoLine = document.createElement('p');
  kontoLine.className = 'hjelp-konto-navn';
  kontoLine.textContent = `${scenario.recommended_account} ${scenario.recommended_account_name}`;

  const summary = document.createElement('p');
  summary.className = 'hjelp-kort-tekst';
  summary.textContent = scenario.summary;

  const meta = document.createElement('div');
  meta.className = 'hjelp-kort-merker';

  const fradrag = document.createElement('span');
  fradrag.className = `hjelp-merke hjelp-merke-${scenario.tax_deductible}`;
  fradrag.textContent = taxDeductibleLabel(scenario.tax_deductible);
  meta.append(fradrag);

  if (scenario.in_company_chart === true) {
    const active = document.createElement('span');
    active.className = 'hjelp-merke hjelp-merke-ja';
    active.textContent = 'I din kontoplan';
    meta.append(active);
  } else if (scenario.in_company_chart === false) {
    const missing = document.createElement('span');
    missing.className = 'hjelp-merke hjelp-merke-delvis';
    missing.textContent = 'Ikke opprettet i kontoplanen';
    meta.append(missing);
  }

  const mva = document.createElement('p');
  mva.className = 'hjelp-kort-mva';
  const mvaLabel = document.createElement('strong');
  mvaLabel.textContent = 'MVA: ';
  mva.append(mvaLabel, document.createTextNode(scenario.vat_rule));

  card.append(top, kontoLine, summary, mva, meta);

  if (scenario.vat_note_for_company !== null) {
    const vatNote = document.createElement('p');
    vatNote.className = 'hjelp-kort-obs';
    vatNote.textContent = scenario.vat_note_for_company;
    card.append(vatNote);
  }

  const foot = document.createElement('div');
  foot.className = 'hjelp-kort-bunn';

  const ref = document.createElement('span');
  ref.className = 'hjelp-kort-lov';
  ref.textContent = scenario.legal_ref;

  const link = document.createElement('a');
  link.className = 'hjelp-kort-lenke';
  link.href = scenario.app_path;
  link.textContent = `${appPathLabel(scenario.app_path)} →`;

  foot.append(ref, link);
  card.append(foot);
  return card;
}

function buildCompactAccountRow(account: KontohjelpAccount): HTMLElement {
  const row = document.createElement('div');
  row.className = 'hjelp-konto-rad';

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'hjelp-konto-knapp';
  btn.textContent = account.number;
  btn.title = `Kopier ${account.number}`;
  btn.addEventListener('click', () => {
    void copyAccountNumber(account.number, btn);
  });

  const info = document.createElement('div');
  info.className = 'hjelp-konto-info';
  const name = document.createElement('span');
  name.className = 'hjelp-konto-beskrivelse';
  name.textContent = account.description;
  const sub = document.createElement('span');
  sub.className = 'hjelp-konto-klasse';
  sub.textContent = account.is_custom
    ? `${account.account_class} · Egen konto`
    : account.account_class;
  info.append(name, sub);

  row.append(btn, info);
  return row;
}

function buildCompactGlossaryRow(term: KontohjelpGlossaryTerm): HTMLElement {
  const box = document.createElement('div');
  box.className = 'hjelp-ord-rad';
  const title = document.createElement('strong');
  title.textContent = term.term;
  const def = document.createElement('p');
  def.textContent = term.short_definition;
  box.append(title, def);
  return box;
}

async function fetchKontohjelp(query: string, route: string): Promise<KontohjelpResponse | null> {
  const companyId = activeCompanyId();
  try {
    if (companyId !== null && document.documentElement.dataset.auth === 'inn') {
      return await getCompanyKontohjelp(companyId, { q: query, side: route });
    }
    return await getPublicKontohjelp({ q: query, side: route });
  } catch {
    try {
      return await getPublicKontohjelp({ q: query, side: route });
    } catch {
      return null;
    }
  }
}

export function initHelpDrawer(): void {
  const dialog = document.getElementById('hjelp-skuff') as HTMLDialogElement | null;
  if (dialog === null) return;

  const route = normalizeRoutePath(window.location.pathname);
  const fallback = fallbackRouteHelp(route);
  const embeddedArticles = readEmbeddedArticles();

  const pageTitleEl = dialog.querySelector<HTMLElement>('[data-hjelp-sidetittel]');
  const summaryEl = dialog.querySelector<HTMLElement>('[data-hjelp-oppsummering]');
  const searchInput = dialog.querySelector<HTMLInputElement>('[data-hjelp-sok]');
  const chipsWrap = dialog.querySelector<HTMLElement>('[data-hjelp-forslag]');
  const overviewPanel = dialog.querySelector<HTMLElement>('[data-hjelp-oversikt]');
  const resultsPanel = dialog.querySelector<HTMLElement>('[data-hjelp-resultater]');
  const resultsStatus = dialog.querySelector<HTMLElement>('[data-hjelp-status]');
  const routeScenariosWrap = dialog.querySelector<HTMLElement>('[data-hjelp-sidescenarioer]');
  const routeScenariosSection = dialog.querySelector<HTMLElement>('[data-hjelp-sidescenarioer-seksjon]');
  const articlesList = dialog.querySelector<HTMLElement>('[data-hjelp-artikler]');
  const readerPanel = dialog.querySelector<HTMLElement>('[data-hjelp-leser]');
  const readerTitle = dialog.querySelector<HTMLElement>('[data-hjelp-leser-tittel]');
  const readerBody = dialog.querySelector<HTMLElement>('[data-hjelp-leser-innhold]');
  const backButton = dialog.querySelector<HTMLButtonElement>('[data-hjelp-tilbake]');
  const closeButton = dialog.querySelector<HTMLButtonElement>('[data-hjelp-lukk]');

  if (
    pageTitleEl === null ||
    summaryEl === null ||
    searchInput === null ||
    chipsWrap === null ||
    overviewPanel === null ||
    resultsPanel === null ||
    resultsStatus === null ||
    routeScenariosWrap === null ||
    routeScenariosSection === null ||
    articlesList === null ||
    readerPanel === null ||
    readerTitle === null ||
    readerBody === null ||
    backButton === null ||
    closeButton === null
  ) {
    return;
  }

  let routeLoaded = false;
  let searchTimer: number | null = null;
  let activeRequestId = 0;

  pageTitleEl.textContent = fallback.pageTitle;
  summaryEl.textContent = fallback.summary;

  function renderArticleButtons(articles: readonly HelpArticleMeta[]): void {
    articlesList!.replaceChildren();
    if (articles.length === 0) {
      const empty = document.createElement('p');
      empty.className = 'hjelp-tom';
      empty.textContent = 'Se alle hjelpeartikler på Kontohjelp-siden.';
      articlesList!.append(empty);
      return;
    }
    for (const article of articles) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'hjelp-artikkel-knapp';
      const title = document.createElement('span');
      title.className = 'hjelp-artikkel-tittel';
      title.textContent = article.title;
      const desc = document.createElement('span');
      desc.className = 'hjelp-artikkel-tekst';
      desc.textContent = article.description;
      btn.append(title, desc);
      btn.addEventListener('click', () => {
        void openArticleReader(article.url, article.title);
      });
      articlesList!.append(btn);
    }
  }

  renderArticleButtons(embeddedArticles);

  chipsWrap.replaceChildren();
  for (const suggestion of fallback.suggestedQueries) {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'hjelp-chip';
    chip.textContent = suggestion;
    chip.addEventListener('click', () => {
      searchInput.value = suggestion;
      showOverviewMode();
      void runSearch(suggestion);
    });
    chipsWrap.append(chip);
  }

  function showOverviewMode(): void {
    show(readerPanel!, false);
    const hasQuery = searchInput!.value.trim() !== '';
    show(overviewPanel!, !hasQuery);
    show(resultsPanel!, hasQuery);
  }

  async function openArticleReader(url: string, fallbackTitle: string): Promise<void> {
    show(overviewPanel!, false);
    show(resultsPanel!, false);
    show(readerPanel!, true);
    readerTitle!.textContent = fallbackTitle;
    readerBody!.replaceChildren();
    const loading = document.createElement('p');
    loading.className = 'hjelp-tom';
    loading.textContent = 'Laster hjelpeartikkel …';
    readerBody!.append(loading);

    try {
      let raw = articleCache.get(url);
      if (raw === undefined) {
        const res = await fetch(url, { credentials: 'same-origin' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        raw = await res.text();
        articleCache.set(url, raw);
      }
      const parsed = parseHelpFrontmatter(raw);
      readerTitle!.textContent = parsed.title || fallbackTitle;
      readerBody!.replaceChildren(renderMarkdownToFragment(parsed.body));
      // Intercept links to other /llms/help/... articles so reading stays inside the drawer.
      for (const anchor of readerBody!.querySelectorAll<HTMLAnchorElement>('a[href]')) {
        const href = anchor.getAttribute('href') ?? '';
        if (href.startsWith('/llms/help/') && href.endsWith('.md')) {
          anchor.addEventListener('click', (event) => {
            event.preventDefault();
            void openArticleReader(href, anchor.textContent || 'Hjelpeartikkel');
          });
        }
      }
    } catch {
      readerBody!.replaceChildren();
      const err = document.createElement('p');
      err.className = 'hjelp-tom';
      err.textContent = 'Kunne ikke laste artikkelen akkurat nå.';
      readerBody!.append(err);
    }
  }

  function renderSearchResults(
    query: string,
    scenarios: readonly KontohjelpScenario[],
    accounts: readonly KontohjelpAccount[],
    glossary: readonly KontohjelpGlossaryTerm[],
  ): void {
    resultsPanel!.replaceChildren();
    const total = scenarios.length + accounts.length + glossary.length;
    resultsStatus!.textContent =
      total === 0
        ? `Ingen treff for «${query}». Prøv et kortere søkeord eller et kontonummer.`
        : `${scenarios.length} kontoforslag · ${accounts.length} kontoer · ${glossary.length} ord`;
    resultsPanel!.append(resultsStatus!);

    if (scenarios.length > 0) {
      const heading = document.createElement('h3');
      heading.className = 'hjelp-seksjon-tittel';
      heading.textContent = 'Hvilken konto?';
      resultsPanel!.append(heading);
      for (const item of scenarios.slice(0, 6)) {
        resultsPanel!.append(buildScenarioCard(item));
      }
    }

    if (accounts.length > 0) {
      const heading = document.createElement('h3');
      heading.className = 'hjelp-seksjon-tittel';
      heading.textContent = 'Kontoer (NS 4102)';
      resultsPanel!.append(heading);
      for (const acc of accounts.slice(0, 5)) {
        resultsPanel!.append(buildCompactAccountRow(acc));
      }
    }

    if (glossary.length > 0) {
      const heading = document.createElement('h3');
      heading.className = 'hjelp-seksjon-tittel';
      heading.textContent = 'Regnskapsordbok';
      resultsPanel!.append(heading);
      for (const term of glossary.slice(0, 3)) {
        resultsPanel!.append(buildCompactGlossaryRow(term));
      }
    }
  }

  async function runSearch(query: string): Promise<void> {
    const trimmed = query.trim();
    if (trimmed === '') {
      showOverviewMode();
      return;
    }
    const requestId = ++activeRequestId;
    show(readerPanel!, false);
    show(overviewPanel!, false);
    show(resultsPanel!, true);
    resultsStatus!.textContent = 'Søker …';

    const response = await fetchKontohjelp(trimmed, route);
    if (requestId !== activeRequestId) return;

    if (response !== null) {
      renderSearchResults(trimmed, response.scenarios, response.accounts, response.glossary);
    } else {
      const offline = searchOfflineScenarios(trimmed);
      renderSearchResults(trimmed, offline, [], []);
    }
  }

  async function loadRouteContextOnce(): Promise<void> {
    if (routeLoaded) return;
    routeLoaded = true;
    const response = await fetchKontohjelp('', route);
    const ctx = response?.route_context ?? null;
    if (ctx === null) return;
    pageTitleEl!.textContent = ctx.page_title;
    summaryEl!.textContent = ctx.summary;

    if (ctx.scenarios.length > 0) {
      routeScenariosWrap!.replaceChildren();
      for (const item of ctx.scenarios.slice(0, 4)) {
        routeScenariosWrap!.append(buildScenarioCard(item));
      }
      show(routeScenariosSection!, true);
    }
  }

  function openDrawer(): void {
    closeMenus();
    if (!dialog!.open) {
      dialog!.showModal();
    }
    showOverviewMode();
    void loadRouteContextOnce();
  }

  for (const trigger of document.querySelectorAll<HTMLButtonElement>('[data-help-trigger]')) {
    trigger.addEventListener('click', () => {
      openDrawer();
    });
  }

  closeButton.addEventListener('click', () => {
    dialog.close();
  });

  backButton.addEventListener('click', () => {
    showOverviewMode();
  });

  // Backdrop click closes the slide-over drawer.
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });

  searchInput.addEventListener('input', () => {
    if (searchTimer !== null) window.clearTimeout(searchTimer);
    const value = searchInput.value;
    if (value.trim() === '') {
      showOverviewMode();
      return;
    }
    searchTimer = window.setTimeout(() => {
      void runSearch(value);
    }, 180);
  });

  document.addEventListener('keydown', (event) => {
    if (document.documentElement.dataset.auth !== 'inn') return;
    if (dialog.open) return;
    // Never hijack `?` when another modal dialog is already open.
    if (document.querySelector('dialog[open]') !== null) return;
    if (!shouldHandleHelpShortcut(event)) return;
    event.preventDefault();
    openDrawer();
    searchInput.focus();
  });
}

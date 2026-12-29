/**
 * Contextual help slide-over drawer controller mounted from BaseLayout.
 *
 * Opens via the top-bar «? Hjelp» button or the bare `?` keyboard shortcut on
 * signed-in pages. Keeps the initial view calm and scannable:
 *   1. Search bar at the top (Kontohjelp scenarios, NS 4102 accounts, glossary
 *      and help articles across the whole site).
 *   2. Centered «Mynt» mascot and KI question input in the middle, streaming
 *      answers grounded in the active company's books when KI is enabled (or
 *      falling back cleanly to Kontohjelp search when KI is off or read-only).
 *   3. A compact row or two of help-article buttons for the current page at the
 *      bottom, opening the full article inline without leaving the page.
 *
 * All network work (route context, KI status, full help-article search index,
 * and chat/chart helper bundles) is loaded lazily on drawer open or interaction
 * so public and signed-in page loads pay zero extra requests.
 */

import {
  getCompanyKontohjelp,
  getPublicKontohjelp,
  type Company,
  type KontohjelpAccount,
  type KontohjelpGlossaryTerm,
  type KontohjelpResponse,
  type KontohjelpScenario,
} from './api';
import { createRequestSequence } from './async_guards';
import { closeMenus } from './chrome';
import { reportUnexpectedError } from './clienterrors';
import { currentCompany, loadCompanies } from './company';
import { setStatus, show } from './dom';
import { isKiAvailable } from './features';
import { t } from './i18n';
import { mountComposer } from './ki_conversation/composer';
import type { Conversation } from './ki_conversation/conversation';
import type { KiInputs } from './kiinput';
import {
  appPathLabel,
  fallbackRouteHelp,
  mergeDrawerHelpArticles,
  normalizeRoutePath,
  parseHelpFrontmatter,
  renderMarkdownToFragment,
  searchHelpArticles,
  searchOfflineScenarios,
  shouldHandleHelpShortcut,
  taxDeductibleLabel,
  type HelpArticleButtonItem,
  type HelpArticleMeta,
} from './kontohjelp';
import { canInCompany, loadSession, safeNext } from './session';
import { safeInternalPath } from './links';
import { activeCompanyId } from './tenant';

const INITIAL_ARTICLE_BUTTONS = 4;

const articleCache = new Map<string, string>();
const copyResetTimers = new WeakMap<HTMLButtonElement, number>();
let allHelpArticlesPromise: Promise<readonly HelpArticleMeta[]> | null = null;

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

function loadAllHelpArticles(
  fallback: readonly HelpArticleMeta[],
): Promise<readonly HelpArticleMeta[]> {
  if (allHelpArticlesPromise !== null) return allHelpArticlesPromise;
  const pending = fetch('/llms/help/index.json', { credentials: 'same-origin' })
    .then(async (res) => {
      if (!res.ok) {
        if (allHelpArticlesPromise === pending) allHelpArticlesPromise = null;
        return fallback;
      }
      const parsed: unknown = await res.json();
      if (!Array.isArray(parsed)) {
        if (allHelpArticlesPromise === pending) allHelpArticlesPromise = null;
        return fallback;
      }
      return parsed as HelpArticleMeta[];
    })
    .catch((error: unknown) => {
      if (allHelpArticlesPromise === pending) allHelpArticlesPromise = null;
      reportUnexpectedError(error);
      return fallback;
    });
  allHelpArticlesPromise = pending;
  return pending;
}

async function copyAccountNumber(accountNumber: string, button: HTMLButtonElement): Promise<void> {
  if (!navigator.clipboard?.writeText) return;
  try {
    await navigator.clipboard.writeText(accountNumber);
    const prevTimer = copyResetTimers.get(button);
    if (prevTimer !== undefined) window.clearTimeout(prevTimer);
    button.textContent = `Kopiert ${accountNumber}`;
    button.dataset.copied = 'true';
    const timer = window.setTimeout(() => {
      copyResetTimers.delete(button);
      button.textContent = accountNumber;
      delete button.dataset.copied;
    }, 1500);
    copyResetTimers.set(button, timer);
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
  kontoLine.textContent = scenario.recommended_account_name;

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
  link.href = safeNext(scenario.app_path);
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
  btn.title = t(`Kopier ${account.number}`, `Copy ${account.number}`);
  btn.setAttribute('aria-label', t(`Kopier konto ${account.number}`, `Copy account ${account.number}`));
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

function buildArticleChip(
  item: HelpArticleButtonItem,
  onOpen: (url: string, title: string) => void,
): HTMLButtonElement {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'hjelp-artikkel-chip';
  btn.title = item.title;
  const label = document.createElement('span');
  label.textContent = item.title;
  btn.append(label);
  btn.addEventListener('click', () => {
    onOpen(item.url, item.title);
  });
  return btn;
}

export async function fetchKontohjelp(
  query: string,
  route: string,
): Promise<KontohjelpResponse | null> {
  const isLimitedWorkspace =
    document.documentElement.dataset.portalOnly === 'true' ||
    document.documentElement.dataset.salesOnly === 'true' ||
    document.documentElement.dataset.quotesOnly === 'true';
  const companyId =
    document.documentElement.dataset.auth === 'inn' && !isLimitedWorkspace
      ? activeCompanyId()
      : null;
  try {
    if (companyId !== null) {
      return await getCompanyKontohjelp(companyId, { q: query, side: route });
    }
    return await getPublicKontohjelp({ q: query, side: route });
  } catch (error) {
    reportUnexpectedError(error);
    if (companyId === null) {
      return null;
    }
    try {
      return await getPublicKontohjelp({ q: query, side: route });
    } catch (fallbackError) {
      reportUnexpectedError(fallbackError);
      return null;
    }
  }
}

export function initHelpDrawer(): void {
  const dialog = document.getElementById('hjelp-skuff') as HTMLDialogElement | null;
  if (dialog === null || dialog.dataset.helpBound === 'true') return;
  dialog.dataset.helpBound = 'true';

  const route = normalizeRoutePath(window.location.pathname);
  const fallback = fallbackRouteHelp(route);
  const embeddedArticles = readEmbeddedArticles();

  const pageTitleEl = dialog.querySelector<HTMLElement>('[data-hjelp-sidetittel]');
  const searchInput = dialog.querySelector<HTMLInputElement>('[data-hjelp-sok]');
  const scrollArea = dialog.querySelector<HTMLElement>('[data-hjelp-rull]');
  const overviewPanel = dialog.querySelector<HTMLElement>('[data-hjelp-oversikt]');
  const kiSection = dialog.querySelector<HTMLElement>('[data-hjelp-ki-del]');
  const mascotBlock = dialog.querySelector<HTMLElement>('[data-hjelp-maskot]');
  const chatPanel = dialog.querySelector<HTMLElement>('[data-hjelp-ki-samtale]');
  const chatMessages = dialog.querySelector<HTMLElement>('[data-hjelp-ki-meldinger]');
  const fullChatLink = dialog.querySelector<HTMLAnchorElement>('[data-hjelp-ki-full]');
  const chatClearBtn = dialog.querySelector<HTMLButtonElement>('[data-hjelp-ki-tom]');
  const kiForm = dialog.querySelector<HTMLFormElement>('[data-hjelp-ki-skjema]');
  const questionInput = dialog.querySelector<HTMLTextAreaElement>('[data-hjelp-sporsmal]');
  const sendButton = dialog.querySelector<HTMLButtonElement>('[data-hjelp-send]');
  const kiNoteEl = dialog.querySelector<HTMLElement>('[data-hjelp-ki-merknad]');
  const kiErrorEl = dialog.querySelector<HTMLParagraphElement>('[data-hjelp-ki-feil]');
  const articlesSection = dialog.querySelector<HTMLElement>('[data-hjelp-artikler-seksjon]');
  const articlesMoreBtn = dialog.querySelector<HTMLButtonElement>('[data-hjelp-artikler-flere]');
  const articlesList = dialog.querySelector<HTMLElement>('[data-hjelp-artikler]');
  const resultsPanel = dialog.querySelector<HTMLElement>('[data-hjelp-resultater]');
  const resultsStatus = dialog.querySelector<HTMLElement>('[data-hjelp-status]');
  const readerPanel = dialog.querySelector<HTMLElement>('[data-hjelp-leser]');
  const readerTitle = dialog.querySelector<HTMLElement>('[data-hjelp-leser-tittel]');
  const readerBody = dialog.querySelector<HTMLElement>('[data-hjelp-leser-innhold]');
  const backButton = dialog.querySelector<HTMLButtonElement>('[data-hjelp-tilbake]');
  const closeButton = dialog.querySelector<HTMLButtonElement>('[data-hjelp-lukk]');

  if (
    pageTitleEl === null ||
    searchInput === null ||
    scrollArea === null ||
    overviewPanel === null ||
    kiSection === null ||
    mascotBlock === null ||
    chatPanel === null ||
    chatMessages === null ||
    fullChatLink === null ||
    chatClearBtn === null ||
    kiForm === null ||
    questionInput === null ||
    sendButton === null ||
    kiNoteEl === null ||
    kiErrorEl === null ||
    articlesSection === null ||
    articlesMoreBtn === null ||
    articlesList === null ||
    resultsPanel === null ||
    resultsStatus === null ||
    readerPanel === null ||
    readerTitle === null ||
    readerBody === null ||
    backButton === null ||
    closeButton === null
  ) {
    return;
  }

  let routeLoaded = false;
  let routeLoadPromise: Promise<void> | null = null;
  let kiInitPromise: Promise<void> | null = null;
  let activeCompany: Company | null = null;
  let kiInputs: KiInputs | null = null;
  let conversation: Conversation | null = null;
  let searchTimer: number | null = null;
  let activeRequestId = 0;
  let currentArticles: HelpArticleButtonItem[] = mergeDrawerHelpArticles([], embeddedArticles);
  let articlesExpanded = false;

  pageTitleEl.textContent = fallback.pageTitle;

  function canUseLiveKi(): boolean {
    if (!isKiAvailable()) return false;
    if (activeCompany === null) return false;
    if (activeCompany.ki_enabled === false) return false;
    return canInCompany(activeCompany, 'ledger:write');
  }

  function renderArticleButtons(articles: readonly HelpArticleButtonItem[], expanded = false): void {
    articlesList!.replaceChildren();
    if (articles.length === 0) {
      show(articlesSection!, false);
      show(articlesMoreBtn!, false);
      return;
    }
    show(articlesSection!, true);

    const visible = expanded ? articles : articles.slice(0, INITIAL_ARTICLE_BUTTONS);
    for (const article of visible) {
      articlesList!.append(
        buildArticleChip(article, (url, title) => {
          void openArticleReader(url, title);
        }),
      );
    }

    const hasMore = articles.length > INITIAL_ARTICLE_BUTTONS;
    show(articlesMoreBtn!, hasMore);
    if (hasMore) {
      articlesMoreBtn!.textContent = expanded ? 'Vis færre' : `Vis alle (${articles.length})`;
    }
  }

  articlesMoreBtn.addEventListener('click', () => {
    articlesExpanded = !articlesExpanded;
    renderArticleButtons(currentArticles, articlesExpanded);
  });

  renderArticleButtons(currentArticles, articlesExpanded);

  const articleSeq = createRequestSequence();

  function cancelPendingSearch(): void {
    if (searchTimer !== null) {
      window.clearTimeout(searchTimer);
      searchTimer = null;
    }
    activeRequestId += 1;
  }

  function showOverviewMode(): void {
    articleSeq.invalidate();
    show(readerPanel!, false);
    const hasQuery = searchInput!.value.trim() !== '';
    if (!hasQuery) cancelPendingSearch();
    show(overviewPanel!, !hasQuery);
    show(resultsPanel!, hasQuery);
  }

  function setConversationVisible(visible: boolean): void {
    show(mascotBlock!, !visible);
    show(chatPanel!, visible);
    if (visible) kiSection!.dataset.hasMessages = 'true';
    else delete kiSection!.dataset.hasMessages;
  }

  async function openArticleReader(url: string, fallbackTitle: string): Promise<void> {
    const safeUrl = safeInternalPath(url);
    if (safeUrl === null || !safeUrl.startsWith('/llms/help/') || !safeUrl.endsWith('.md')) return;
    const ticket = articleSeq.next();
    show(overviewPanel!, false);
    show(resultsPanel!, false);
    show(readerPanel!, true);
    scrollArea!.scrollTop = 0;
    readerTitle!.textContent = fallbackTitle;
    const loading = document.createElement('p');
    loading.className = 'hjelp-tom';
    loading.textContent = 'Laster hjelpeartikkel …';
    readerBody!.replaceChildren(loading);

    try {
      let raw = articleCache.get(safeUrl);
      if (raw === undefined) {
        const res = await fetch(safeUrl, { credentials: 'same-origin' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        raw = await res.text();
        articleCache.set(safeUrl, raw);
      }
      if (!articleSeq.isCurrent(ticket) || readerPanel!.hidden) return;
      const parsed = parseHelpFrontmatter(raw);
      readerTitle!.textContent = parsed.title || fallbackTitle;
      const bodyWithoutTitle = parsed.body.replace(/^#\s+[^\n]+\r?\n+/, '');
      readerBody!.replaceChildren(renderMarkdownToFragment(bodyWithoutTitle));
      // Intercept links to other /llms/help/... articles so reading stays inside the drawer.
      for (const anchor of readerBody!.querySelectorAll<HTMLAnchorElement>('a[href]')) {
        const safeHref = safeInternalPath(anchor.getAttribute('href'));
        if (safeHref !== null && safeHref.startsWith('/llms/help/') && safeHref.endsWith('.md')) {
          anchor.addEventListener('click', (event) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            void openArticleReader(safeHref, anchor.textContent || 'Hjelpeartikkel');
          });
        }
      }
    } catch {
      if (!articleSeq.isCurrent(ticket) || readerPanel!.hidden) return;
      const err = document.createElement('p');
      err.className = 'hjelp-tom';
      err.textContent = 'Kunne ikke laste artikkelen akkurat nå.';
      readerBody!.replaceChildren(err);
    }
  }

  function renderSearchResults(
    query: string,
    scenarios: readonly KontohjelpScenario[],
    accounts: readonly KontohjelpAccount[],
    glossary: readonly KontohjelpGlossaryTerm[],
    articles: readonly HelpArticleMeta[],
  ): void {
    resultsPanel!.replaceChildren();
    const total = scenarios.length + accounts.length + glossary.length + articles.length;
    const countLabel = (n: number, nb: string, enOne: string, enMany: string): string =>
      t(`${n} ${nb}`, `${n} ${n === 1 ? enOne : enMany}`);
    const parts: string[] = [];
    if (scenarios.length > 0) parts.push(countLabel(scenarios.length, 'kontoforslag', 'account suggestion', 'account suggestions'));
    if (articles.length > 0) parts.push(countLabel(articles.length, 'artikler', 'article', 'articles'));
    if (accounts.length > 0) parts.push(countLabel(accounts.length, 'kontoer', 'account', 'accounts'));
    if (glossary.length > 0) parts.push(countLabel(glossary.length, 'ord', 'term', 'terms'));
    resultsStatus!.textContent =
      total === 0
        ? `Ingen treff for «${query}». Prøv et kortere søkeord eller et kontonummer.`
        : parts.join(' · ');
    resultsPanel!.append(resultsStatus!);

    if (scenarios.length > 0) {
      const heading = document.createElement('h3');
      heading.className = 'hjelp-seksjon-tittel';
      heading.textContent = 'Hvilken konto?';
      resultsPanel!.append(heading);
      for (const item of scenarios.slice(0, 5)) {
        resultsPanel!.append(buildScenarioCard(item));
      }
    }

    if (articles.length > 0) {
      const heading = document.createElement('h3');
      heading.className = 'hjelp-seksjon-tittel';
      heading.textContent = 'Hjelpeartikler';
      resultsPanel!.append(heading);
      const wrap = document.createElement('div');
      wrap.className = 'hjelp-artikkel-knapper';
      for (const article of articles.slice(0, 6)) {
        wrap.append(
          buildArticleChip({ url: article.url, title: article.title }, (url, title) => {
            void openArticleReader(url, title);
          }),
        );
      }
      resultsPanel!.append(wrap);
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
    articleSeq.invalidate();
    show(readerPanel!, false);
    show(overviewPanel!, false);
    show(resultsPanel!, true);
    resultsStatus!.textContent = 'Søker …';

    const [response, allArticles] = await Promise.all([
      fetchKontohjelp(trimmed, route),
      loadAllHelpArticles(embeddedArticles),
    ]);
    if (!dialog!.open || requestId !== activeRequestId) return;

    const matchedArticles = searchHelpArticles(allArticles, trimmed);
    if (response !== null) {
      renderSearchResults(
        trimmed,
        response.scenarios,
        response.accounts,
        response.glossary,
        matchedArticles,
      );
    } else {
      const offline = searchOfflineScenarios(trimmed);
      renderSearchResults(trimmed, offline, [], [], matchedArticles);
    }
  }

  async function loadRouteContextOnce(): Promise<void> {
    if (routeLoaded) return;
    if (routeLoadPromise !== null) return routeLoadPromise;
    routeLoadPromise = (async () => {
      const response = await fetchKontohjelp('', route);
      if (response === null) return;
      routeLoaded = true;
      const ctx = response.route_context ?? null;
      if (ctx === null) return;
      pageTitleEl!.textContent = ctx.page_title;
      if (ctx.help_articles.length > 0) {
        currentArticles = mergeDrawerHelpArticles(ctx.help_articles, embeddedArticles);
        renderArticleButtons(currentArticles, articlesExpanded);
      }
    })().finally(() => {
      routeLoadPromise = null;
    });
    return routeLoadPromise;
  }

  async function initKiOnce(): Promise<void> {
    if (kiInitPromise !== null) return kiInitPromise;
    let pending: Promise<void> | null = null;
    pending = (async () => {
      try {
        const drawerAttach = dialog!.querySelector<HTMLElement>('[data-ki-attach]');
        const session = await loadSession();
        if (session === null) {
          if (drawerAttach !== null) drawerAttach.hidden = true;
          // Allow retrying if `/auth/me` was transiently unreachable on a signed-in page.
          if (document.documentElement.dataset.auth === 'inn' && kiInitPromise === pending) {
            kiInitPromise = null;
          }
          return;
        }
        const companies = await loadCompanies();
        const current = currentCompany(companies);
        if (current === undefined) {
          if (drawerAttach !== null) drawerAttach.hidden = true;
          return;
        }
        activeCompany = current;

        if (!isKiAvailable()) {
          show(kiSection!, false);
          return;
        }
        if (!canUseLiveKi()) {
          if (drawerAttach !== null) drawerAttach.hidden = true;
          kiNoteEl!.textContent =
            current.ki_enabled === false
              ? `KI er slått av for ${current.name}. Spørsmål søker i Kontohjelp og hjelpeartikler.`
              : 'Rollen din kan søke i Kontohjelp og hjelpeartikler, men ikke starte KI-chat.';
          show(kiNoteEl!, true);
          return;
        }
        if (drawerAttach !== null) drawerAttach.hidden = false;

        const { mountKiInputs } = await import('./kiinput');
        const fallbackCompanyId = current.id;
        kiInputs = mountKiInputs(() => activeCompany?.id ?? fallbackCompanyId, dialog!);
        await kiInputs.refresh();
      } catch (error) {
        // Offline or transient failure: clear cached init so reopening can retry,
        // while fallback search continues to work cleanly.
        if (kiInitPromise === pending) kiInitPromise = null;
        reportUnexpectedError(error);
      }
    })();
    kiInitPromise = pending;
    return pending;
  }

  const composer = mountComposer(kiForm, questionInput, () => void askQuestion());

  /** Fetched the first time somebody asks, since the drawer is on every page. */
  async function openConversation(): Promise<Conversation> {
    if (conversation !== null) return conversation;
    const { mountConversation } = await import('./ki_conversation/styled');
    conversation ??= mountConversation({
      composer,
      send: sendButton!,
      sendLabel: () => t('Spør', 'Ask'),
      inputId: 'hjelp-skuff-ki',
      inputs: () => kiInputs,
      company: () => activeCompany ?? undefined,
      list: chatMessages!,
      error: kiErrorEl!,
      scroller: scrollArea!,
      page: route,
      surface: 'help',
      compact: true,
      fullChat: fullChatLink!,
      onOpen: setConversationVisible,
    });
    return conversation;
  }

  async function askQuestion(): Promise<void> {
    await initKiOnce();
    if (!dialog!.open) return;
    if (!canUseLiveKi()) {
      const words = composer.text;
      if (words === '') return;
      searchInput!.value = words;
      composer.set('');
      void runSearch(words);
      return;
    }
    try {
      const conv = await openConversation();
      if (!dialog!.open) return;
      await conv.ask();
    } catch (error) {
      reportUnexpectedError(error);
      setStatus(
        kiErrorEl!,
        t(
          'Fikk ikke lastet svarvisningen akkurat nå. Prøv igjen.',
          'Could not load the answer view just now. Try again.',
        ),
      );
    }
  }

  function openDrawer(): void {
    closeMenus();
    if (!dialog!.open) {
      dialog!.showModal();
    }
    showOverviewMode();
    void loadRouteContextOnce();
    if (kiInputs !== null) {
      void kiInputs.refresh();
    } else {
      void initKiOnce();
    }
  }

  for (const trigger of document.querySelectorAll<HTMLButtonElement>('[data-help-trigger]')) {
    trigger.addEventListener('click', () => {
      openDrawer();
      questionInput.focus();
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
  dialog.addEventListener('close', () => {
    articleSeq.invalidate();
    cancelPendingSearch();
  });

  searchInput.addEventListener('input', () => {
    if (searchTimer !== null) {
      window.clearTimeout(searchTimer);
      searchTimer = null;
    }
    const value = searchInput.value;
    if (value.trim() === '') {
      showOverviewMode();
      return;
    }
    searchTimer = window.setTimeout(() => {
      searchTimer = null;
      if (!dialog.open) return;
      void runSearch(value);
    }, 180);
  });

  chatClearBtn.addEventListener('click', () => {
    conversation?.clear();
    questionInput.focus();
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

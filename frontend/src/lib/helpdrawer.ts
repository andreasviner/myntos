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
  ApiError,
  createKiChatThread,
  getCompanyKontohjelp,
  getPublicKontohjelp,
  streamKiChatMessage,
  type Chart,
  type Company,
  type KiChatMessage,
  type KontohjelpAccount,
  type KontohjelpGlossaryTerm,
  type KontohjelpResponse,
  type KontohjelpScenario,
} from './api';
import { closeMenus } from './chrome';
import { reportUnexpectedError } from './clienterrors';
import { currentCompany, loadCompanies } from './company';
import { clearStatus, setStatus, show } from './dom';
import { isKiAvailable } from './features';
import { defaultAttachmentQuestion, renderMessageAttachments } from './kiattachments';
import type { KiInputs } from './kiinput';
import { t } from './i18n';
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
  allHelpArticlesPromise = fetch('/llms/help/index.json', { credentials: 'same-origin' })
    .then(async (res) => {
      if (!res.ok) return fallback;
      const parsed: unknown = await res.json();
      return Array.isArray(parsed) ? (parsed as HelpArticleMeta[]) : fallback;
    })
    .catch((error: unknown) => {
      reportUnexpectedError(error);
      return fallback;
    });
  return allHelpArticlesPromise;
}

async function copyAccountNumber(accountNumber: string, button: HTMLButtonElement): Promise<void> {
  if (!navigator.clipboard?.writeText) return;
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
  const companyId =
    document.documentElement.dataset.auth === 'inn' ? activeCompanyId() : null;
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

async function buildChartCard(chart: Chart): Promise<HTMLElement> {
  const [{ renderChart }, { chartPeriodLabel }] = await Promise.all([
    import('./charts'),
    import('./kichat'),
  ]);
  const card = document.createElement('div');
  card.className = 'hjelp-ki-chart-card';
  card.append(renderChart(chart));
  const period = chartPeriodLabel(chart);
  if (period !== null && period !== '') {
    const caption = document.createElement('p');
    caption.className = 'hjelp-ki-chart-period';
    caption.textContent = period;
    card.append(caption);
  }
  return card;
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
  let kiInitPromise: Promise<void> | null = null;
  let activeCompany: Company | null = null;
  let kiInputs: KiInputs | null = null;
  let chatThreadId: number | null = null;
  let chatSending = false;
  let activeChatController: AbortController | null = null;
  let pdfUrlsRevoke: (() => void) | null = null;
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

  function showOverviewMode(): void {
    show(readerPanel!, false);
    const hasQuery = searchInput!.value.trim() !== '';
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
    if (safeUrl === null || !safeUrl.startsWith('/llms/help/')) return;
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
      const parsed = parseHelpFrontmatter(raw);
      readerTitle!.textContent = parsed.title || fallbackTitle;
      const bodyWithoutTitle = parsed.body.replace(/^#\s+[^\n]+\r?\n+/, '');
      readerBody!.replaceChildren(renderMarkdownToFragment(bodyWithoutTitle));
      // Intercept links to other /llms/help/... articles so reading stays inside the drawer.
      for (const anchor of readerBody!.querySelectorAll<HTMLAnchorElement>('a[href]')) {
        const safeHref = safeInternalPath(anchor.getAttribute('href'));
        if (safeHref !== null && safeHref.startsWith('/llms/help/') && safeHref.endsWith('.md')) {
          anchor.addEventListener('click', (event) => {
            event.preventDefault();
            void openArticleReader(safeHref, anchor.textContent || 'Hjelpeartikkel');
          });
        }
      }
    } catch {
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
    const parts: string[] = [];
    if (scenarios.length > 0) parts.push(`${scenarios.length} kontoforslag`);
    if (articles.length > 0) parts.push(`${articles.length} artikler`);
    if (accounts.length > 0) parts.push(`${accounts.length} kontoer`);
    if (glossary.length > 0) parts.push(`${glossary.length} ord`);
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
    show(readerPanel!, false);
    show(overviewPanel!, false);
    show(resultsPanel!, true);
    resultsStatus!.textContent = 'Søker …';

    const [response, allArticles] = await Promise.all([
      fetchKontohjelp(trimmed, route),
      loadAllHelpArticles(embeddedArticles),
    ]);
    if (requestId !== activeRequestId) return;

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
    routeLoaded = true;
    const response = await fetchKontohjelp('', route);
    const ctx = response?.route_context ?? null;
    if (ctx === null) return;
    pageTitleEl!.textContent = ctx.page_title;
    if (ctx.help_articles.length > 0) {
      currentArticles = mergeDrawerHelpArticles(ctx.help_articles, embeddedArticles);
      renderArticleButtons(currentArticles, articlesExpanded);
    }
  }

  async function initKiOnce(): Promise<void> {
    if (kiInitPromise !== null) return kiInitPromise;
    kiInitPromise = (async () => {
      try {
        const drawerAttach = dialog!.querySelector<HTMLElement>('[data-ki-attach]');
        const session = await loadSession();
        if (session === null) {
          if (drawerAttach !== null) drawerAttach.hidden = true;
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
        const companyId = current.id;
        kiInputs = mountKiInputs(() => companyId, dialog!);
        await kiInputs.refresh();
      } catch (error) {
        // Offline or unauthenticated: fallback search still works cleanly;
        // unexpected JS runtime errors still reach /drift/.
        reportUnexpectedError(error);
      }
    })();
    return kiInitPromise;
  }

  async function createChatMessageEl(
    msg: KiChatMessage,
    options?: { thinkingOpen?: boolean; thinkingLabel?: string },
  ): Promise<HTMLElement> {
    const [{ renderMarkdown }, { KI_LEVEL_NAMES }, { createSavedThinkingBlock }] =
      await Promise.all([import('./kichat'), import('./kiinput'), import('./kithinking')]);

    const wrap = document.createElement('article');
    wrap.className = `hjelp-ki-msg hjelp-ki-msg--${msg.role}`;

    if (msg.role !== 'user') {
      const savedThinking = createSavedThinkingBlock(msg.thinking, {
        open: options?.thinkingOpen,
        label: options?.thinkingLabel,
      });
      if (savedThinking !== null) {
        wrap.append(savedThinking);
      }
    }

    const docs = msg.documents ?? [];
    if (msg.role === 'user') {
      const attEl = renderMessageAttachments(msg.attachments);
      if (attEl !== null) wrap.append(attEl);
    }
    if (
      msg.role === 'user' ||
      msg.content.trim() !== '' ||
      (msg.charts.length === 0 && docs.length === 0)
    ) {
      const bubble = document.createElement('div');
      bubble.className = 'hjelp-ki-boble';
      if (msg.role === 'user') {
        bubble.textContent = msg.content;
      } else {
        bubble.append(renderMarkdown(msg.content));
      }
      wrap.append(bubble);
    }

    if (msg.charts.length > 0) {
      const chartsWrap = document.createElement('div');
      chartsWrap.className = 'hjelp-ki-charts';
      for (const chart of msg.charts) {
        chartsWrap.append(await buildChartCard(chart));
      }
      wrap.append(chartsWrap);
    }

    if (msg.role !== 'user' && docs.length > 0) {
      const { createPdfUrlRegistry, renderChatPdfCard } = await import('./chatpdf');
      const registry = createPdfUrlRegistry();
      const prevRevoke = pdfUrlsRevoke;
      pdfUrlsRevoke = () => {
        prevRevoke?.();
        registry.revokeAll();
      };
      const docsWrap = document.createElement('div');
      docsWrap.className = 'chat-pdfs';
      for (const doc of docs) {
        docsWrap.append(
          renderChatPdfCard(doc, {
            companyId: activeCompany?.id ?? null,
            threadId: chatThreadId,
            compact: true,
            urlRegistry: registry,
          }),
        );
      }
      wrap.append(docsWrap);
    }

    if (msg.role === 'assistant' && msg.level !== null) {
      const meta = document.createElement('div');
      meta.className = 'hjelp-ki-msg-meta';
      const pill = document.createElement('span');
      pill.className = 'hjelp-ki-level-pill';
      pill.textContent = KI_LEVEL_NAMES[msg.level] ?? msg.level;
      meta.append(pill);
      wrap.append(meta);
    }

    if (msg.notices.length > 0) {
      const notices = document.createElement('div');
      notices.className = 'hjelp-ki-notices';
      for (const line of msg.notices) {
        const item = document.createElement('div');
        item.textContent = line;
        notices.append(item);
      }
      wrap.append(notices);
    }

    return wrap;
  }

  async function askQuestion(rawText: string): Promise<void> {
    await initKiOnce();
    if (chatSending) return;

    if (kiInputs?.isReadingFiles('hjelp-skuff-ki')) {
      chatSending = true;
      sendButton!.disabled = true;
      kiInputs.setAttachmentsDisabled('hjelp-skuff-ki', true);
      sendButton!.textContent = t('Leser …', 'Reading …');
      clearStatus(kiErrorEl!);
      await kiInputs.waitForPendingReads('hjelp-skuff-ki');
      chatSending = false;
      sendButton!.disabled = false;
      kiInputs.setAttachmentsDisabled('hjelp-skuff-ki', false);
      sendButton!.textContent = t('Spør', 'Ask');
    }

    const attachments = kiInputs?.attachments('hjelp-skuff-ki') ?? [];
    const summaries = kiInputs?.attachmentSummaries('hjelp-skuff-ki') ?? [];
    const trimmed = rawText.trim();
    if (trimmed === '' && attachments.length === 0) return;
    const text = trimmed !== '' ? trimmed : defaultAttachmentQuestion(attachments.length);

    if (!canUseLiveKi() || activeCompany === null) {
      if (trimmed === '') return;
      searchInput!.value = trimmed;
      questionInput!.value = '';
      questionInput!.style.height = '';
      void runSearch(trimmed);
      return;
    }

    if (chatSending) return;
    chatSending = true;
    sendButton!.disabled = true;
    kiInputs?.setAttachmentsDisabled('hjelp-skuff-ki', true);
    sendButton!.textContent = 'Svarer …';
    clearStatus(kiErrorEl!);
    setConversationVisible(true);

    let targetThreadId = chatThreadId;
    try {
      if (targetThreadId === null) {
        const created = await createKiChatThread(activeCompany.id);
        targetThreadId = created.id;
        chatThreadId = created.id;
      }
    } catch (error) {
      chatSending = false;
      sendButton!.disabled = false;
      kiInputs?.setAttachmentsDisabled('hjelp-skuff-ki', false);
      sendButton!.textContent = 'Spør';
      if (chatMessages!.childElementCount === 0) {
        setConversationVisible(false);
      }
      setStatus(
        kiErrorEl!,
        error instanceof ApiError ? error.message : 'Fikk ikke kontakt med Myntos KI akkurat nå.',
      );
      return;
    }

    questionInput!.value = '';
    questionInput!.style.height = '';
    kiInputs?.clearAttachments('hjelp-skuff-ki');

    let renderMarkdown: (typeof import('./kichat'))['renderMarkdown'];
    let createLiveThinkingBlock: (typeof import('./kithinking'))['createLiveThinkingBlock'];
    let userEl: HTMLElement;
    try {
      const [kiChatMod, kiThinkingMod] = await Promise.all([
        import('./kichat'),
        import('./kithinking'),
      ]);
      renderMarkdown = kiChatMod.renderMarkdown;
      createLiveThinkingBlock = kiThinkingMod.createLiveThinkingBlock;
      userEl = await createChatMessageEl({
        id: 0,
        role: 'user',
        content: text,
        level: null,
        requested_level: null,
        notices: [],
        charts: [],
        attachments: summaries,
        created_at: new Date().toISOString(),
      });
    } catch (error) {
      reportUnexpectedError(error);
      chatSending = false;
      sendButton!.disabled = false;
      kiInputs?.setAttachmentsDisabled('hjelp-skuff-ki', false);
      sendButton!.textContent = 'Spør';
      if (chatMessages!.childElementCount === 0) {
        setConversationVisible(false);
      }
      setStatus(kiErrorEl!, 'Fikk ikke lastet svarvisningen akkurat nå. Prøv igjen.');
      return;
    }

    const assistantWrap = document.createElement('article');
    assistantWrap.className = 'hjelp-ki-msg hjelp-ki-msg--assistant';
    const liveThink = createLiveThinkingBlock({
      initialPhase: 'tenker',
      loaderSize: 26,
    });
    const liveBubble = document.createElement('div');
    liveBubble.className = 'hjelp-ki-boble';
    liveBubble.hidden = true;
    const liveCharts = document.createElement('div');
    liveCharts.className = 'hjelp-ki-charts';
    liveCharts.hidden = true;
    const livePdfs = document.createElement('div');
    livePdfs.className = 'chat-pdfs';
    livePdfs.hidden = true;
    assistantWrap.append(liveThink.element, liveBubble, liveCharts, livePdfs);
    chatMessages!.append(userEl, assistantWrap);
    scrollArea!.scrollTop = scrollArea!.scrollHeight;

    let streamedText = '';
    let streamedCharts = 0;
    let streamedDocs = 0;
    let buildingPdfEl: HTMLElement | null = null;
    const requestedLevel = kiInputs?.level('hjelp-skuff-ki') ?? 'free';
    const controller = new AbortController();
    activeChatController = controller;
    let userPersisted = false;

    try {
      const turn = await streamKiChatMessage(
        activeCompany.id,
        targetThreadId,
        text,
        requestedLevel,
        {
          currentPage: route,
          surface: 'help',
          attachments,
          onStart: () => {
            userPersisted = true;
          },
          onStatus: (statusEvent) => {
            if (controller.signal.aborted) return;
            liveThink.setPhase(statusEvent.fase, statusEvent.detalj);
            if (statusEvent.fase === 'bygger_pdf' && (streamedText !== '' || streamedDocs > 0)) {
              void import('./chatpdf')
                .then(({ renderBuildingPdfCard }) => {
                  if (controller.signal.aborted || buildingPdfEl !== null) return;
                  buildingPdfEl = renderBuildingPdfCard(statusEvent.detalj);
                  livePdfs.append(buildingPdfEl);
                  show(livePdfs, true);
                  scrollArea!.scrollTop = scrollArea!.scrollHeight;
                })
                .catch((error: unknown) => reportUnexpectedError(error));
            }
            scrollArea!.scrollTop = scrollArea!.scrollHeight;
          },
          onThinking: (piece) => {
            if (controller.signal.aborted) return;
            liveThink.appendThinking(piece);
            scrollArea!.scrollTop = scrollArea!.scrollHeight;
          },
          onDelta: (piece) => {
            if (controller.signal.aborted) return;
            if (streamedText === '') {
              liveThink.finish();
            }
            streamedText += piece;
            show(liveBubble, true);
            liveBubble.replaceChildren(renderMarkdown(streamedText));
            scrollArea!.scrollTop = scrollArea!.scrollHeight;
          },
          onReset: () => {
            if (controller.signal.aborted) return;
            streamedText = '';
            streamedCharts = 0;
            streamedDocs = 0;
            buildingPdfEl = null;
            liveBubble.replaceChildren();
            show(liveBubble, false);
            liveCharts.replaceChildren();
            show(liveCharts, false);
            livePdfs.replaceChildren();
            show(livePdfs, false);
            liveThink.resume();
            scrollArea!.scrollTop = scrollArea!.scrollHeight;
          },
          onChart: (chart) => {
            if (controller.signal.aborted) return;
            if (streamedText === '' && streamedCharts === 0 && streamedDocs === 0) {
              liveThink.finish();
            }
            streamedCharts += 1;
            if (streamedText === '') show(liveBubble, false);
            show(liveCharts, true);
            void buildChartCard(chart)
              .then((card) => {
                if (controller.signal.aborted) return;
                liveCharts.append(card);
                scrollArea!.scrollTop = scrollArea!.scrollHeight;
              })
              .catch((error: unknown) => reportUnexpectedError(error));
          },
          onDocument: (doc) => {
            if (controller.signal.aborted) return;
            if (streamedText === '' && streamedCharts === 0 && streamedDocs === 0) {
              liveThink.finish();
            }
            streamedDocs += 1;
            if (streamedText === '') show(liveBubble, false);
            show(livePdfs, true);
            void import('./chatpdf')
              .then(({ renderChatPdfCard }) => {
                if (controller.signal.aborted) return;
                if (buildingPdfEl !== null) {
                  buildingPdfEl.remove();
                  buildingPdfEl = null;
                }
                livePdfs.append(
                  renderChatPdfCard(doc, {
                    companyId: activeCompany?.id ?? null,
                    threadId: targetThreadId,
                    compact: true,
                  }),
                );
                scrollArea!.scrollTop = scrollArea!.scrollHeight;
              })
              .catch((error: unknown) => reportUnexpectedError(error));
          },
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      const thought = liveThink.finish();
      const finalMsg =
        turn.assistant_message.thinking || !thought.hasThinking
          ? turn.assistant_message
          : { ...turn.assistant_message, thinking: thought.thinking };
      assistantWrap.replaceWith(
        await createChatMessageEl(finalMsg, {
          thinkingOpen: thought.wasOpen,
          thinkingLabel: thought.label,
        }),
      );
      kiInputs?.answered(requestedLevel, turn.ki_level);
      scrollArea!.scrollTop = scrollArea!.scrollHeight;
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        if (!userPersisted) {
          userEl.remove();
          assistantWrap.remove();
        }
        return;
      }
      liveThink.finish();
      if (!userPersisted) {
        userEl.remove();
      }
      if (streamedText === '' && streamedCharts === 0 && streamedDocs === 0) {
        assistantWrap.remove();
      }
      setStatus(
        kiErrorEl!,
        error instanceof ApiError ? error.message : 'Myntos KI svarte ikke akkurat nå. Prøv igjen.',
      );
    } finally {
      if (activeChatController === controller) activeChatController = null;
      chatSending = false;
      sendButton!.disabled = false;
      kiInputs?.setAttachmentsDisabled('hjelp-skuff-ki', false);
      sendButton!.textContent = 'Spør';
      questionInput!.focus();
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

  kiForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void askQuestion(questionInput.value);
  });

  questionInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      void askQuestion(questionInput.value);
    }
  });

  questionInput.addEventListener('input', () => {
    questionInput.style.height = 'auto';
    questionInput.style.height = `${Math.min(questionInput.scrollHeight, 160)}px`;
  });

  chatClearBtn.addEventListener('click', () => {
    if (activeChatController !== null) {
      activeChatController.abort();
      activeChatController = null;
    }
    chatThreadId = null;
    pdfUrlsRevoke?.();
    pdfUrlsRevoke = null;
    chatMessages.replaceChildren();
    clearStatus(kiErrorEl);
    setConversationVisible(false);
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

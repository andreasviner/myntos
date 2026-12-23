/**
 * Client-side controller for the `/ki/` accounting chat page.
 *
 * Extracted from `src/pages/ki/index.astro` so the Astro page stays focused on
 * markup and scoped styling while thread state, SSE streaming, attachments,
 * action cards, and handoffs live in a cohesive TypeScript module.
 */

import {
  ApiError,
  createKiChatThread,
  deleteKiChatThread,
  getKiChatThread,
  listKiChatThreads,
  streamKiChatMessage,
  type Chart,
  type Company,
  type KiChatAttachmentInput,
  type KiChatMessage,
  type KiChatThreadSummary,
  type KiLevel,
} from './api';
import type { KiChatMessageWithActions } from './api_autopost';
import { renderChart } from './charts';
import {
  createPdfUrlRegistry,
  renderBuildingPdfCard,
  renderChatPdfCard,
} from './chatpdf';
import { reportUnexpectedError } from './clienterrors';
import { currentCompany, loadCompanies } from './company';
import { clearStatus, el, setStatus, show } from './dom';
import { isKiAvailable } from './features';
import { t } from './i18n';
import {
  forwardRecurringPrefillFromChat,
  renderChatActionCard,
} from './ki_chat_action_card';
import { defaultAttachmentQuestion, renderMessageAttachments } from './kiattachments';
import { chartPeriodLabel, formatThreadTime, renderMarkdown } from './kichat';
import { KI_LEVEL_NAMES, mountKiInputs, type KiInputs } from './kiinput';
import { consumeKiHandoff } from './kirouter';
import { createLiveThinkingBlock, createSavedThinkingBlock } from './kithinking';
import { canInCompany, loadSession, redirectToLogin } from './session';

export function initKiChatPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#chat-page-status');
  const shell = el('#chat-shell');
  const sidebar = el('#chat-sidebar');
  const sidebarToggle = el<HTMLButtonElement>('#sidebar-toggle');
  const threadList = el('#thread-list');
  const threadEmpty = el('#thread-empty');
  const newChatBtn = el<HTMLButtonElement>('#new-chat-btn');
  const welcome = el('#chat-welcome');
  const messageList = el('#message-list');
  const messagesScroller = el('#chat-messages');
  const chatForm = el<HTMLFormElement>('#chat-form');
  const chatInput = el<HTMLTextAreaElement>('#chat-input');
  const chatSend = el<HTMLButtonElement>('#chat-send');
  const chatError = el<HTMLParagraphElement>('#chat-error');
  const suggestionButtons = [...document.querySelectorAll<HTMLButtonElement>('[data-suggestion]')];

  let company: Company | undefined;
  let kiInputs: KiInputs | null = null;
  let threads: KiChatThreadSummary[] = [];
  let activeThreadId: number | null = null;
  let sending = false;
  const pdfUrls = createPdfUrlRegistry();
  // Keeps original uploaded PDF/image File objects in memory for the current
  // thread so confirming a manual-voucher or cash-flow action card archives
  // the user's attached document onto the newly posted voucher automatically.
  const pendingVoucherFiles = new Map<number, File[]>();
  let threadVoucherFiles: File[] = [];

  function scrollToBottom(): void {
    messagesScroller.scrollTop = messagesScroller.scrollHeight;
  }

  function setBusy(busy: boolean): void {
    sending = busy;
    const kiOn = company?.ki_enabled !== false;
    const canWrite = company !== undefined && canInCompany(company, 'ledger:write');
    const disabled = busy || !kiOn || !canWrite;
    chatInput.disabled = disabled;
    chatSend.disabled = disabled;
    kiInputs?.setAttachmentsDisabled('ki-chat', disabled);
    chatSend.textContent = busy ? 'Svarer …' : 'Send';
    for (const btn of suggestionButtons) btn.disabled = disabled;
  }

  function renderThreads(): void {
    for (const row of [...threadList.querySelectorAll('.thread-row')]) row.remove();
    show(threadEmpty, threads.length === 0);
    const canDelete = company !== undefined && canInCompany(company, 'ledger:write');

    for (const thread of threads) {
      const row = document.createElement('div');
      row.className = 'thread-row';
      row.setAttribute('role', 'listitem');
      row.dataset.active = thread.id === activeThreadId ? 'true' : 'false';

      const openBtn = document.createElement('button');
      openBtn.type = 'button';
      openBtn.className = 'thread-open';
      const titleSpan = document.createElement('span');
      titleSpan.className = 'thread-title';
      titleSpan.textContent = thread.title;
      const metaSpan = document.createElement('span');
      metaSpan.className = 'thread-meta';
      metaSpan.textContent = formatThreadTime(thread.updated_at);
      openBtn.append(titleSpan, metaSpan);
      openBtn.addEventListener('click', () => {
        if (sending) return;
        sidebar.dataset.open = 'false';
        sidebarToggle.setAttribute('aria-expanded', 'false');
        void openThread(thread.id);
      });
      row.append(openBtn);

      if (canDelete) {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'thread-del';
        delBtn.title = 'Slett samtale';
        delBtn.setAttribute('aria-label', `Slett samtalen ${thread.title}`);
        delBtn.textContent = '×';
        delBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          if (sending) return;
          if (
            !window.confirm(
              t(`Slette samtalen «${thread.title}»?`, `Delete conversation "${thread.title}"?`),
            )
          )
            return;
          void removeThread(thread.id);
        });
        row.append(delBtn);
      }

      threadList.append(row);
    }
  }

  function renderChartCard(chart: Chart): HTMLElement {
    const card = document.createElement('div');
    card.className = 'chat-chart-card';
    card.dataset.dataset = chart.dataset.name;
    card.append(renderChart(chart));
    const period = chartPeriodLabel(chart);
    if (period !== null) {
      const meta = document.createElement('p');
      meta.className = 'chat-chart-period';
      meta.textContent = `Periode: ${period}`;
      card.append(meta);
    }
    return card;
  }

  const actionCardHost = {
    getCompany: () => company,
    getActiveThreadId: () => activeThreadId,
    getLevel: () => kiInputs?.level('ki-chat') ?? 'free',
    pendingVoucherFiles,
    clearThreadVoucherFiles: () => {
      threadVoucherFiles = [];
    },
    onClarificationReply: (replyText: string) => {
      if (!sending) void sendQuestion(replyText);
    },
  };

  function createUserMessageElement(
    content: string,
    attachments: KiChatMessage['attachments'],
  ): HTMLElement {
    const wrap = document.createElement('article');
    wrap.className = 'chat-msg chat-msg--user';
    const attEl = renderMessageAttachments(attachments);
    if (attEl !== null) wrap.append(attEl);
    const bubble = document.createElement('div');
    bubble.className = 'chat-bubble';
    // User prompts are always plain text and must never enter the markdown renderer.
    bubble.textContent = content;
    wrap.append(bubble);
    return wrap;
  }

  function createAssistantMessageElement(
    msg: KiChatMessage,
    options?: { thinkingOpen?: boolean; thinkingLabel?: string },
  ): HTMLElement {
    const wrap = document.createElement('article');
    wrap.className = 'chat-msg chat-msg--assistant';

    const savedThinking = createSavedThinkingBlock(msg.thinking, {
      open: options?.thinkingOpen,
      label: options?.thinkingLabel,
    });
    if (savedThinking !== null) {
      wrap.append(savedThinking);
    }

    const charts = msg.charts ?? [];
    const actions = (msg as KiChatMessageWithActions).proposed_actions ?? [];
    const documents = msg.documents ?? [];
    if (
      msg.content.trim() !== '' ||
      (charts.length === 0 && actions.length === 0 && documents.length === 0)
    ) {
      const bubble = document.createElement('div');
      bubble.className = 'chat-bubble';
      bubble.append(renderMarkdown(msg.content));
      wrap.append(bubble);
    }

    if (charts.length > 0) {
      const chartsBox = document.createElement('div');
      chartsBox.className = 'chat-charts';
      for (const chart of charts) {
        chartsBox.append(renderChartCard(chart));
      }
      wrap.append(chartsBox);
    }
    if (documents.length > 0) {
      const docsBox = document.createElement('div');
      docsBox.className = 'chat-pdfs';
      for (const doc of documents) {
        docsBox.append(
          renderChatPdfCard(doc, {
            companyId: company?.id ?? null,
            threadId: activeThreadId,
            urlRegistry: pdfUrls,
          }),
        );
      }
      wrap.append(docsBox);
    }
    if (actions.length > 0) {
      const actionsBox = document.createElement('div');
      actionsBox.className = 'chat-actions';
      for (const action of actions) {
        actionsBox.append(renderChatActionCard(action, actionCardHost));
      }
      wrap.append(actionsBox);
    }
    if (msg.notices.length > 0) {
      const noticeBox = document.createElement('div');
      noticeBox.className = 'chat-notices';
      for (const notice of msg.notices) {
        const p = document.createElement('span');
        const link = document.createElement('a');
        link.href = '/planer/';
        link.textContent = 'Se KI-planene';
        p.append(notice, ' ', link);
        noticeBox.append(p);
      }
      wrap.append(noticeBox);
    }
    if (msg.level !== null) {
      const meta = document.createElement('div');
      meta.className = 'chat-msg-meta';
      const pill = document.createElement('span');
      pill.className = 'chat-level-pill';
      pill.textContent = KI_LEVEL_NAMES[msg.level] ?? msg.level;
      meta.append(pill);
      wrap.append(meta);
    }

    return wrap;
  }

  function createMessageElement(
    msg: KiChatMessage,
    options?: { thinkingOpen?: boolean; thinkingLabel?: string },
  ): HTMLElement {
    if (msg.role === 'user') {
      return createUserMessageElement(msg.content, msg.attachments);
    }
    return createAssistantMessageElement(msg, options);
  }

  function showMessages(messages: KiChatMessage[]): void {
    pdfUrls.revokeAll();
    messageList.replaceChildren();
    const hasMessages = messages.length > 0;
    welcome.dataset.compact = hasMessages ? 'true' : 'false';
    show(messageList, hasMessages);
    for (const msg of messages) {
      messageList.append(createMessageElement(msg));
    }
    if (hasMessages) scrollToBottom();
  }

  let activeStreamController: AbortController | null = null;
  let openThreadGen = 0;

  function abortActiveStream(): void {
    if (activeStreamController !== null) {
      activeStreamController.abort();
      activeStreamController = null;
    }
  }

  function startFreshView(): void {
    abortActiveStream();
    openThreadGen += 1;
    activeThreadId = null;
    pendingVoucherFiles.clear();
    threadVoucherFiles = [];
    clearStatus(chatError);
    showMessages([]);
    renderThreads();
    chatInput.focus();
  }

  async function openThread(threadId: number): Promise<void> {
    if (company === undefined) return;
    abortActiveStream();
    const gen = ++openThreadGen;
    pendingVoucherFiles.clear();
    threadVoucherFiles = [];
    clearStatus(chatError);
    try {
      const detail = await getKiChatThread(company.id, threadId);
      if (gen !== openThreadGen) return;
      activeThreadId = detail.id;
      showMessages(detail.messages);
      renderThreads();
    } catch (error) {
      if (gen !== openThreadGen) return;
      setStatus(
        chatError,
        error instanceof ApiError ? error.message : 'Fikk ikke åpnet samtalen.',
      );
    }
  }

  async function removeThread(threadId: number): Promise<void> {
    if (company === undefined) return;
    clearStatus(chatError);
    if (activeThreadId === threadId) abortActiveStream();
    try {
      await deleteKiChatThread(company.id, threadId);
      threads = threads.filter((item) => item.id !== threadId);
      if (activeThreadId === threadId) {
        startFreshView();
      } else {
        renderThreads();
      }
    } catch (error) {
      setStatus(
        chatError,
        error instanceof ApiError ? error.message : 'Fikk ikke slettet samtalen.',
      );
    }
  }

  function upsertThreadSummary(summary: KiChatThreadSummary): void {
    threads = [summary, ...threads.filter((item) => item.id !== summary.id)];
    renderThreads();
  }

  async function sendQuestion(
    rawText: string,
    explicitLevel?: KiLevel,
    explicitAttachments?: KiChatAttachmentInput[],
  ): Promise<void> {
    if (company === undefined || sending) return;
    if (explicitAttachments === undefined && kiInputs?.isReadingFiles('ki-chat')) {
      const waitGen = openThreadGen;
      setBusy(true);
      chatSend.textContent = t('Leser …', 'Reading …');
      clearStatus(chatError);
      await kiInputs.waitForPendingReads('ki-chat');
      if (waitGen !== openThreadGen) {
        setBusy(false);
        return;
      }
      setBusy(false);
    }
    const attachments = explicitAttachments ?? kiInputs?.attachments('ki-chat') ?? [];
    const turnVoucherFiles =
      explicitAttachments === undefined ? (kiInputs?.attachmentFiles('ki-chat') ?? []) : [];
    const summaries =
      explicitAttachments !== undefined
        ? explicitAttachments.map((att) => ({
            filename: att.filename,
            content_type: att.content_type ?? null,
            page_count: att.page_count ?? null,
            char_count: att.text.length,
            truncated: att.truncated ?? false,
          }))
        : (kiInputs?.attachmentSummaries('ki-chat') ?? []);
    const trimmed = rawText.trim();
    if (trimmed === '' && attachments.length === 0) return;
    const text = trimmed !== '' ? trimmed : defaultAttachmentQuestion(attachments.length);

    clearStatus(chatError);
    setBusy(true);

    // Ensure a thread exists before streaming the first question.
    let targetThreadId = activeThreadId;
    try {
      if (targetThreadId === null) {
        const created = await createKiChatThread(company.id);
        targetThreadId = created.id;
        activeThreadId = created.id;
        upsertThreadSummary({
          id: created.id,
          title: created.title,
          message_count: 0,
          preview: null,
          created_at: created.created_at,
          updated_at: created.updated_at,
        });
      }
    } catch (error) {
      setBusy(false);
      setStatus(
        chatError,
        error instanceof ApiError ? error.message : 'Fikk ikke startet ny samtale.',
      );
      return;
    }

    chatInput.value = '';
    chatInput.style.height = '';
    if (turnVoucherFiles.length > 0) {
      threadVoucherFiles = [...turnVoucherFiles];
    }
    if (explicitAttachments === undefined) kiInputs?.clearAttachments('ki-chat');
    welcome.dataset.compact = 'true';
    show(messageList, true);

    // Optimistically show the user's message and a live assistant placeholder.
    const userEl = createUserMessageElement(text, summaries);
    const assistantWrap = document.createElement('article');
    assistantWrap.className = 'chat-msg chat-msg--assistant';
    const liveThink = createLiveThinkingBlock({
      initialPhase: 'tenker',
      loaderSize: 30,
    });
    const liveBubble = document.createElement('div');
    liveBubble.className = 'chat-bubble chat-streaming-cursor';
    liveBubble.hidden = true;
    const liveCharts = document.createElement('div');
    liveCharts.className = 'chat-charts';
    liveCharts.hidden = true;
    const livePdfs = document.createElement('div');
    livePdfs.className = 'chat-pdfs';
    livePdfs.hidden = true;
    assistantWrap.append(liveThink.element, liveBubble, liveCharts, livePdfs);
    messageList.append(userEl, assistantWrap);
    scrollToBottom();

    let streamedText = '';
    let streamedCharts = 0;
    let streamedDocs = 0;
    let buildingPdfEl: HTMLElement | null = null;
    const level = explicitLevel ?? kiInputs?.level('ki-chat') ?? 'free';
    const controller = new AbortController();
    activeStreamController = controller;
    let userPersisted = false;

    try {
      const turn = await streamKiChatMessage(
        company.id,
        targetThreadId,
        text,
        level,
        {
          attachments,
          onStart: (info) => {
            userPersisted = true;
            upsertThreadSummary({
              id: info.thread_id,
              title: info.thread_title,
              message_count: 1,
              preview: text.slice(0, 120),
              created_at: info.user_message.created_at,
              updated_at: info.user_message.created_at,
            });
          },
          onStatus: (status) => {
            if (controller.signal.aborted) return;
            liveThink.setPhase(status.fase, status.detalj);
            if (status.fase === 'bygger_pdf' && (streamedText !== '' || streamedDocs > 0)) {
              if (buildingPdfEl === null) {
                buildingPdfEl = renderBuildingPdfCard(status.detalj);
                livePdfs.append(buildingPdfEl);
              }
              show(livePdfs, true);
            }
            scrollToBottom();
          },
          onThinking: (piece) => {
            if (controller.signal.aborted) return;
            liveThink.appendThinking(piece);
            scrollToBottom();
          },
          onDelta: (piece) => {
            if (controller.signal.aborted) return;
            if (streamedText === '') {
              liveThink.finish();
            }
            streamedText += piece;
            show(liveBubble, true);
            liveBubble.replaceChildren(renderMarkdown(streamedText));
            scrollToBottom();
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
            scrollToBottom();
          },
          onChart: (chart) => {
            if (controller.signal.aborted) return;
            if (streamedText === '' && streamedCharts === 0 && streamedDocs === 0) {
              liveThink.finish();
            }
            streamedCharts += 1;
            if (streamedText === '') show(liveBubble, false);
            show(liveCharts, true);
            liveCharts.append(renderChartCard(chart));
            scrollToBottom();
          },
          onDocument: (doc) => {
            if (controller.signal.aborted) return;
            if (streamedText === '' && streamedCharts === 0 && streamedDocs === 0) {
              liveThink.finish();
            }
            if (buildingPdfEl !== null) {
              buildingPdfEl.remove();
              buildingPdfEl = null;
            }
            streamedDocs += 1;
            if (streamedText === '') show(liveBubble, false);
            show(livePdfs, true);
            livePdfs.append(
              renderChatPdfCard(doc, {
                companyId: company?.id ?? null,
                threadId: targetThreadId,
                urlRegistry: pdfUrls,
              }),
            );
            scrollToBottom();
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
      const finalProposals = (finalMsg as KiChatMessageWithActions).proposed_actions ?? [];
      if (threadVoucherFiles.length > 0) {
        for (const proposal of finalProposals) {
          if (
            !proposal.executed &&
            proposal.action_id !== null &&
            (proposal.action_type === 'utkast_manuelt_bilag' ||
              proposal.action_type === 'utkast_kontantstrom')
          ) {
            pendingVoucherFiles.set(proposal.action_id, [...threadVoucherFiles]);
          }
        }
      }
      assistantWrap.replaceWith(
        createMessageElement(finalMsg, {
          thinkingOpen: thought.wasOpen,
          thinkingLabel: thought.label,
        }),
      );
      upsertThreadSummary(turn.thread);
      scrollToBottom();
      // Refresh weekly quota percentage and available levels right after a turn.
      void kiInputs?.refresh();
      if (
        forwardRecurringPrefillFromChat(
          finalProposals,
          company,
          text,
          explicitLevel ?? kiInputs?.level('ki-chat') ?? 'free',
        )
      ) {
        return;
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        if (!userPersisted) {
          userEl.remove();
          assistantWrap.remove();
        }
        return;
      }
      liveThink.finish();
      liveBubble.classList.remove('chat-streaming-cursor');
      if (!userPersisted) {
        userEl.remove();
      }
      if (streamedText === '' && streamedCharts === 0 && streamedDocs === 0) {
        assistantWrap.remove();
      }
      setStatus(
        chatError,
        error instanceof ApiError ? error.message : 'KI svarte ikke akkurat nå. Prøv igjen.',
      );
    } finally {
      if (activeStreamController === controller) activeStreamController = null;
      setBusy(false);
      chatInput.focus();
    }
  }

  chatForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void sendQuestion(chatInput.value);
  });

  chatInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      void sendQuestion(chatInput.value);
    }
  });

  chatInput.addEventListener('input', () => {
    chatInput.style.height = 'auto';
    chatInput.style.height = `${Math.min(chatInput.scrollHeight, 192)}px`;
  });

  newChatBtn.addEventListener('click', () => {
    if (sending) return;
    sidebar.dataset.open = 'false';
    sidebarToggle.setAttribute('aria-expanded', 'false');
    startFreshView();
  });

  sidebarToggle.addEventListener('click', () => {
    const next = sidebar.dataset.open !== 'true';
    sidebar.dataset.open = next ? 'true' : 'false';
    sidebarToggle.setAttribute('aria-expanded', next ? 'true' : 'false');
  });

  for (const btn of suggestionButtons) {
    btn.addEventListener('click', () => {
      const prompt = btn.dataset.suggestion ?? '';
      if (prompt !== '') void sendQuestion(prompt);
    });
  }

  async function mount(): Promise<void> {
    const session = await loadSession();
    if (session === null) {
      redirectToLogin();
      return;
    }

    if (!isKiAvailable()) {
      show(el('#chat-loading'), false);
      show(el('#chat-selfhosted'), true);
      return;
    }

    let companies: Company[];
    try {
      companies = await loadCompanies();
    } catch {
      show(el('#chat-loading'), false);
      setStatus(pageStatus, 'Fikk ikke hentet selskapene. Last siden på nytt.');
      return;
    }

    company = currentCompany(companies);
    if (company === undefined) {
      show(el('#chat-loading'), false);
      setStatus(pageStatus, 'Opprett eller velg et selskap før du bruker KI-chat.');
      return;
    }

    el('#chat-company-label').textContent = company.name;
    el('#chat-subtitle').textContent =
      `Svarene bygger direkte på resultatregnskapet, balansen, fakturaene, fristene og bilagene til ${company.name}.`;
    const isAdmin = canInCompany(company, 'organization:manage');
    // Match `#agent-vis` on `/organisasjon/#tilgang`: any company member who
    // can read the books can invite their own AI assistant with an API key.
    show(el('#sidebar-invite-ai-link'), canInCompany(company, 'ledger:read'));
    show(el('#sidebar-settings-link'), isAdmin);

    const kiOn = company.ki_enabled !== false;
    show(el('#chat-off-banner'), !kiOn);
    show(el('#chat-turn-on'), !kiOn && isAdmin);
    if (!kiOn) {
      el('#chat-off-text').textContent =
        `KI er slått av for ${company.name}. Ingen regnskapstall eller spørsmål sendes til Løynd mens bryteren er av.`;
    }

    show(el('#chat-loading'), false);
    show(shell, true);
    setBusy(false);

    const companyId = company.id;
    kiInputs = mountKiInputs(() => companyId);
    await Promise.all([
      listKiChatThreads(companyId)
        .then((list) => {
          threads = list;
          renderThreads();
        })
        .catch((error: unknown) => {
          // Leave sidebar empty rather than blocking chat.
          reportUnexpectedError(error);
        }),
      kiInputs.refresh(),
    ]);

    const threadHandoff = consumeKiHandoff('ki_chat_thread', company.id);
    if (threadHandoff !== null) {
      await openThread(threadHandoff.threadId);
      if (!threads.some((item) => item.id === threadHandoff.threadId)) {
        try {
          threads = await listKiChatThreads(company.id);
          renderThreads();
        } catch (error) {
          reportUnexpectedError(error);
        }
      }
      chatInput.focus();
      return;
    }

    const handoff = consumeKiHandoff('ki_chat', company.id);
    if (handoff !== null && kiOn && canInCompany(company, 'ledger:write')) {
      void sendQuestion(handoff.prompt, handoff.level, handoff.attachments);
    }
  }

  void mount();
}

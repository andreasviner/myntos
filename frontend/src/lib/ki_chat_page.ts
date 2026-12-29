/**
 * Client-side controller for the `/ki/` accounting chat page.
 *
 * The page is a list of saved conversations beside the one on screen. The
 * conversation itself (questions, streaming, charts, PDFs and drafts to approve)
 * is `ki_conversation/`, the same one every other KI box in Myntos holds.
 */

import {
  ApiError,
  deleteKiChatThread,
  listKiChatThreads,
  type Company,
  type KiChatThreadSummary,
} from './api';
import { reportUnexpectedError } from './clienterrors';
import { currentCompany, loadCompanies } from './company';
import { clearStatus, el, setStatus, show } from './dom';
import { isKiAvailable } from './features';
import { t } from './i18n';
import { mountComposer } from './ki_conversation/composer';
import { mountConversation, type Conversation } from './ki_conversation/conversation';
import { formatThreadTime } from './kichat';
import { mountKiInputs, type KiInputs } from './kiinput';
import { consumeKiHandoff } from './kirouter';
import { canInCompany, loadSession, redirectToLogin } from './session';

/**
 * Read the prompt text directly from the visible starter chip label so the
 * translated English text is sent when the UI is in English (and restored
 * Norwegian text is sent when switched back to Bokmål).
 */
export function readSuggestionPrompt(button: Pick<HTMLElement, 'textContent'>): string {
  return (button.textContent ?? '').trim();
}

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
  let openingThreadId: number | null = null;
  const deletingThreads = new Set<number>();

  const conversation: Conversation = mountConversation({
    composer: mountComposer(chatForm, chatInput, () => void conversation.ask()),
    send: chatSend,
    sendLabel: () => t('Send', 'Send'),
    inputId: 'ki-chat',
    inputs: () => kiInputs,
    company: () => company,
    list: messageList,
    error: chatError,
    scroller: messagesScroller,
    contextSlot: el('#chat-context-warning'),
    onOpen: (open) => {
      welcome.dataset.compact = String(open);
      show(messageList, open);
    },
    onBusy: drawBox,
    onNewChat: () => {
      openingThreadId = null;
      renderThreads();
      chatInput.focus();
    },
    onThread: (thread) => {
      threads = [thread, ...threads.filter((item) => item.id !== thread.id)];
      renderThreads();
    },
  });

  function mayAsk(): boolean {
    return company !== undefined && company.ki_enabled !== false && canInCompany(company, 'ledger:write');
  }

  /** The box is closed to somebody who may not ask, and its buttons while an answer is on its way. */
  function drawBox(busy: boolean): void {
    const closed = !mayAsk();
    chatInput.disabled = closed;
    chatSend.disabled = busy || closed;
    kiInputs?.setAttachmentsDisabled('ki-chat', busy || closed);
    for (const button of suggestionButtons) button.disabled = busy || closed;
  }

  function renderThreads(): void {
    for (const row of [...threadList.querySelectorAll('.thread-row')]) row.remove();
    show(threadEmpty, threads.length === 0);
    const canDelete = company !== undefined && canInCompany(company, 'ledger:write');

    for (const thread of threads) {
      const isActive = thread.id === conversation.threadId();
      const row = document.createElement('div');
      row.className = 'thread-row';
      row.setAttribute('role', 'listitem');
      row.dataset.active = isActive ? 'true' : 'false';

      const openBtn = document.createElement('button');
      openBtn.type = 'button';
      openBtn.className = 'thread-open';
      if (isActive) openBtn.setAttribute('aria-current', 'true');
      const titleSpan = document.createElement('span');
      titleSpan.className = 'thread-title';
      titleSpan.setAttribute('data-no-translate', '');
      titleSpan.textContent = thread.title;
      const metaSpan = document.createElement('span');
      metaSpan.className = 'thread-meta';
      metaSpan.textContent = formatThreadTime(thread.updated_at);
      openBtn.append(titleSpan, metaSpan);
      openBtn.addEventListener('click', () => {
        if (conversation.isBusy() || deletingThreads.has(thread.id)) return;
        closeSidebar();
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
        delBtn.disabled = deletingThreads.has(thread.id);
        delBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          if (conversation.isBusy() || deletingThreads.has(thread.id)) return;
          if (
            !window.confirm(
              t(`Slette samtalen «${thread.title}»?`, `Delete conversation "${thread.title}"?`),
            )
          )
            return;
          delBtn.disabled = true;
          void removeThread(thread.id);
        });
        row.append(delBtn);
      }

      threadList.append(row);
    }
  }

  function closeSidebar(): void {
    sidebar.dataset.open = 'false';
    sidebarToggle.setAttribute('aria-expanded', 'false');
  }

  function startFreshView(): void {
    openingThreadId = null;
    conversation.clear();
    renderThreads();
    chatInput.focus();
  }

  async function openThread(threadId: number): Promise<void> {
    openingThreadId = threadId;
    try {
      await conversation.open(threadId);
    } finally {
      if (openingThreadId === threadId) openingThreadId = null;
    }
    renderThreads();
  }

  async function removeThread(threadId: number): Promise<void> {
    if (company === undefined || deletingThreads.has(threadId)) return;
    deletingThreads.add(threadId);
    clearStatus(chatError);
    let removed = false;
    try {
      await deleteKiChatThread(company.id, threadId);
      removed = true;
    } catch (error) {
      setStatus(
        chatError,
        error instanceof ApiError ? error.message : 'Fikk ikke slettet samtalen.',
      );
    } finally {
      deletingThreads.delete(threadId);
    }
    if (removed) {
      threads = threads.filter((item) => item.id !== threadId);
      if (conversation.threadId() === threadId || openingThreadId === threadId) {
        startFreshView();
        return;
      }
    }
    renderThreads();
  }

  newChatBtn.addEventListener('click', () => {
    if (conversation.isBusy()) return;
    closeSidebar();
    startFreshView();
  });

  sidebarToggle.addEventListener('click', () => {
    const next = sidebar.dataset.open !== 'true';
    sidebar.dataset.open = next ? 'true' : 'false';
    sidebarToggle.setAttribute('aria-expanded', next ? 'true' : 'false');
  });

  for (const btn of suggestionButtons) {
    btn.addEventListener('click', () => {
      const prompt = readSuggestionPrompt(btn);
      if (prompt !== '') void conversation.ask(prompt);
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
    // Match `#agent-vis` on `/organisasjon/#tilgang`: only roles with
    // `agent_key:create` can invite their own AI assistant with an API key.
    show(el('#sidebar-invite-ai-link'), canInCompany(company, 'agent_key:create'));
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

    const companyId = company.id;
    kiInputs = mountKiInputs(() => companyId);
    drawBox(false);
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
    drawBox(conversation.isBusy());

    const threadHandoff = consumeKiHandoff('ki_chat_thread', company.id);
    if (threadHandoff !== null) {
      kiInputs.setLevel?.(threadHandoff.level);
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
    if (handoff !== null && mayAsk()) {
      void conversation.ask(handoff.prompt, {
        level: handoff.level,
        attachments: handoff.attachments,
      });
    }
  }

  void mount();
}

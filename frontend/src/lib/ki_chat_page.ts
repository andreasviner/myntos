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
    onOpen: (open) => {
      welcome.dataset.compact = String(open);
      show(messageList, open);
    },
    onBusy: drawBox,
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
      const row = document.createElement('div');
      row.className = 'thread-row';
      row.setAttribute('role', 'listitem');
      row.dataset.active = thread.id === conversation.threadId() ? 'true' : 'false';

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
        if (conversation.isBusy()) return;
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
        delBtn.addEventListener('click', (event) => {
          event.stopPropagation();
          if (conversation.isBusy()) return;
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

  function closeSidebar(): void {
    sidebar.dataset.open = 'false';
    sidebarToggle.setAttribute('aria-expanded', 'false');
  }

  function startFreshView(): void {
    conversation.clear();
    renderThreads();
    chatInput.focus();
  }

  async function openThread(threadId: number): Promise<void> {
    await conversation.open(threadId);
    renderThreads();
  }

  async function removeThread(threadId: number): Promise<void> {
    if (company === undefined) return;
    clearStatus(chatError);
    try {
      await deleteKiChatThread(company.id, threadId);
      threads = threads.filter((item) => item.id !== threadId);
      if (conversation.threadId() === threadId) startFreshView();
      else renderThreads();
    } catch (error) {
      setStatus(
        chatError,
        error instanceof ApiError ? error.message : 'Fikk ikke slettet samtalen.',
      );
    }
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
      const prompt = btn.dataset.suggestion ?? '';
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
    drawBox(false);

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
    if (handoff !== null && mayAsk()) {
      void conversation.ask(handoff.prompt, {
        level: handoff.level,
        attachments: handoff.attachments,
      });
    }
  }

  void mount();
}

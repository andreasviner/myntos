/**
 * A conversation with the KI, the same wherever it is held: `/ki/`, the help
 * window, Kontohjelp and Analyse.
 *
 * There is one of these so that every box can do the same things. An answer may
 * hold text, charts, PDFs and drafts to approve (an invoice, a voucher, a credit
 * note), and a page that drew only some of them would have a KI that is worse
 * than the one next door. A page brings its box and says what is special to it;
 * nothing in here knows which page it is on.
 *
 * What a person wrote goes through `chat_user_message.ts` only, never through
 * the Markdown renderer.
 */

import {
  ApiError,
  compactKiChatThread,
  createKiChatThread,
  getKiChatThread,
  streamKiChatMessage,
  type Company,
  type KiChatAttachmentInput,
  type KiChatAttachmentSummary,
  type KiChatMessage,
  type KiChatSurface,
  type KiChatThreadSummary,
  type KiLevel,
} from '../api';
import type { ChatActionProposal, KiChatMessageWithActions } from '../api_autopost';
import { createUserChatMessageElement } from '../chat_user_message';
import { createPdfUrlRegistry } from '../chatpdf';
import { clearStatus, setStatus } from '../dom';
import { t } from '../i18n';
import { forwardRecurringPrefillFromChat } from '../ki_chat_action_card';
import { createKiContextWarning } from '../ki_context_warning';
import { defaultAttachmentQuestion } from '../kiattachments';
import { isAvailable, type KiInputs } from '../kiinput';
import { buildOpenChatThreadHandoff, storeKiHandoff } from '../kirouter';
import type { Composer } from './composer';
import { createLiveAnswer } from './live';
import {
  createAssistantMessage,
  createCompactionMessage,
  type MessageContext,
} from './message';

/** Drafts that become a voucher, which the files of the question can be archived on. */
const VOUCHER_DRAFTS: ReadonlySet<string> = new Set(['utkast_manuelt_bilag', 'utkast_kontantstrom']);
/** This close to the end counts as reading along, so the page follows the answer. */
const NEAR_END_PX = 80;

export interface ConversationOptions {
  composer: Composer;
  send: HTMLButtonElement;
  /** What the button says when it can be pressed. */
  sendLabel: () => string;
  /** The `id` of the page's `KiInput` box. */
  inputId: string;
  inputs: () => KiInputs | null;
  company: () => Company | undefined;
  /** Where the messages go. */
  list: HTMLElement;
  error: HTMLElement;
  /** The element that scrolls. Without one the page does, and is moved only when a question is asked. */
  scroller?: HTMLElement;
  /** The page the person is on, so «here» in a question means something. */
  page?: string;
  surface?: KiChatSurface;
  /** A narrow place, such as the help window. */
  compact?: boolean;
  /** A link to `/ki/`, which then opens this conversation and not an empty page. */
  fullChat?: HTMLAnchorElement;
  /** Optional host slot for the context > 50% warning banner (defaults to right after `list`). */
  contextSlot?: HTMLElement | null;
  /** Whether there is anything in the conversation. */
  onOpen?: (open: boolean) => void;
  onBusy?: (busy: boolean) => void;
  onThread?: (thread: KiChatThreadSummary) => void;
  /** Called when the user clicks «Start ny samtale» in the context warning banner. */
  onNewChat?: () => void;
}

/** A question handed over from another page, with the level and files chosen there. */
export interface HandedOver {
  level?: KiLevel;
  attachments?: KiChatAttachmentInput[];
}

export interface Conversation {
  /** Ask what is in the box, or `question`. Nothing happens while an answer is on its way. */
  ask(question?: string, given?: HandedOver): Promise<void>;
  /** Show a saved conversation and go on with it. False when it could not be fetched. */
  open(threadId: number): Promise<boolean>;
  /** Start over. What was said stays in the list on `/ki/`. */
  clear(): void;
  threadId(): number | null;
  isBusy(): boolean;
  isOpen(): boolean;
}

function summaryOf(file: KiChatAttachmentInput): KiChatAttachmentSummary {
  return {
    filename: file.filename,
    content_type: file.content_type ?? null,
    page_count: file.page_count ?? null,
    char_count: file.text.length,
    truncated: file.truncated ?? false,
  };
}

function createUserMessage(
  content: string,
  attachments: readonly KiChatAttachmentSummary[] | null | undefined,
): HTMLElement {
  return createUserChatMessageElement({
    content,
    attachments,
    articleClass: 'chat-msg chat-msg--user',
    bubbleClass: 'chat-bubble',
  });
}

export function mountConversation(options: ConversationOptions): Conversation {
  const { composer, send, inputId, list, scroller } = options;
  const pdfUrls = createPdfUrlRegistry();
  // The files of a question, kept until its draft is approved: they are archived on the voucher.
  const filesOfDraft = new Map<number, File[]>();
  let latestFiles: File[] = [];
  let thread: number | null = null;
  let busy = false;
  let loadingThread = false;
  let following = true;
  // Which conversation is on screen. An answer to an earlier one is not drawn in this one.
  let current = 0;
  let stream: AbortController | null = null;

  const level = (): KiLevel => options.inputs()?.level(inputId) ?? 'free';

  const contextWarning = createKiContextWarning({
    slot: options.contextSlot,
    compact: options.compact ?? false,
    isLevelAvailable: (nextLevel) => {
      const st = options.inputs()?.status() ?? null;
      return st !== null && isAvailable(nextLevel, st);
    },
    onSwitchLevel: (nextLevel) => {
      options.inputs()?.setLevel?.(nextLevel);
    },
    onCompact: async () => {
      const company = options.company();
      if (company === undefined || thread === null || busy || loadingThread) return;
      const mine = current;
      setBusy(true, t('Komprimerer …', 'Compacting …'));
      try {
        const res = await compactKiChatThread(company.id, thread, level());
        if (mine !== current) return;
        const summaryText =
          res.compaction_message?.content ??
          res.message?.content ??
          res.summary ??
          '';
        const divider = createCompactionMessage(summaryText);
        list.append(divider);
        showLatest(divider);
        if (res.thread !== undefined) {
          options.onThread?.(res.thread);
        }
        contextWarning.update(res.context_usage ?? null);
      } finally {
        if (mine === current) setBusy(false);
      }
    },
    onNewChat: () => {
      clearConversation();
      options.onNewChat?.();
    },
  });
  if (
    (options.contextSlot === undefined || options.contextSlot === null) &&
    typeof list.after === 'function'
  ) {
    list.after(contextWarning.element);
  }

  const context: MessageContext = {
    company: options.company,
    threadId: () => thread,
    pdfUrls,
    compact: options.compact ?? false,
    actions: {
      getCompany: options.company,
      getActiveThreadId: () => thread,
      getLevel: level,
      pendingVoucherFiles: filesOfDraft,
      clearThreadVoucherFiles: () => {
        latestFiles = [];
      },
      onClarificationReply: (reply) => void ask(reply),
    },
  };

  scroller?.addEventListener('scroll', () => {
    following = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < NEAR_END_PX;
  });

  options.fullChat?.addEventListener('click', () => {
    const company = options.company();
    if (company === undefined || thread === null) return;
    storeKiHandoff(buildOpenChatThreadHandoff(company.id, thread, level()));
  });

  function follow(): void {
    if (scroller !== undefined && following) scroller.scrollTop = scroller.scrollHeight;
  }

  function showLatest(message: HTMLElement): void {
    following = true;
    if (scroller !== undefined) {
      follow();
      return;
    }
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    message.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'nearest' });
  }

  function setBusy(next: boolean, label: string = options.sendLabel()): void {
    busy = next;
    send.disabled = next;
    send.textContent = label;
    options.inputs()?.setAttachmentsDisabled(inputId, next);
    options.onBusy?.(next);
  }

  function fail(error: unknown, otherwise: string): void {
    setStatus(options.error, error instanceof ApiError ? error.message : otherwise);
  }

  /** Forget the conversation on screen, and stop listening to an answer on its way. */
  function leave(): void {
    current += 1;
    stream?.abort();
    stream = null;
    thread = null;
    loadingThread = false;
    filesOfDraft.clear();
    latestFiles = [];
    pdfUrls.revokeAll();
    contextWarning.reset();
    clearStatus(options.error);
    if (busy) setBusy(false);
  }

  function clearConversation(): void {
    leave();
    show([]);
  }

  function show(messages: KiChatMessage[]): void {
    list.replaceChildren(
      ...messages.map((message) =>
        message.role === 'user'
          ? createUserMessage(message.content, message.attachments)
          : message.role === 'compaction'
            ? createCompactionMessage(message.content)
            : createAssistantMessage(message, context),
      ),
    );
    options.onOpen?.(messages.length > 0);
    following = true;
    follow();
  }

  function keepFilesFor(proposals: readonly ChatActionProposal[]): void {
    if (latestFiles.length === 0) return;
    for (const { executed, action_id, action_type } of proposals) {
      if (!executed && action_id !== null && VOUCHER_DRAFTS.has(action_type)) {
        filesOfDraft.set(action_id, [...latestFiles]);
      }
    }
  }

  async function ask(question: string = composer.text, given: HandedOver = {}): Promise<void> {
    const company = options.company();
    if (company === undefined || busy || loadingThread) return;
    const mine = current;
    const inputs = options.inputs();
    const handedOver = given.attachments;
    clearStatus(options.error);

    if (handedOver === undefined && inputs?.isReadingFiles(inputId) === true) {
      setBusy(true, t('Leser …', 'Reading …'));
      try {
        await inputs.waitForPendingReads(inputId);
      } finally {
        if (mine === current) setBusy(false);
      }
      if (mine !== current) return;
      if (options.company()?.id !== company.id) return;
    }
    const attachments = handedOver ?? inputs?.attachments(inputId) ?? [];
    const summaries = handedOver?.map(summaryOf) ?? inputs?.attachmentSummaries(inputId) ?? [];
    const files = handedOver === undefined ? (inputs?.attachmentFiles(inputId) ?? []) : [];
    const typed = question.trim();
    if (typed === '' && attachments.length === 0) return;
    const text = typed !== '' ? typed : defaultAttachmentQuestion(attachments.length);
    const asked = given.level ?? level();

    setBusy(true, t('Svarer …', 'Answering …'));
    composer.set('');
    composer.sent();
    const controller = new AbortController();
    stream = controller;
    const userMessage = createUserMessage(text, summaries);
    const answer = createLiveAnswer(context, () => mine === current, follow, {
      signal: controller.signal,
      hasAttachments: attachments.length > 0,
    });
    list.append(userMessage, answer.element);
    options.onOpen?.(true);
    showLatest(answer.element);

    let received = false;
    try {
      if (thread === null) {
        const created = await createKiChatThread(company.id);
        if (mine !== current) return;
        thread = created.id;
      }
      const turn = await streamKiChatMessage(
        company.id,
        thread,
        text,
        asked,
        {
          currentPage: options.page,
          surface: options.surface,
          attachments,
          ...answer.handlers,
          onStart: (info) => {
            received = true;
            if (mine !== current) return;
            if (files.length > 0) latestFiles = files;
            if (handedOver === undefined) inputs?.clearAttachments(inputId);
            options.onThread?.({
              id: info.thread_id,
              title: info.thread_title,
              message_count: 1,
              preview: text.slice(0, 120),
              created_at: info.user_message.created_at,
              updated_at: info.user_message.created_at,
            });
          },
        },
        controller.signal,
      );
      if (mine !== current) return;
      const thought = answer.finish();
      const message = turn.assistant_message;
      const proposals = (message as KiChatMessageWithActions).proposed_actions ?? [];
      keepFilesFor(proposals);
      answer.element.replaceWith(
        createAssistantMessage(
          message.thinking || !thought.hasThinking
            ? message
            : { ...message, thinking: thought.thinking },
          context,
          { open: thought.wasOpen, label: thought.label },
        ),
      );
      follow();
      options.onThread?.(turn.thread);
      contextWarning.update(turn.context_usage);
      inputs?.answered(asked, turn.ki_level);
      forwardRecurringPrefillFromChat(proposals, company, text, asked);
    } catch (error) {
      // Somebody started over or opened another conversation: that is on screen now.
      if (mine !== current) return;
      answer.finish();
      answer.cutShort();
      if (!answer.hasContent()) answer.element.remove();
      if (!received) {
        // The question never arrived. It goes back in the box, so nothing has to be written again.
        userMessage.remove();
        if (typed !== '' && composer.text === '') composer.set(typed);
      }
      options.onOpen?.(list.childElementCount > 0);
      fail(error, t('KI svarte ikke akkurat nå. Prøv igjen.', 'The AI did not answer just now. Try again.'));
    } finally {
      answer.stop();
      if (stream === controller) stream = null;
      if (mine === current) {
        setBusy(false);
        composer.answered();
      }
    }
  }

  async function open(threadId: number): Promise<boolean> {
    const company = options.company();
    if (company === undefined) return false;
    leave();
    show([]);
    const mine = current;
    loadingThread = true;
    send.disabled = true;
    options.inputs()?.setAttachmentsDisabled(inputId, true);
    try {
      const saved = await getKiChatThread(company.id, threadId);
      if (mine !== current) return false;
      thread = saved.id;
      show(saved.messages);
      contextWarning.update(saved.context_usage);
      return true;
    } catch (error) {
      if (mine === current) {
        fail(error, t('Fikk ikke åpnet samtalen.', 'Could not open the conversation.'));
      }
      return false;
    } finally {
      if (mine === current) {
        loadingThread = false;
        send.disabled = busy;
        options.inputs()?.setAttachmentsDisabled(inputId, busy);
        options.onBusy?.(busy);
      }
    }
  }

  return {
    ask,
    open,
    clear: clearConversation,
    threadId: () => thread,
    isBusy: () => busy,
    isOpen: () => list.childElementCount > 0,
  };
}

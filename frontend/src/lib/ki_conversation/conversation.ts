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
import { defaultAttachmentQuestion } from '../kiattachments';
import type { KiInputs } from '../kiinput';
import { buildOpenChatThreadHandoff, storeKiHandoff } from '../kirouter';
import type { Composer } from './composer';
import { createLiveAnswer } from './live';
import { createAssistantMessage, type MessageContext } from './message';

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
  /** Whether there is anything in the conversation. */
  onOpen?: (open: boolean) => void;
  onBusy?: (busy: boolean) => void;
  onThread?: (thread: KiChatThreadSummary) => void;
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
  let following = true;
  // Which conversation is on screen. An answer to an earlier one is not drawn in this one.
  let current = 0;
  let stream: AbortController | null = null;

  const level = (): KiLevel => options.inputs()?.level(inputId) ?? 'free';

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
    filesOfDraft.clear();
    latestFiles = [];
    pdfUrls.revokeAll();
    clearStatus(options.error);
    if (busy) setBusy(false);
  }

  function show(messages: KiChatMessage[]): void {
    list.replaceChildren(
      ...messages.map((message) =>
        message.role === 'user'
          ? createUserMessage(message.content, message.attachments)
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
    if (company === undefined || busy) return;
    const mine = current;
    const inputs = options.inputs();
    const handedOver = given.attachments;
    clearStatus(options.error);

    if (handedOver === undefined && inputs?.isReadingFiles(inputId) === true) {
      setBusy(true, t('Leser …', 'Reading …'));
      await inputs.waitForPendingReads(inputId);
      if (mine !== current) return;
      setBusy(false);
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
    const userMessage = createUserMessage(text, summaries);
    const answer = createLiveAnswer(context, () => mine === current, follow);
    list.append(userMessage, answer.element);
    options.onOpen?.(true);
    showLatest(answer.element);

    const controller = new AbortController();
    stream = controller;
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
    const mine = current;
    try {
      const saved = await getKiChatThread(company.id, threadId);
      if (mine !== current) return false;
      thread = saved.id;
      show(saved.messages);
      return true;
    } catch (error) {
      if (mine === current) {
        fail(error, t('Fikk ikke åpnet samtalen.', 'Could not open the conversation.'));
      }
      return false;
    }
  }

  return {
    ask,
    open,
    clear: () => {
      leave();
      show([]);
    },
    threadId: () => thread,
    isBusy: () => busy,
    isOpen: () => list.childElementCount > 0,
  };
}

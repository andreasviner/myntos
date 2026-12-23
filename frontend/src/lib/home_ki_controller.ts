/**
 * Front-page «Hva kan jeg hjelpe med?» KI controller mounted inside `/`
 * once `#dashboard-view` has been cloned into the DOM.
 *
 * Shows the active answer, clarification, or invoice draft above the composer
 * (`#ki-home-form` sits beneath `#ki-home-answer`) so follow-up questions and
 * invoice revisions flow naturally top-to-bottom like chat, and only renders
 * compact attachment chips in `#ki-home-answer-question` after the input bar
 * clears its uploaded files.
 */
import {
  ApiError,
  createKiChatThread,
  streamRouteKiIntent,
  type Company,
  type FakturaDraft,
  type KiChatAttachmentInput,
  type KiChatAttachmentSummary,
  type KiLevel,
  type KiRouteDecision,
  type KiRouteFollowupContext,
} from './api';
import type { ChatActionProposal } from './api_autopost';
import { el, setStatus, show } from './dom';
import { mountInlineInvoiceFromDraft } from './faktura/inline_invoice_card';
import { renderHomeRouteSuggestion, tryForwardHomeRecurringPrefill } from './home_ki_route';
import type { KiWork } from './home_mynt';
import { t } from './i18n';
import { renderChatActionCard, type ChatActionCardHost } from './ki_chat_action_card';
import { defaultAttachmentQuestion, renderMessageAttachments } from './kiattachments';
import { renderMarkdown } from './kichat';
import { KI_LEVEL_NAMES, mountKiInputs, type KiInputs } from './kiinput';
import { buildOpenChatThreadHandoff, safeRouteHref, storeKiHandoff } from './kirouter';
import {
  createLiveThinkingBlock,
  createSavedThinkingBlock,
  type LiveThinkingController,
} from './kithinking';
import { canInCompany } from './session';

export interface HomeKiController {
  clear(): void;
  setCompany(company: Company | null, kiAvailable: boolean): void;
}

export interface HomeKiControllerOptions {
  onInvoiceIssued?: () => void;
  /** Told when the AI starts on a question, starts on the answer, or stops without one. */
  onWork?: (work: KiWork) => void;
}

export function mountHomeKiController(
  getCompany: () => Company | null,
  controllerOptions: HomeKiControllerOptions = {},
): HomeKiController {
  const kiWelcome = el('#ki-welcome');
  const kiHomeForm = el<HTMLFormElement>('#ki-home-form');
  const kiHomeInput = el<HTMLTextAreaElement>('#ki-home-input');
  const kiHomeSend = el<HTMLButtonElement>('#ki-home-send');
  const kiHomeStatus = el<HTMLParagraphElement>('#ki-home-status');
  const kiHomeAnswer = el<HTMLDivElement>('#ki-home-answer');
  const kiHomeAnswerTitle = el<HTMLSpanElement>('#ki-home-answer-title');
  const kiHomeAnswerLevel = el<HTMLSpanElement>('#ki-home-answer-level');
  const kiHomeAnswerClose = el<HTMLButtonElement>('#ki-home-answer-close');
  const kiHomeAnswerQuestion = el<HTMLParagraphElement>('#ki-home-answer-question');
  const kiHomeAnswerThinking = el<HTMLDivElement>('#ki-home-answer-thinking');
  const kiHomeAnswerBody = el<HTMLDivElement>('#ki-home-answer-body');
  const kiHomeAnswerProposals = el<HTMLDivElement>('#ki-home-answer-proposals');
  const kiHomeAnswerNotices = el<HTMLUListElement>('#ki-home-answer-notices');
  const kiHomeAnswerActions = el<HTMLDivElement>('#ki-home-answer-actions');
  const defaultHomePlaceholder = kiHomeInput.placeholder;
  const onWork = controllerOptions.onWork ?? (() => {});

  let kiInputs: KiInputs | null = null;
  let routing = false;
  let activeRouteController: AbortController | null = null;
  let activeLiveThink: LiveThinkingController | null = null;
  let movingToChat = false;
  let movedThreadId: number | null = null;
  let pendingThreadPromise: Promise<number | null> | null = null;
  let lastInlineTurn: KiRouteFollowupContext | null = null;
  let activeInvoiceDraftId: number | null = null;
  let activeTurnState: {
    promptText: string;
    answerText: string;
    decision: KiRouteDecision;
    chosenLevel: KiLevel;
    thinkingText: string | null;
    attachments?: KiChatAttachmentInput[];
    proposals: ChatActionProposal[];
  } | null = null;
  const emptyVoucherFiles = new Map<number, File[]>();

  async function ensureActiveThread(): Promise<number | null> {
    if (movedThreadId !== null) return movedThreadId;
    if (pendingThreadPromise !== null) return pendingThreadPromise;
    const activeCompany = getCompany();
    const turn = activeTurnState;
    if (activeCompany === null || turn === null) return null;
    const companyId = activeCompany.id;
    pendingThreadPromise = (async () => {
      const created = await createKiChatThread(companyId, {
        initial_turn: {
          user_content: turn.promptText,
          assistant_content: turn.answerText,
          level: turn.decision.ki_level ?? null,
          requested_level: turn.chosenLevel,
          thinking: turn.thinkingText,
          notices: turn.decision.notices ?? [],
          user_attachments: turn.attachments,
          proposed_actions: turn.proposals.map((item) => ({
            action_type: item.action_type,
            payload: item.payload,
          })),
        },
      });
      movedThreadId = created.id;
      const seededAssistant = created.messages.find((msg) => msg.role === 'assistant');
      const savedActions = seededAssistant?.proposed_actions ?? [];
      if (savedActions.length === turn.proposals.length) {
        savedActions.forEach((saved, idx) => {
          const target = turn.proposals[idx];
          if (target !== undefined && saved.action_id !== null) {
            target.action_id = saved.action_id;
          }
        });
      } else if (savedActions.length > 0) {
        const remaining = [...savedActions];
        for (const target of turn.proposals) {
          const matchIdx = remaining.findIndex(
            (saved) => saved.action_type === target.action_type && saved.action_id !== null,
          );
          if (matchIdx >= 0) {
            const [matched] = remaining.splice(matchIdx, 1);
            if (matched !== undefined && matched.action_id !== null) {
              target.action_id = matched.action_id;
            }
          }
        }
      }
      return created.id;
    })();
    try {
      return await pendingThreadPromise;
    } finally {
      pendingThreadPromise = null;
    }
  }

  function makeActionCardHost(chosenLevel: KiLevel): ChatActionCardHost {
    return {
      surface: 'frontpage',
      getCompany: () => getCompany() ?? undefined,
      getActiveThreadId: () => movedThreadId,
      ensureThread: ensureActiveThread,
      getLevel: () => chosenLevel,
      pendingVoucherFiles: emptyVoucherFiles,
      clearThreadVoucherFiles: () => {},
      onInvoiceDraftReady: (draft) => {
        activeInvoiceDraftId = draft.id;
        kiHomeInput.placeholder = t(
          'Skriv endringer på fakturaen (f.eks. ny pris eller forfall), eller spør om noe nytt …',
          'Type invoice changes (e.g. new price or due date), or ask something new …',
        );
      },
      onInvoiceIssued: () => {
        activeInvoiceDraftId = null;
        if (defaultHomePlaceholder !== '') {
          kiHomeInput.placeholder = defaultHomePlaceholder;
        }
        controllerOptions.onInvoiceIssued?.();
      },
      onInvoiceDiscarded: () => {
        activeInvoiceDraftId = null;
        if (defaultHomePlaceholder !== '') {
          kiHomeInput.placeholder = defaultHomePlaceholder;
        }
      },
      onClarificationReply: (replyText) => {
        void submitHomeKi(replyText);
      },
    };
  }

  function abortActiveRoute(): void {
    if (activeLiveThink !== null) {
      activeLiveThink.stop();
      activeLiveThink = null;
    }
    if (activeRouteController !== null) {
      activeRouteController.abort();
      activeRouteController = null;
      onWork('stopped');
    }
  }

  function clearInlineAnswer(): void {
    abortActiveRoute();
    movedThreadId = null;
    pendingThreadPromise = null;
    movingToChat = false;
    lastInlineTurn = null;
    activeInvoiceDraftId = null;
    activeTurnState = null;
    delete kiHomeAnswer.dataset.mode;
    show(kiHomeAnswer, false);
    kiHomeAnswerTitle.textContent = t('Svar', 'Answer');
    kiHomeAnswerQuestion.replaceChildren();
    show(kiHomeAnswerQuestion, false);
    kiHomeAnswerThinking.replaceChildren();
    show(kiHomeAnswerThinking, false);
    kiHomeAnswerBody.classList.remove('ki-home-streaming');
    kiHomeAnswerBody.replaceChildren();
    show(kiHomeAnswerBody, true);
    kiHomeAnswerProposals.replaceChildren();
    show(kiHomeAnswerProposals, false);
    kiHomeAnswerNotices.replaceChildren();
    show(kiHomeAnswerNotices, false);
    kiHomeAnswerActions.replaceChildren();
    delete kiHomeAnswerLevel.dataset.level;
    show(kiHomeAnswerLevel, false);
    if (defaultHomePlaceholder !== '') {
      kiHomeInput.placeholder = defaultHomePlaceholder;
    }
  }

  /**
   * Render only compact file-attachment chips (never echoing the user's typed
   * prompt text inside the `SVAR` card).
   */
  function renderAttachmentHeader(summaries?: readonly KiChatAttachmentSummary[]): void {
    kiHomeAnswerQuestion.replaceChildren();
    const attEl = renderMessageAttachments(summaries);
    if (attEl !== null) {
      attEl.style.justifyContent = 'flex-start';
      attEl.style.marginTop = '0';
      kiHomeAnswerQuestion.append(attEl);
      show(kiHomeAnswerQuestion, true);
      return;
    }
    show(kiHomeAnswerQuestion, false);
  }

  function renderInlineAnswer(
    decision: KiRouteDecision,
    promptText: string,
    chosenLevel: KiLevel,
    options?: {
      thinkingOpen?: boolean;
      thinkingLabel?: string;
      fallbackThinking?: string;
      attachments?: KiChatAttachmentInput[];
      attachmentSummaries?: KiChatAttachmentSummary[];
    },
  ): void {
    const answerText = decision.answer?.trim() ?? '';
    const proposals = [...(decision.proposed_actions ?? [])];
    if (answerText === '' && proposals.length === 0) {
      clearInlineAnswer();
      return;
    }

    kiHomeAnswerTitle.textContent = t('Svar', 'Answer');

    if (decision.ki_level !== null && decision.ki_level !== undefined) {
      kiHomeAnswerLevel.textContent = KI_LEVEL_NAMES[decision.ki_level];
      kiHomeAnswerLevel.dataset.level = decision.ki_level;
      show(kiHomeAnswerLevel, true);
    } else {
      delete kiHomeAnswerLevel.dataset.level;
      show(kiHomeAnswerLevel, false);
    }

    renderAttachmentHeader(options?.attachmentSummaries);

    const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
    kiHomeAnswerThinking.replaceChildren();
    const savedThinking = createSavedThinkingBlock(thinkingText, {
      open: options?.thinkingOpen,
      label: options?.thinkingLabel,
    });
    if (savedThinking !== null) {
      kiHomeAnswerThinking.append(savedThinking);
      show(kiHomeAnswerThinking, true);
    } else {
      show(kiHomeAnswerThinking, false);
    }

    activeTurnState = {
      promptText,
      answerText,
      decision,
      chosenLevel,
      thinkingText,
      attachments: options?.attachments,
      proposals,
    };

    kiHomeAnswerBody.classList.remove('ki-home-streaming');
    if (answerText !== '') {
      kiHomeAnswerBody.replaceChildren(renderMarkdown(answerText));
      show(kiHomeAnswerBody, true);
    } else {
      kiHomeAnswerBody.replaceChildren();
      show(kiHomeAnswerBody, false);
    }

    kiHomeAnswerProposals.replaceChildren();
    if (proposals.length > 0) {
      const host = makeActionCardHost(chosenLevel);
      for (const proposal of proposals) {
        kiHomeAnswerProposals.append(renderChatActionCard(proposal, host));
      }
      show(kiHomeAnswerProposals, true);
    } else {
      show(kiHomeAnswerProposals, false);
    }

    kiHomeAnswerNotices.replaceChildren();
    if (decision.notices.length > 0) {
      for (const notice of decision.notices) {
        const li = document.createElement('li');
        li.textContent = notice;
        kiHomeAnswerNotices.append(li);
      }
      show(kiHomeAnswerNotices, true);
    } else {
      show(kiHomeAnswerNotices, false);
    }

    kiHomeAnswerActions.replaceChildren();
    const links = decision.links ?? [];
    links.forEach((link, idx) => {
      const a = document.createElement('a');
      a.className =
        idx === 0 && proposals.length === 0
          ? 'btn btn-primary btn-small'
          : 'btn btn-ghost btn-small';
      a.href = safeRouteHref(link.href);
      a.title = link.description;
      a.textContent = `${t('Gå til', 'Go to')} ${link.label} →`;
      kiHomeAnswerActions.append(a);
    });

    const activeCompany = getCompany();
    if (activeCompany !== null && canInCompany(activeCompany, 'ledger:write')) {
      const companyId = activeCompany.id;
      const continueBtn = document.createElement('button');
      continueBtn.type = 'button';
      continueBtn.className = 'btn btn-ghost btn-small';
      continueBtn.dataset.continueChat = 'true';
      continueBtn.textContent = t('Fortsett i KI-chat →', 'Continue in AI chat →');
      continueBtn.addEventListener('click', async () => {
        if (movingToChat) return;
        movingToChat = true;
        continueBtn.disabled = true;
        const originalLabel = continueBtn.textContent ?? '';
        continueBtn.textContent = t('Åpner KI-chat …', 'Opening AI chat …');
        setStatus(kiHomeStatus, '');
        try {
          const threadId = await ensureActiveThread();
          if (threadId === null) {
            throw new Error('no_thread');
          }
          const handoff = buildOpenChatThreadHandoff(companyId, threadId, chosenLevel);
          storeKiHandoff(handoff);
          window.location.href = '/ki/';
        } catch (error: unknown) {
          movingToChat = false;
          continueBtn.disabled = false;
          continueBtn.textContent = originalLabel;
          setStatus(
            kiHomeStatus,
            error instanceof ApiError
              ? error.message
              : t(
                  'Fikk ikke åpnet samtalen i KI-chat. Prøv igjen.',
                  'Could not open the conversation in AI chat. Please try again.',
                ),
          );
        }
      });
      kiHomeAnswerActions.append(continueBtn);
    }

    show(kiHomeAnswer, true);
  }

  function renderInlineInvoiceDecision(
    decision: KiRouteDecision,
    draft: FakturaDraft,
    promptText: string,
    options?: {
      thinkingOpen?: boolean;
      thinkingLabel?: string;
      fallbackThinking?: string;
      attachmentSummaries?: KiChatAttachmentSummary[];
    },
  ): void {
    kiHomeAnswer.dataset.mode = 'invoice';
    kiHomeAnswerTitle.textContent = t('Fakturautkast', 'Invoice draft');
    const resolvedLevel = decision.ki_level ?? draft.ki_level ?? null;
    if (resolvedLevel !== null) {
      kiHomeAnswerLevel.textContent = KI_LEVEL_NAMES[resolvedLevel];
      kiHomeAnswerLevel.dataset.level = resolvedLevel;
      show(kiHomeAnswerLevel, true);
    } else {
      delete kiHomeAnswerLevel.dataset.level;
      show(kiHomeAnswerLevel, false);
    }

    renderAttachmentHeader(options?.attachmentSummaries);

    const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
    kiHomeAnswerThinking.replaceChildren();
    const savedThinking = createSavedThinkingBlock(thinkingText, {
      open: options?.thinkingOpen,
      label: options?.thinkingLabel,
    });
    if (savedThinking !== null) {
      kiHomeAnswerThinking.append(savedThinking);
      show(kiHomeAnswerThinking, true);
    } else {
      show(kiHomeAnswerThinking, false);
    }

    kiHomeAnswerBody.classList.remove('ki-home-streaming');
    kiHomeAnswerBody.replaceChildren();
    show(kiHomeAnswerBody, false);

    const cardEl = mountInlineInvoiceFromDraft(draft, {
      surface: 'frontpage',
      getCompany,
      promptText,
      onDraftReady: (saved) => {
        activeInvoiceDraftId = saved.id;
        kiHomeInput.placeholder = t(
          'Skriv endringer på fakturaen (f.eks. ny pris eller forfall), eller spør om noe nytt …',
          'Type invoice changes (e.g. new price or due date), or ask something new …',
        );
      },
      onDraftIssued: () => {
        activeInvoiceDraftId = null;
        if (defaultHomePlaceholder !== '') {
          kiHomeInput.placeholder = defaultHomePlaceholder;
        }
        controllerOptions.onInvoiceIssued?.();
      },
      onDraftDiscarded: () => {
        activeInvoiceDraftId = null;
        if (defaultHomePlaceholder !== '') {
          kiHomeInput.placeholder = defaultHomePlaceholder;
        }
      },
      onClarificationReply: (replyText) => {
        void submitHomeKi(replyText);
      },
    });
    kiHomeAnswerProposals.replaceChildren(cardEl);
    show(kiHomeAnswerProposals, true);

    kiHomeAnswerNotices.replaceChildren();
    if (decision.notices.length > 0) {
      for (const notice of decision.notices) {
        const li = document.createElement('li');
        li.textContent = notice;
        kiHomeAnswerNotices.append(li);
      }
      show(kiHomeAnswerNotices, true);
    } else {
      show(kiHomeAnswerNotices, false);
    }

    kiHomeAnswerActions.replaceChildren();
    show(kiHomeAnswer, true);
  }

  const homeRouteElements = {
    answerCard: kiHomeAnswer,
    titleEl: kiHomeAnswerTitle,
    levelEl: kiHomeAnswerLevel,
    thinkingEl: kiHomeAnswerThinking,
    bodyEl: kiHomeAnswerBody,
    noticesEl: kiHomeAnswerNotices,
    actionsEl: kiHomeAnswerActions,
    statusEl: kiHomeStatus,
    renderAttachmentHeader,
  };

  async function submitHomeKi(overrideText?: string): Promise<void> {
    const activeCompanyRecord = getCompany();
    if (routing || activeCompanyRecord === null) return;
    if (kiInputs?.isReadingFiles('forside-ki')) {
      routing = true;
      kiHomeSend.disabled = true;
      kiHomeSend.textContent = t('Leser …', 'Reading …');
      kiHomeInput.disabled = true;
      kiInputs.setAttachmentsDisabled('forside-ki', true);
      setStatus(kiHomeStatus, '');
      await kiInputs.waitForPendingReads('forside-ki');
      routing = false;
      kiHomeSend.disabled = false;
      kiHomeSend.textContent = t('Send', 'Send');
      kiHomeInput.disabled = false;
      kiInputs.setAttachmentsDisabled('forside-ki', false);
    }
    const attachments = kiInputs?.attachments('forside-ki') ?? [];
    const summaries = kiInputs?.attachmentSummaries('forside-ki') ?? [];
    const trimmed = (overrideText ?? kiHomeInput.value).trim();
    if (trimmed === '' && attachments.length === 0) {
      setStatus(
        kiHomeStatus,
        t('Skriv hva du vil ha hjelp med først.', 'Write what you need help with first.'),
      );
      kiHomeInput.focus();
      return;
    }
    const displayText = trimmed !== '' ? trimmed : defaultAttachmentQuestion(attachments.length);
    routing = true;
    kiHomeSend.disabled = true;
    kiHomeInput.disabled = true;
    kiInputs?.setAttachmentsDisabled('forside-ki', true);
    setStatus(kiHomeStatus, '');
    const priorTurn = lastInlineTurn;
    const priorInvoiceDraftId = activeInvoiceDraftId;
    clearInlineAnswer();

    const chosenLevel = kiInputs?.level('forside-ki') ?? 'free';
    const controller = new AbortController();
    activeRouteController = controller;

    const liveThink = createLiveThinkingBlock({
      initialPhase: 'tenker',
      loaderSize: 30,
      hasAttachments: attachments.length > 0,
      signal: controller.signal,
    });
    activeLiveThink = liveThink;
    kiHomeAnswerThinking.replaceChildren(liveThink.element);
    show(kiHomeAnswerThinking, true);
    show(kiHomeAnswerBody, false);
    kiHomeAnswerBody.classList.add('ki-home-streaming');
    show(kiHomeAnswer, true);
    onWork('working');

    let streamedText = '';
    try {
      const decision = await streamRouteKiIntent(
        activeCompanyRecord.id,
        trimmed,
        chosenLevel,
        {
          onStatus: (statusEvent) => {
            if (controller.signal.aborted) return;
            liveThink.setPhase(statusEvent.fase, statusEvent.detalj, statusEvent.ferdigheter);
          },
          onThinking: (piece) => {
            if (controller.signal.aborted) return;
            liveThink.appendThinking(piece);
          },
          onDelta: (piece) => {
            if (controller.signal.aborted) return;
            if (streamedText === '') {
              liveThink.finish();
              show(kiHomeAnswerBody, true);
              onWork('answering');
            }
            streamedText += piece;
            kiHomeAnswerBody.replaceChildren(renderMarkdown(streamedText));
          },
          onAction: (proposal) => {
            if (controller.signal.aborted) return;
            if (streamedText === '') {
              liveThink.finish();
              onWork('answering');
            }
            const host = makeActionCardHost(chosenLevel);
            kiHomeAnswerProposals.append(renderChatActionCard(proposal, host));
            show(kiHomeAnswerProposals, true);
          },
          onReset: () => {
            if (controller.signal.aborted) return;
            streamedText = '';
            kiHomeAnswerBody.replaceChildren();
            show(kiHomeAnswerBody, false);
            kiHomeAnswerProposals.replaceChildren();
            show(kiHomeAnswerProposals, false);
            liveThink.resume();
            onWork('working');
          },
        },
        controller.signal,
        priorTurn,
        attachments,
        priorInvoiceDraftId,
      );
      if (controller.signal.aborted) return;
      if (activeRouteController === controller) activeRouteController = null;
      if (activeLiveThink === liveThink) activeLiveThink = null;
      const thought = liveThink.finish();
      onWork('answering');
      routing = false;
      kiHomeSend.disabled = false;
      kiHomeSend.textContent = t('Send', 'Send');
      kiHomeInput.disabled = false;
      kiInputs?.setAttachmentsDisabled('forside-ki', false);
      kiInputs?.clearAttachments('forside-ki');
      setStatus(kiHomeStatus, '');

      const hasInlineContent =
        decision.kind === 'inline_answer' &&
        ((decision.answer && decision.answer.trim() !== '') ||
          (decision.proposed_actions && decision.proposed_actions.length > 0));
      if (hasInlineContent) {
        const answeredPrompt = decision.prompt ?? displayText;
        renderInlineAnswer(decision, answeredPrompt, chosenLevel, {
          thinkingOpen: thought.wasOpen,
          thinkingLabel: thought.label,
          fallbackThinking: thought.thinking,
          attachments,
          attachmentSummaries: summaries,
        });
        lastInlineTurn = {
          previous_question: answeredPrompt,
          previous_answer: (decision.answer ?? '').trim(),
        };
        kiHomeInput.value = '';
        kiHomeInput.style.height = 'auto';
        kiHomeInput.placeholder = t(
          'Svar videre, eller spør om noe nytt …',
          'Reply to follow up, or ask something new …',
        );
        kiInputs?.answered(chosenLevel, decision.ki_level);
        return;
      }

      lastInlineTurn = null;
      if (
        decision.kind === 'faktura_fyll' &&
        decision.faktura !== undefined &&
        decision.faktura !== null &&
        canInCompany(activeCompanyRecord, 'ledger:write')
      ) {
        renderInlineInvoiceDecision(
          decision,
          decision.faktura,
          decision.prompt ?? displayText,
          {
            thinkingOpen: thought.wasOpen,
            thinkingLabel: thought.label,
            fallbackThinking: thought.thinking,
            attachmentSummaries: summaries,
          },
        );
        kiHomeInput.value = '';
        kiHomeInput.style.height = 'auto';
        const usedLevel = decision.ki_level ?? decision.faktura.ki_level;
        if (usedLevel !== null && usedLevel !== undefined) {
          kiInputs?.answered(chosenLevel, usedLevel);
        }
        return;
      }
      if (
        tryForwardHomeRecurringPrefill(
          decision,
          activeCompanyRecord,
          chosenLevel,
          kiHomeStatus,
          attachments,
        )
      ) {
        return;
      }
      renderHomeRouteSuggestion(
        homeRouteElements,
        getCompany,
        decision,
        decision.prompt ?? displayText,
        chosenLevel,
        {
          thinkingOpen: thought.wasOpen,
          thinkingLabel: thought.label,
          fallbackThinking: thought.thinking,
          attachments,
          attachmentSummaries: summaries,
        },
      );
      kiHomeInput.value = '';
      kiHomeInput.style.height = 'auto';
      if (defaultHomePlaceholder !== '') {
        kiHomeInput.placeholder = defaultHomePlaceholder;
      }
      if (decision.ki_level !== null && decision.ki_level !== undefined) {
        kiInputs?.answered(chosenLevel, decision.ki_level);
      }
    } catch (error: unknown) {
      if (activeRouteController === controller) activeRouteController = null;
      if (activeLiveThink === liveThink) activeLiveThink = null;
      routing = false;
      kiHomeSend.disabled = false;
      kiHomeSend.textContent = t('Send', 'Send');
      kiHomeInput.disabled = false;
      kiInputs?.setAttachmentsDisabled('forside-ki', false);
      if (error instanceof DOMException && error.name === 'AbortError') {
        liveThink.stop();
        return;
      }
      liveThink.finish();
      onWork('stopped');
      kiHomeAnswerBody.classList.remove('ki-home-streaming');
      if (streamedText === '') {
        clearInlineAnswer();
        lastInlineTurn = priorTurn;
      }
      setStatus(
        kiHomeStatus,
        error instanceof ApiError
          ? error.message
          : t(
              'Vi fikk ikke tolket forespørselen. Prøv igjen.',
              'We could not interpret your request. Please try again.',
            ),
      );
      kiHomeInput.focus();
    }
  }

  kiHomeAnswerClose.addEventListener('click', () => {
    clearInlineAnswer();
    kiHomeInput.focus();
  });

  kiHomeForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void submitHomeKi();
  });

  kiHomeInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      void submitHomeKi();
    }
  });

  kiHomeInput.addEventListener('input', () => {
    kiHomeInput.style.height = 'auto';
    kiHomeInput.style.height = `${Math.min(kiHomeInput.scrollHeight, 192)}px`;
  });

  // Back/forward cache can restore the page with buttons locked mid-navigation.
  window.addEventListener('pageshow', (event) => {
    if (event.persisted || routing || movingToChat) {
      abortActiveRoute();
      routing = false;
      movingToChat = false;
      kiHomeSend.disabled = false;
      kiHomeSend.textContent = t('Send', 'Send');
      kiHomeInput.disabled = false;
      const continueBtn = kiHomeAnswerActions.querySelector<HTMLButtonElement>(
        '[data-continue-chat]',
      );
      if (continueBtn !== null) {
        continueBtn.disabled = false;
        continueBtn.textContent = t('Fortsett i KI-chat →', 'Continue in AI chat →');
      }
      setStatus(kiHomeStatus, '');
    }
  });

  return {
    clear: clearInlineAnswer,

    setCompany(company: Company | null, kiAvailable: boolean): void {
      clearInlineAnswer();
      const kiOn = company !== null && kiAvailable && company.ki_enabled !== false;
      show(kiWelcome, kiOn);
      if (!kiOn || company === null) return;
      const currentId = company.id;
      if (kiInputs === null) {
        kiInputs = mountKiInputs(() => getCompany()?.id ?? currentId, kiWelcome);
      }
      const canReadImages = canInCompany(company, 'ledger:write');
      void kiInputs.refresh().then(() => {
        if (!canReadImages) {
          const attach = kiWelcome.querySelector<HTMLElement>('[data-ki-attach]');
          if (attach !== null) attach.hidden = true;
        }
      });
    },
  };
}

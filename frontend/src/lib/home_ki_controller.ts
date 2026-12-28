/**
 * Front-page «Hva kan jeg hjelpe med?» KI controller mounted inside `/`
 * once `#dashboard-view` has been cloned into the DOM.
 *
 * Shows the user's active question (and any attached file pills) in a chat
 * bubble (`#ki-home-prompt`) right above the answer, clarification, or invoice
 * draft (`#ki-home-answer`), with the composer (`#ki-home-form`) beneath so
 * follow-up questions and invoice revisions flow top-to-bottom like chat.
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
} from './api';
import { el, setStatus, show } from './dom';
import { mountInlineInvoiceFromDraft } from './faktura/inline_invoice_card';
import {
  appendArchivedHomeTurn,
  attachCloseToLastArchivedTurn,
  buildHomeFollowupContext,
  clearArchivedCloseButtons,
  clearHomeKiHistory,
  hydrateSeededProposals,
  renderHomeAnswerActions,
  renderHomeAnswerMetaSlots,
  resetHomeActiveTurnSlots,
  supersedeArchivedInvoiceDrafts,
  toInitialChatTurns,
  type HomeKiCompletedTurn,
} from './home_ki_history';
import { showHomeKiPrompt } from './home_ki_prompt';
import { renderHomeRouteSuggestion, tryForwardHomeRecurringPrefill } from './home_ki_route';
import type { KiWork } from './home_mynt';
import { t } from './i18n';
import { renderChatActionCard, type ChatActionCardHost } from './ki_chat_action_card';
import { defaultAttachmentQuestion } from './kiattachments';
import { renderMarkdown } from './kichat';
import { mountKiInputs, type KiInputs } from './kiinput';
import { buildOpenChatThreadHandoff, storeKiHandoff } from './kirouter';
import { createLiveThinkingBlock, type LiveThinkingController } from './kithinking';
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
  const kiHomeThread = el<HTMLDivElement>('#ki-home-thread');
  const kiHomeHistory = el<HTMLDivElement>('#ki-home-history');
  const kiHomePrompt = el<HTMLDivElement>('#ki-home-prompt');
  const kiHomeAnswer = el<HTMLDivElement>('#ki-home-answer');
  const kiHomeAnswerTitle = el<HTMLSpanElement>('#ki-home-answer-title');
  const kiHomeAnswerLevel = el<HTMLSpanElement>('#ki-home-answer-level');
  const kiHomeAnswerClose = el<HTMLButtonElement>('#ki-home-answer-close');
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
  let movedThreadTurnCount = 0;
  let pendingThreadPromise: Promise<number | null> | null = null;
  let activeInvoiceDraftId: number | null = null;
  let completedTurns: HomeKiCompletedTurn[] = [];
  let activeTurnState: HomeKiCompletedTurn | null = null;
  const emptyVoucherFiles = new Map<number, File[]>();

  function allInlineTurns(): HomeKiCompletedTurn[] {
    return [...completedTurns, ...(activeTurnState !== null ? [activeTurnState] : [])];
  }

  function scrollThreadToBottom(): void {
    if (kiHomeThread.dataset.multiTurn !== 'true') return;
    kiHomeThread.scrollTop = kiHomeThread.scrollHeight;
  }

  function isThreadNearBottom(): boolean {
    if (kiHomeThread.dataset.multiTurn !== 'true') return false;
    return kiHomeThread.scrollHeight - kiHomeThread.scrollTop - kiHomeThread.clientHeight < 80;
  }

  async function ensureActiveThread(options?: { includeAllTurns?: boolean }): Promise<number | null> {
    const turns = allInlineTurns();
    const initialTurns = toInitialChatTurns(turns);
    if (initialTurns.length === 0) return null;
    const reuseExisting =
      movedThreadId !== null &&
      (!options?.includeAllTurns || movedThreadTurnCount === initialTurns.length);
    if (reuseExisting) return movedThreadId;
    if (pendingThreadPromise !== null) return pendingThreadPromise;
    const activeCompany = getCompany();
    if (activeCompany === null) return null;
    const companyId = activeCompany.id;
    const payload =
      initialTurns.length === 1
        ? { initial_turn: initialTurns[0] }
        : { initial_turns: initialTurns };
    const latestTurn = activeTurnState;
    pendingThreadPromise = (async () => {
      const created = await createKiChatThread(companyId, payload);
      movedThreadId = created.id;
      movedThreadTurnCount = initialTurns.length;
      hydrateSeededProposals(latestTurn, created);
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

  const activeTurnSlots = {
    promptEl: kiHomePrompt,
    answerEl: kiHomeAnswer,
    titleEl: kiHomeAnswerTitle,
    levelEl: kiHomeAnswerLevel,
    thinkingEl: kiHomeAnswerThinking,
    bodyEl: kiHomeAnswerBody,
    proposalsEl: kiHomeAnswerProposals,
    noticesEl: kiHomeAnswerNotices,
    actionsEl: kiHomeAnswerActions,
  };

  function resetActiveTurnSlots(): void {
    resetHomeActiveTurnSlots(activeTurnSlots);
  }

  /** Clear the entire front-page conversation (history + active turn). */
  function clearInlineAnswer(): void {
    abortActiveRoute();
    movedThreadId = null;
    movedThreadTurnCount = 0;
    pendingThreadPromise = null;
    movingToChat = false;
    activeInvoiceDraftId = null;
    completedTurns = [];
    activeTurnState = null;
    resetActiveTurnSlots();
    clearHomeKiHistory(kiHomeThread, kiHomeHistory);
    if (defaultHomePlaceholder !== '') {
      kiHomeInput.placeholder = defaultHomePlaceholder;
    }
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
      if (completedTurns.length === 0) {
        clearInlineAnswer();
      } else {
        resetActiveTurnSlots();
      }
      return;
    }

    const titleText = t('Svar', 'Answer');
    kiHomeAnswerTitle.textContent = titleText;
    const resolvedLevel = decision.ki_level ?? null;
    const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
    renderHomeAnswerMetaSlots(
      {
        levelEl: kiHomeAnswerLevel,
        thinkingEl: kiHomeAnswerThinking,
        noticesEl: kiHomeAnswerNotices,
      },
      resolvedLevel,
      thinkingText,
      decision.notices,
      { open: options?.thinkingOpen, label: options?.thinkingLabel },
    );

    activeTurnState = {
      kind: 'inline',
      promptText,
      answerText,
      titleText,
      decision,
      chosenLevel,
      resolvedLevel,
      thinkingText,
      attachments: options?.attachments,
      attachmentSummaries: options?.attachmentSummaries,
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

    const activeCompany = getCompany();
    const canContinue = activeCompany !== null && canInCompany(activeCompany, 'ledger:write');
    renderHomeAnswerActions(
      kiHomeAnswerActions,
      decision.links ?? [],
      proposals.length > 0,
      canContinue
        ? async (continueBtn) => {
            if (movingToChat) return;
            movingToChat = true;
            continueBtn.disabled = true;
            const originalLabel = continueBtn.textContent ?? '';
            continueBtn.textContent = t('Åpner KI-chat …', 'Opening AI chat …');
            setStatus(kiHomeStatus, '');
            try {
              const threadId = await ensureActiveThread({ includeAllTurns: true });
              if (threadId === null) {
                throw new Error('no_thread');
              }
              storeKiHandoff(buildOpenChatThreadHandoff(activeCompany.id, threadId, chosenLevel));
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
          }
        : null,
    );

    show(kiHomeThread, true);
    show(kiHomeAnswer, true);
    scrollThreadToBottom();
  }

  function renderInlineInvoiceDecision(
    decision: KiRouteDecision,
    draft: FakturaDraft,
    promptText: string,
    chosenLevel: KiLevel,
    options?: {
      thinkingOpen?: boolean;
      thinkingLabel?: string;
      fallbackThinking?: string;
      attachmentSummaries?: KiChatAttachmentSummary[];
    },
  ): void {
    kiHomeAnswer.dataset.mode = 'invoice';
    const titleText = t('Fakturautkast', 'Invoice draft');
    kiHomeAnswerTitle.textContent = titleText;
    const resolvedLevel = decision.ki_level ?? draft.ki_level ?? null;
    const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
    renderHomeAnswerMetaSlots(
      {
        levelEl: kiHomeAnswerLevel,
        thinkingEl: kiHomeAnswerThinking,
        noticesEl: kiHomeAnswerNotices,
      },
      resolvedLevel,
      thinkingText,
      decision.notices,
      { open: options?.thinkingOpen, label: options?.thinkingLabel },
    );

    kiHomeAnswerBody.classList.remove('ki-home-streaming');
    kiHomeAnswerBody.replaceChildren();
    show(kiHomeAnswerBody, false);

    const editDraftId = draft.edit_draft_id ?? null;
    // Prevent two live issue buttons if this turn revised an earlier archived draft.
    supersedeArchivedInvoiceDrafts(completedTurns, editDraftId);

    const cardEl = mountInlineInvoiceFromDraft(draft, {
      surface: 'frontpage',
      getCompany,
      promptText,
      onDraftReady: (saved) => {
        activeInvoiceDraftId = saved.id;
        if (activeTurnState !== null && activeTurnState.kind === 'invoice') {
          activeTurnState.invoiceDraftId = saved.id;
        }
        supersedeArchivedInvoiceDrafts(completedTurns, saved.id);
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

    kiHomeAnswerActions.replaceChildren();
    activeTurnState = {
      kind: 'invoice',
      promptText,
      answerText: decision.summary,
      titleText,
      decision,
      chosenLevel,
      resolvedLevel,
      thinkingText,
      attachmentSummaries: options?.attachmentSummaries,
      proposals: [],
      invoiceDraftId: editDraftId,
    };
    show(kiHomeThread, true);
    show(kiHomeAnswer, true);
    scrollThreadToBottom();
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
    const fromComposer = overrideText === undefined;
    routing = true;
    kiHomeSend.disabled = true;
    kiHomeInput.disabled = true;
    kiInputs?.setAttachmentsDisabled('forside-ki', true);
    setStatus(kiHomeStatus, '');
    abortActiveRoute();
    const priorInvoiceDraftId = activeInvoiceDraftId;
    if (activeTurnState !== null) {
      appendArchivedHomeTurn(kiHomeHistory, activeTurnState, {
        thinkingEl: kiHomeAnswerThinking,
        bodyEl: kiHomeAnswerBody,
        proposalsEl: kiHomeAnswerProposals,
        noticesEl: kiHomeAnswerNotices,
      });
      completedTurns.push(activeTurnState);
      activeTurnState = null;
      kiHomeThread.dataset.multiTurn = 'true';
    }
    const followupContext = buildHomeFollowupContext(completedTurns);
    clearArchivedCloseButtons(kiHomeHistory);
    resetActiveTurnSlots();
    if (fromComposer) {
      kiHomeInput.value = '';
      kiHomeInput.style.height = 'auto';
    }
    show(kiHomeThread, true);
    showHomeKiPrompt(kiHomePrompt, displayText, summaries);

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
    scrollThreadToBottom();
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
            const followScroll = isThreadNearBottom();
            liveThink.appendThinking(piece);
            if (followScroll) scrollThreadToBottom();
          },
          onDelta: (piece) => {
            if (controller.signal.aborted) return;
            const followScroll = isThreadNearBottom();
            if (streamedText === '') {
              liveThink.finish();
              show(kiHomeAnswerBody, true);
              onWork('answering');
            }
            streamedText += piece;
            kiHomeAnswerBody.replaceChildren(renderMarkdown(streamedText));
            if (followScroll) scrollThreadToBottom();
          },
          onAction: (proposal) => {
            if (controller.signal.aborted) return;
            const followScroll = isThreadNearBottom();
            if (streamedText === '') {
              liveThink.finish();
              onWork('answering');
            }
            const host = makeActionCardHost(chosenLevel);
            kiHomeAnswerProposals.append(renderChatActionCard(proposal, host));
            show(kiHomeAnswerProposals, true);
            if (followScroll) scrollThreadToBottom();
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
        followupContext,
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

      const resolvedPrompt =
        decision.prompt !== undefined && decision.prompt !== null && decision.prompt.trim() !== ''
          ? decision.prompt.trim()
          : displayText;
      if (resolvedPrompt !== displayText) {
        showHomeKiPrompt(kiHomePrompt, resolvedPrompt, summaries);
      }

      const hasInlineContent =
        decision.kind === 'inline_answer' &&
        ((decision.answer && decision.answer.trim() !== '') ||
          (decision.proposed_actions && decision.proposed_actions.length > 0));
      if (hasInlineContent) {
        renderInlineAnswer(decision, resolvedPrompt, chosenLevel, {
          thinkingOpen: thought.wasOpen,
          thinkingLabel: thought.label,
          fallbackThinking: thought.thinking,
          attachments,
          attachmentSummaries: summaries,
        });
        kiHomeInput.value = '';
        kiHomeInput.style.height = 'auto';
        kiHomeInput.placeholder = t(
          'Svar videre, eller spør om noe nytt …',
          'Reply to follow up, or ask something new …',
        );
        kiInputs?.answered(chosenLevel, decision.ki_level);
        return;
      }

      if (
        decision.kind === 'faktura_fyll' &&
        decision.faktura !== undefined &&
        decision.faktura !== null &&
        canInCompany(activeCompanyRecord, 'ledger:write')
      ) {
        renderInlineInvoiceDecision(decision, decision.faktura, resolvedPrompt, chosenLevel, {
          thinkingOpen: thought.wasOpen,
          thinkingLabel: thought.label,
          fallbackThinking: thought.thinking,
          attachmentSummaries: summaries,
        });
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
        resolvedPrompt,
        chosenLevel,
        {
          thinkingOpen: thought.wasOpen,
          thinkingLabel: thought.label,
          fallbackThinking: thought.thinking,
          attachments,
        },
      );
      activeTurnState = {
        kind: 'route',
        promptText: resolvedPrompt,
        answerText: decision.summary,
        titleText: kiHomeAnswerTitle.textContent ?? t('Forslag', 'Suggestion'),
        decision,
        chosenLevel,
        resolvedLevel: decision.ki_level ?? null,
        thinkingText: (decision.thinking ?? thought.thinking ?? '').trim() || null,
        attachmentSummaries: summaries,
        proposals: [],
      };
      show(kiHomeThread, true);
      scrollThreadToBottom();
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
        if (completedTurns.length === 0) {
          clearInlineAnswer();
        } else {
          resetActiveTurnSlots();
          attachCloseToLastArchivedTurn(kiHomeHistory, () => {
            clearInlineAnswer();
            kiHomeInput.focus();
          });
        }
        activeInvoiceDraftId = priorInvoiceDraftId;
        if (fromComposer && trimmed !== '' && kiHomeInput.value === '') {
          kiHomeInput.value = trimmed;
          kiHomeInput.style.height = 'auto';
          kiHomeInput.style.height = `${Math.min(kiHomeInput.scrollHeight, 192)}px`;
        }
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

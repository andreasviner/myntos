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
  type KiChatAttachmentInput,
  type KiChatAttachmentSummary,
  type KiLevel,
  type KiRouteDecision,
} from './api';
import { setStatus, show } from './dom';
import { renderChatActionGroup } from './chat_cards/inline_batch_stack';
import {
  appendArchivedHomeTurn,
  attachCloseToLastArchivedTurn,
  buildHomeFollowupContext,
  clearArchivedCloseButtons,
  clearHomeKiHistory,
  defaultHomeKiPlaceholder,
  homeActiveTurnSlots,
  hydrateSeededProposals,
  invoiceDraftHomeKiPlaceholder,
  queryHomeKiElements,
  renderHomeAnswerActions,
  renderHomeAnswerMetaSlots,
  resetHomeActiveTurnSlots,
  supersedeArchivedInvoiceDrafts,
  toInitialChatTurns,
  type HomeKiCompletedTurn,
} from './home_ki_history';
import { showHomeKiPrompt } from './home_ki_prompt';
import {
  continueHomeTurnInChat,
  renderHomeInlineInvoiceTurn,
  renderHomeRouteSuggestion,
  tryForwardHomeRecurringPrefill,
} from './home_ki_route';
import type { KiWork } from './home_mynt';
import { t } from './i18n';
import type { ChatActionCardHost } from './ki_chat_action_card';
import { createKiContextWarning } from './ki_context_warning';
import { defaultAttachmentQuestion } from './kiattachments';
import { renderMarkdown } from './kichat';
import { isAvailable, mountKiInputs, type KiInputs } from './kiinput';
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
  const dom = queryHomeKiElements();
  const {
    kiWelcome, kiHomeForm, kiHomeInput, kiHomeSend, kiHomeStatus,
    kiHomeThread, kiHomeHistory, kiHomePrompt, kiHomeAnswer,
    kiHomeAnswerTitle, kiHomeAnswerLevel, kiHomeAnswerClose,
    kiHomeAnswerThinking, kiHomeAnswerBody, kiHomeAnswerProposals,
    kiHomeAnswerNotices, kiHomeAnswerActions, contextSlot,
  } = dom;
  const onWork = controllerOptions.onWork ?? (() => {});

  let kiInputs: KiInputs | null = null;
  let routing = false;
  let activeRouteController: AbortController | null = null;
  let activeLiveThink: LiveThinkingController | null = null;
  let movingToChat = false;
  let sessionGen = 0;
  let movedThreadId: number | null = null;
  let movedThreadTurnCount = 0;
  let pendingThread: { gen: number; turns: number; promise: Promise<number | null> } | null = null;
  let activeInvoiceDraftId: number | null = null;
  let lastCompanyId: number | null = null;
  let attachHiddenByRole = false;
  let completedTurns: HomeKiCompletedTurn[] = [];
  let activeTurnState: HomeKiCompletedTurn | null = null;
  const metaSlots = {
    levelEl: kiHomeAnswerLevel,
    thinkingEl: kiHomeAnswerThinking,
    noticesEl: kiHomeAnswerNotices,
  };
  const emptyVoucherFiles = new Map<number, File[]>();
  const contextWarning = createKiContextWarning({
    slot: contextSlot,
    isLevelAvailable: (lv) => {
      const st = kiInputs?.status() ?? null;
      return st !== null && isAvailable(lv, st);
    },
    onSwitchLevel: (lv) => {
      kiInputs?.setLevel?.(lv);
    },
    onNewChat: () => {
      clearInlineAnswer();
      kiHomeInput.focus();
    },
  });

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

  async function ensureActiveThread(): Promise<number | null> {
    const turns = allInlineTurns();
    const initialTurns = toInitialChatTurns(turns);
    if (initialTurns.length === 0) return null;
    if (movedThreadId !== null && movedThreadTurnCount === initialTurns.length) return movedThreadId;
    if (pendingThread?.gen === sessionGen && pendingThread.turns === initialTurns.length) {
      return pendingThread.promise;
    }
    const activeCompany = getCompany();
    if (activeCompany === null) return null;
    const companyId = activeCompany.id;
    const gen = sessionGen;
    const turnCount = initialTurns.length;
    const payload =
      turnCount === 1 ? { initial_turn: initialTurns[0] } : { initial_turns: initialTurns };
    const latestTurn = activeTurnState;
    const promise = (async () => {
      const created = await createKiChatThread(companyId, payload);
      if (gen !== sessionGen || getCompany()?.id !== companyId) return null;
      movedThreadId = created.id;
      movedThreadTurnCount = turnCount;
      hydrateSeededProposals(latestTurn, created);
      return created.id;
    })();
    pendingThread = { gen, turns: turnCount, promise };
    try {
      return await promise;
    } finally {
      if (pendingThread?.promise === promise) pendingThread = null;
    }
  }

  function makeActionCardHost(chosenLevel: KiLevel): ChatActionCardHost {
    const hostGen = sessionGen;
    let hostDraftId: number | null = null;
    return {
      surface: 'frontpage',
      getCompany: () => getCompany() ?? undefined,
      getActiveThreadId: () =>
        movedThreadId !== null && movedThreadTurnCount === allInlineTurns().length ? movedThreadId : null,
      ensureThread: ensureActiveThread,
      getLevel: () => chosenLevel,
      pendingVoucherFiles: emptyVoucherFiles,
      clearThreadVoucherFiles: () => {},
      onInvoiceDraftReady: (draft) => {
        if (hostGen !== sessionGen) return;
        hostDraftId = draft.id;
        activeInvoiceDraftId = draft.id;
        kiHomeInput.placeholder = invoiceDraftHomeKiPlaceholder();
      },
      onInvoiceIssued: () => {
        clearActiveDraftPointer(hostGen, hostDraftId);
        controllerOptions.onInvoiceIssued?.();
      },
      onInvoiceDiscarded: () => {
        clearActiveDraftPointer(hostGen, hostDraftId);
      },
      onClarificationReply: (replyText) => {
        if (hostGen !== sessionGen) return;
        void submitHomeKi(replyText);
      },
    };
  }

  function clearActiveDraftPointer(turnGen: number, draftId: number | null): void {
    if (turnGen !== sessionGen) return;
    if (activeInvoiceDraftId !== null && draftId !== null && activeInvoiceDraftId !== draftId) return;
    activeInvoiceDraftId = null;
    kiHomeInput.placeholder = defaultHomeKiPlaceholder();
  }

  function resetComposerInput(): void {
    kiHomeInput.value = '';
    kiHomeInput.style.height = 'auto';
  }

  function attachArchivedClose(): void {
    attachCloseToLastArchivedTurn(kiHomeHistory, () => {
      clearInlineAnswer();
      kiHomeInput.focus();
    });
  }

  function syncAttachPermission(company: Company, restoreWhenWritable: boolean): void {
    const attach = kiWelcome.querySelector<HTMLElement>('[data-ki-attach]');
    if (!canInCompany(company, 'ledger:write')) {
      if (attach !== null) attach.hidden = true;
      attachHiddenByRole = true;
      kiInputs?.clearAttachments('forside-ki');
      return;
    }
    if (restoreWhenWritable && attachHiddenByRole && attach !== null) {
      attach.hidden = false;
    }
    attachHiddenByRole = false;
  }

  function notifyKiAnswered(
    company: Company,
    asked: KiLevel,
    used: KiLevel | null | undefined,
  ): void {
    if (canInCompany(company, 'ledger:write')) {
      kiInputs?.answered(asked, used);
      return;
    }
    const needsRefresh =
      asked !== 'free' || (used !== null && used !== undefined && used !== asked);
    if (!needsRefresh || kiInputs === null) return;
    const companyId = company.id;
    void kiInputs.refresh().then(() => {
      const latest = getCompany();
      if (latest === null || latest.id !== companyId) return;
      syncAttachPermission(latest, false);
    });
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

  const activeTurnSlots = homeActiveTurnSlots(dom);

  function resetActiveTurnSlots(): void {
    resetHomeActiveTurnSlots(activeTurnSlots);
  }

  function unlockComposer(): void {
    routing = false;
    kiHomeSend.disabled = false;
    kiHomeSend.textContent = t('Send', 'Send');
    kiHomeInput.disabled = false;
    kiInputs?.setAttachmentsDisabled('forside-ki', false);
  }

  /** Clear the entire front-page conversation (history + active turn). */
  function clearInlineAnswer(): void {
    abortActiveRoute();
    sessionGen += 1;
    unlockComposer();
    movedThreadId = null;
    movedThreadTurnCount = 0;
    pendingThread = null;
    movingToChat = false;
    activeInvoiceDraftId = null;
    completedTurns = [];
    activeTurnState = null;
    contextWarning.reset();
    resetActiveTurnSlots();
    clearHomeKiHistory(kiHomeThread, kiHomeHistory);
    setStatus(kiHomeStatus, '');
    kiHomeInput.placeholder = defaultHomeKiPlaceholder();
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
        attachArchivedClose();
      }
      return;
    }

    const titleText = t('Svar', 'Answer');
    kiHomeAnswerTitle.textContent = titleText;
    const resolvedLevel = decision.ki_level ?? null;
    const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
    renderHomeAnswerMetaSlots(metaSlots, resolvedLevel, thinkingText, decision.notices, {
      open: options?.thinkingOpen,
      label: options?.thinkingLabel,
    });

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
      kiHomeAnswerProposals.replaceChildren(
        renderChatActionGroup(proposals, makeActionCardHost(chosenLevel)),
      );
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
            const gen = sessionGen;
            movingToChat = true;
            await continueHomeTurnInChat({
              button: continueBtn,
              companyId: activeCompany.id,
              chosenLevel,
              statusEl: kiHomeStatus,
              ensureThread: ensureActiveThread,
              isStillCurrent: () =>
                gen === sessionGen && getCompany()?.id === activeCompany.id,
              onFailed: () => {
                movingToChat = false;
              },
            });
          }
        : null,
    );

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
    proposalsEl: kiHomeAnswerProposals,
    noticesEl: kiHomeAnswerNotices,
    actionsEl: kiHomeAnswerActions,
    statusEl: kiHomeStatus,
  };

  async function submitHomeKi(overrideText?: string): Promise<void> {
    const activeCompanyRecord = getCompany();
    if (routing || activeCompanyRecord === null) return;
    const gen = sessionGen;
    if (kiInputs?.isReadingFiles('forside-ki')) {
      routing = true;
      kiHomeSend.disabled = true;
      kiHomeSend.textContent = t('Leser …', 'Reading …');
      kiHomeInput.disabled = true;
      kiInputs.setAttachmentsDisabled('forside-ki', true);
      setStatus(kiHomeStatus, '');
      try {
        await kiInputs.waitForPendingReads('forside-ki');
      } finally {
        if (gen === sessionGen) unlockComposer();
      }
      if (gen !== sessionGen || getCompany()?.id !== activeCompanyRecord.id) return;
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
      movedThreadId = null;
      movedThreadTurnCount = 0;
      pendingThread = null;
      kiHomeThread.dataset.multiTurn = 'true';
    }
    const followupContext = buildHomeFollowupContext(completedTurns);
    clearArchivedCloseButtons(kiHomeHistory);
    resetActiveTurnSlots();
    if (fromComposer) resetComposerInput();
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
    let streamedProposals: NonNullable<KiRouteDecision['proposed_actions']> = [];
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
            streamedProposals.push(proposal);
            kiHomeAnswerProposals.replaceChildren(
              renderChatActionGroup(streamedProposals, makeActionCardHost(chosenLevel)),
            );
            show(kiHomeAnswerProposals, true);
            if (followScroll) scrollThreadToBottom();
          },
          onReset: () => {
            if (controller.signal.aborted) return;
            streamedText = '';
            streamedProposals = [];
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
      if (
        controller.signal.aborted ||
        gen !== sessionGen ||
        getCompany()?.id !== activeCompanyRecord.id
      ) {
        if (gen === sessionGen) unlockComposer();
        return;
      }
      if (activeRouteController === controller) activeRouteController = null;
      if (activeLiveThink === liveThink) activeLiveThink = null;
      const thought = liveThink.finish();
      onWork('answering');
      unlockComposer();
      kiInputs?.clearAttachments('forside-ki');
      setStatus(kiHomeStatus, '');
      contextWarning.update(decision.context_usage);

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
        resetComposerInput();
        kiHomeInput.placeholder = t(
          'Svar videre, eller spør om noe nytt …',
          'Reply to follow up, or ask something new …',
        );
        notifyKiAnswered(activeCompanyRecord, chosenLevel, decision.ki_level);
        return;
      }

      if (
        decision.kind === 'faktura_fyll' &&
        decision.faktura !== undefined &&
        decision.faktura !== null &&
        canInCompany(activeCompanyRecord, 'ledger:write')
      ) {
        const turnGen = sessionGen;
        activeTurnState = renderHomeInlineInvoiceTurn(
          homeRouteElements,
          decision,
          decision.faktura,
          resolvedPrompt,
          chosenLevel,
          {
            getCompany,
            completedTurns,
            onDraftReady: (turn, savedId) => {
              if (turnGen !== sessionGen) return;
              turn.invoiceDraftId = savedId;
              supersedeArchivedInvoiceDrafts(completedTurns, savedId);
              if (activeTurnState === turn) {
                activeInvoiceDraftId = savedId;
                kiHomeInput.placeholder = invoiceDraftHomeKiPlaceholder();
              }
            },
            onDraftIssued: (turn) => {
              clearActiveDraftPointer(turnGen, turn.invoiceDraftId ?? null);
              controllerOptions.onInvoiceIssued?.();
            },
            onDraftDiscarded: (turn) => {
              clearActiveDraftPointer(turnGen, turn.invoiceDraftId ?? null);
            },
            onClarificationReply: (replyText) => {
              if (turnGen !== sessionGen) return;
              void submitHomeKi(replyText);
            },
          },
          {
            thinkingOpen: thought.wasOpen,
            thinkingLabel: thought.label,
            fallbackThinking: thought.thinking,
            attachmentSummaries: summaries,
          },
        );
        show(kiHomeThread, true);
        show(kiHomeAnswer, true);
        scrollThreadToBottom();
        resetComposerInput();
        const usedLevel = decision.ki_level ?? decision.faktura.ki_level;
        if (usedLevel !== null && usedLevel !== undefined) {
          notifyKiAnswered(activeCompanyRecord, chosenLevel, usedLevel);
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
      resetComposerInput();
      kiHomeInput.placeholder = defaultHomeKiPlaceholder();
      if (decision.ki_level !== null && decision.ki_level !== undefined) {
        notifyKiAnswered(activeCompanyRecord, chosenLevel, decision.ki_level);
      }
    } catch (error: unknown) {
      if (activeRouteController === controller) activeRouteController = null;
      if (activeLiveThink === liveThink) activeLiveThink = null;
      if (gen !== sessionGen) {
        liveThink.stop();
        return;
      }
      unlockComposer();
      if (controller.signal.aborted || (error instanceof DOMException && error.name === 'AbortError')) {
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
          attachArchivedClose();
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
  // Only recover on persisted restores so initial load's pageshow never aborts a live query.
  window.addEventListener('pageshow', (event) => {
    if (!event.persisted) return;
    abortActiveRoute();
    movingToChat = false;
    unlockComposer();
    const continueBtn = kiHomeAnswerActions.querySelector<HTMLButtonElement>(
      '[data-continue-chat]',
    );
    if (continueBtn !== null) {
      continueBtn.disabled = false;
      continueBtn.textContent = t('Fortsett i KI-chat →', 'Continue in AI chat →');
    }
    setStatus(kiHomeStatus, '');
  });

  return {
    clear: clearInlineAnswer,

    setCompany(company: Company | null, kiAvailable: boolean): void {
      const nextId = company?.id ?? null;
      const companyChanged = nextId !== lastCompanyId;
      lastCompanyId = nextId;
      clearInlineAnswer();
      if (companyChanged) {
        kiInputs?.clearAttachments('forside-ki');
        resetComposerInput();
      }
      const kiOn = company !== null && kiAvailable && company.ki_enabled !== false;
      show(kiWelcome, kiOn);
      if (!kiOn || company === null) return;
      const currentId = company.id;
      if (kiInputs === null) {
        kiInputs = mountKiInputs(() => getCompany()?.id ?? currentId, kiWelcome);
      }
      syncAttachPermission(company, true);
      void kiInputs.refresh().then(() => {
        const latest = getCompany();
        if (latest === null || latest.id !== currentId) return;
        syncAttachPermission(latest, false);
        contextWarning.rerender();
      });
    },
  };
}

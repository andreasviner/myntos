/**
 * Front-page KI decision renderers and handoff helpers:
 * - recurring-invoice auto-forward (`fast_faktura_fyll` -> `/faktura/#faste`)
 * - route suggestion card (`renderHomeRouteSuggestion`)
 * - inline invoice draft turn (`renderHomeInlineInvoiceTurn`)
 * - «Fortsett i KI-chat →» thread handoff (`continueHomeTurnInChat`)
 */
import {
  ApiError,
  type Company,
  type FakturaDraft,
  type KiChatAttachmentInput,
  type KiChatAttachmentSummary,
  type KiLevel,
  type KiRouteDecision,
} from './api';
import { setStatus, show } from './dom';
import { mountInlineInvoiceFromDraft } from './faktura/inline_invoice_card';
import {
  renderHomeAnswerMetaSlots,
  supersedeArchivedInvoiceDrafts,
  type HomeKiCompletedTurn,
} from './home_ki_history';
import { currentLanguage, t } from './i18n';
import {
  buildKiHandoff,
  buildOpenChatThreadHandoff,
  describeRouteSuggestion,
  safeRouteHref,
  storeKiHandoff,
} from './kirouter';
import { canInCompany } from './session';

export interface HomeRouteSuggestionElements {
  answerCard: HTMLElement;
  titleEl: HTMLElement;
  levelEl: HTMLElement;
  thinkingEl: HTMLElement;
  bodyEl: HTMLElement;
  noticesEl: HTMLUListElement;
  actionsEl: HTMLElement;
  statusEl: HTMLElement;
}

export interface HomeRouteRenderOptions {
  thinkingOpen?: boolean;
  thinkingLabel?: string;
  fallbackThinking?: string;
  attachments?: KiChatAttachmentInput[];
}

/**
 * Forward immediately to `/faktura/#faste` when the front-page AI produced a
 * recurring-invoice prefill and the signed-in user may write in this company.
 * Returns `true` when navigation has been initiated.
 */
export function tryForwardHomeRecurringPrefill(
  decision: KiRouteDecision,
  company: Company | null,
  chosenLevel: KiLevel,
  statusEl: HTMLElement,
  attachments?: KiChatAttachmentInput[],
): boolean {
  if (decision.kind !== 'fast_faktura_fyll') return false;
  if (company === null || !canInCompany(company, 'ledger:write')) return false;
  const handoff = buildKiHandoff(company.id, decision, chosenLevel, Date.now(), attachments);
  if (handoff === null) return false;
  storeKiHandoff(handoff);
  setStatus(
    statusEl,
    t(
      'Åpner Faste fakturaer med utfylt oppsett …',
      'Opening Recurring invoices with prefilled setup …',
    ),
    'ok',
  );
  window.location.href = safeRouteHref('/faktura/#faste');
  return true;
}

/**
 * Render a non-inline router suggestion card below the front-page KI box with
 * an explicit action button/link for the user to click.
 */
export function renderHomeRouteSuggestion(
  els: HomeRouteSuggestionElements,
  getCompany: () => Company | null,
  decision: KiRouteDecision,
  promptText: string,
  chosenLevel: KiLevel,
  options?: HomeRouteRenderOptions,
): void {
  const suggestion = describeRouteSuggestion(decision, currentLanguage());

  els.titleEl.textContent = suggestion.title;
  const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
  renderHomeAnswerMetaSlots(
    {
      levelEl: els.levelEl,
      thinkingEl: els.thinkingEl,
      noticesEl: els.noticesEl,
    },
    decision.ki_level ?? null,
    thinkingText,
    decision.notices,
    { open: options?.thinkingOpen, label: options?.thinkingLabel },
  );

  const messageEl = document.createElement('p');
  messageEl.textContent = suggestion.message;
  els.bodyEl.classList.remove('ki-home-streaming');
  els.bodyEl.replaceChildren(messageEl);
  show(els.bodyEl, true);

  const safeHref = safeRouteHref(suggestion.href);
  els.actionsEl.replaceChildren();
  if (suggestion.usesHandoff) {
    const openBtn = document.createElement('button');
    openBtn.type = 'button';
    openBtn.className = 'btn btn-primary btn-small';
    openBtn.dataset.routeAction = 'true';
    openBtn.textContent = suggestion.actionLabel;
    openBtn.addEventListener('click', () => {
      const activeCompany = getCompany();
      if (activeCompany === null) return;
      const effectiveDecision =
        decision.prompt && decision.prompt.trim() !== ''
          ? decision
          : { ...decision, prompt: promptText };
      const handoff = buildKiHandoff(
        activeCompany.id,
        effectiveDecision,
        chosenLevel,
        Date.now(),
        options?.attachments,
      );
      storeKiHandoff(handoff);
      window.location.href = safeHref;
    });
    els.actionsEl.append(openBtn);
  } else {
    const openLink = document.createElement('a');
    openLink.className = 'btn btn-primary btn-small';
    openLink.href = safeHref;
    openLink.textContent = suggestion.actionLabel;
    els.actionsEl.append(openLink);
  }

  show(els.answerCard, true);
}

export interface HomeInlineInvoiceTurnElements {
  answerCard: HTMLElement;
  titleEl: HTMLElement;
  levelEl: HTMLElement;
  thinkingEl: HTMLElement;
  bodyEl: HTMLElement;
  proposalsEl: HTMLElement;
  noticesEl: HTMLUListElement;
  actionsEl: HTMLElement;
}

export interface HomeInlineInvoiceTurnCallbacks {
  getCompany: () => Company | null;
  completedTurns: readonly HomeKiCompletedTurn[];
  onDraftReady: (turn: HomeKiCompletedTurn, draftId: number) => void;
  onDraftIssued: (turn: HomeKiCompletedTurn) => void;
  onDraftDiscarded: (turn: HomeKiCompletedTurn) => void;
  onClarificationReply: (replyText: string) => void;
}

export interface HomeInlineInvoiceTurnOptions {
  thinkingOpen?: boolean;
  thinkingLabel?: string;
  fallbackThinking?: string;
  attachmentSummaries?: KiChatAttachmentSummary[];
}

/**
 * Render an inline `faktura_fyll` invoice draft card in `#ki-home-answer` and
 * return its turn record so async card callbacks stay bound to this exact turn.
 */
export function renderHomeInlineInvoiceTurn(
  els: HomeInlineInvoiceTurnElements,
  decision: KiRouteDecision,
  draft: FakturaDraft,
  promptText: string,
  chosenLevel: KiLevel,
  callbacks: HomeInlineInvoiceTurnCallbacks,
  options?: HomeInlineInvoiceTurnOptions,
): HomeKiCompletedTurn {
  els.answerCard.dataset.mode = 'invoice';
  const titleText = t('Fakturautkast', 'Invoice draft');
  els.titleEl.textContent = titleText;
  const resolvedLevel = decision.ki_level ?? draft.ki_level ?? null;
  const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
  renderHomeAnswerMetaSlots(
    {
      levelEl: els.levelEl,
      thinkingEl: els.thinkingEl,
      noticesEl: els.noticesEl,
    },
    resolvedLevel,
    thinkingText,
    decision.notices,
    { open: options?.thinkingOpen, label: options?.thinkingLabel },
  );

  els.bodyEl.classList.remove('ki-home-streaming');
  els.bodyEl.replaceChildren();
  show(els.bodyEl, false);

  const editDraftId = draft.edit_draft_id ?? null;
  // Prevent two live issue buttons if this turn revised an earlier archived draft.
  supersedeArchivedInvoiceDrafts(callbacks.completedTurns, editDraftId);

  const turnRecord: HomeKiCompletedTurn = {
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

  const cardEl = mountInlineInvoiceFromDraft(draft, {
    surface: 'frontpage',
    getCompany: callbacks.getCompany,
    promptText,
    onDraftReady: (saved) => {
      callbacks.onDraftReady(turnRecord, saved.id);
    },
    onDraftIssued: () => {
      callbacks.onDraftIssued(turnRecord);
    },
    onDraftDiscarded: () => {
      callbacks.onDraftDiscarded(turnRecord);
    },
    onClarificationReply: (replyText) => {
      callbacks.onClarificationReply(replyText);
    },
  });
  els.proposalsEl.replaceChildren(cardEl);
  show(els.proposalsEl, true);
  els.actionsEl.replaceChildren();
  return turnRecord;
}

export interface ContinueHomeChatParams {
  button: HTMLButtonElement;
  companyId: number;
  chosenLevel: KiLevel;
  statusEl: HTMLElement;
  ensureThread: () => Promise<number | null>;
  isStillCurrent: () => boolean;
  onFailed: () => void;
}

/**
 * Seed the front-page conversation into `/ki/` and navigate when still active.
 */
export async function continueHomeTurnInChat(params: ContinueHomeChatParams): Promise<void> {
  const { button, companyId, chosenLevel, statusEl, ensureThread, isStillCurrent, onFailed } =
    params;
  button.disabled = true;
  const originalLabel = button.textContent ?? '';
  button.textContent = t('Åpner KI-chat …', 'Opening AI chat …');
  setStatus(statusEl, '');
  try {
    const threadId = await ensureThread();
    if (!isStillCurrent()) return;
    if (threadId === null) throw new Error('no_thread');
    storeKiHandoff(buildOpenChatThreadHandoff(companyId, threadId, chosenLevel));
    window.location.href = '/ki/';
  } catch (error: unknown) {
    if (!isStillCurrent()) return;
    onFailed();
    button.disabled = false;
    button.textContent = originalLabel;
    setStatus(
      statusEl,
      error instanceof ApiError
        ? error.message
        : t(
            'Fikk ikke åpnet samtalen i KI-chat. Prøv igjen.',
            'Could not open the conversation in AI chat. Please try again.',
          ),
    );
  }
}

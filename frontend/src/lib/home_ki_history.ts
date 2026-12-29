/**
 * Multi-turn front-page conversation history helpers for `/` (`#ki-welcome`).
 *
 * Keeps prior user bubbles and assistant answers visible above the active
 * streaming turn so follow-ups feel like a real conversation instead of
 * starting fresh, while moving live action/invoice card DOM nodes intact so
 * confirmed or executed states survive follow-up turns.
 */
import type {
  KiChatAttachmentInput,
  KiChatAttachmentSummary,
  KiChatInitialTurn,
  KiChatThreadDetail,
  KiLevel,
  KiRouteDecision,
  KiRouteFollowupContext,
  KiRouteHistoryTurn,
} from './api';
import type { ChatActionProposal } from './api_autopost';
import { createUserChatMessageElement } from './chat_user_message';
import { el, maybe, show } from './dom';
import { clearHomeKiPrompt } from './home_ki_prompt';
import { t } from './i18n';
import { renderMessageAttachments } from './kiattachments';
import { KI_LEVEL_NAMES } from './kiinput';
import { safeRouteHref } from './kirouter';
import { createSavedThinkingBlock } from './kithinking';

const MAX_FRONTEND_HISTORY_TURNS = 12;

export type HomeKiTurnKind = 'inline' | 'invoice' | 'route';

export interface HomeKiCompletedTurn {
  kind: HomeKiTurnKind;
  promptText: string;
  answerText: string;
  titleText: string;
  decision: KiRouteDecision;
  chosenLevel: KiLevel;
  resolvedLevel: KiLevel | null;
  thinkingText: string | null;
  attachments?: KiChatAttachmentInput[];
  attachmentSummaries?: KiChatAttachmentSummary[];
  proposals: ChatActionProposal[];
  invoiceDraftId?: number | null;
  archivedEl?: HTMLElement | null;
}

export interface ArchiveActiveSlots {
  thinkingEl: HTMLElement;
  bodyEl: HTMLElement;
  proposalsEl: HTMLElement;
  noticesEl: HTMLUListElement;
}

function buildArchivedUserBubble(
  promptText: string,
  summaries?: readonly KiChatAttachmentSummary[] | null,
): HTMLElement | null {
  const trimmed = promptText.trim();
  const hasAttachments = summaries !== undefined && summaries !== null && summaries.length > 0;
  if (trimmed === '' && !hasAttachments) return null;

  let article: HTMLElement;
  if (trimmed !== '') {
    article = createUserChatMessageElement({
      content: trimmed,
      attachments: summaries,
      articleClass: 'ki-home-prompt-msg ki-home-history-prompt',
      bubbleClass: 'ki-home-prompt-bubble',
    });
  } else {
    article = document.createElement('article');
    article.className = 'ki-home-prompt-msg ki-home-history-prompt';
    const attEl = renderMessageAttachments(summaries);
    if (attEl !== null) article.append(attEl);
  }
  article.setAttribute('aria-label', t('Spørsmålet ditt', 'Your question'));
  return article;
}

/**
 * Freeze the active front-page turn into `#ki-home-history` before starting a
 * follow-up turn. Moves rendered DOM children (including live action cards) so
 * confirmed/executed card state is preserved across turns.
 */
export function appendArchivedHomeTurn(
  historyEl: HTMLElement,
  turn: HomeKiCompletedTurn,
  slots: ArchiveActiveSlots,
): HTMLElement {
  const wrap = document.createElement('div');
  wrap.className = 'ki-home-history-turn';
  wrap.dataset.turnKind = turn.kind;

  const userEl = buildArchivedUserBubble(turn.promptText, turn.attachmentSummaries);
  if (userEl !== null) wrap.append(userEl);

  const card = document.createElement('article');
  card.className = 'ki-home-history-answer';
  if (turn.kind === 'invoice') {
    card.dataset.mode = 'invoice';
  }

  const head = document.createElement('div');
  head.className = 'ki-home-answer-head';
  const meta = document.createElement('div');
  meta.className = 'ki-home-answer-meta';
  const titleEl = document.createElement('span');
  titleEl.className = 'ki-home-answer-title';
  titleEl.textContent = turn.titleText;
  meta.append(titleEl);
  if (turn.resolvedLevel !== null) {
    const levelEl = document.createElement('span');
    levelEl.className = 'ki-home-answer-level';
    levelEl.dataset.level = turn.resolvedLevel;
    levelEl.textContent = KI_LEVEL_NAMES[turn.resolvedLevel];
    meta.append(levelEl);
  }
  head.append(meta);
  card.append(head);

  if (slots.thinkingEl.childNodes.length > 0) {
    const thinkBox = document.createElement('div');
    thinkBox.className = 'ki-home-answer-thinking';
    const details = slots.thinkingEl.querySelector('details');
    if (details !== null) details.open = false;
    thinkBox.append(...Array.from(slots.thinkingEl.childNodes));
    card.append(thinkBox);
  }

  if (!slots.bodyEl.hidden && slots.bodyEl.childNodes.length > 0) {
    const bodyBox = document.createElement('div');
    bodyBox.className = 'ki-home-answer-body';
    bodyBox.append(...Array.from(slots.bodyEl.childNodes));
    card.append(bodyBox);
  }

  if (!slots.proposalsEl.hidden && slots.proposalsEl.childNodes.length > 0) {
    const proposalsBox = document.createElement('div');
    proposalsBox.className = 'ki-home-answer-proposals';
    proposalsBox.append(...Array.from(slots.proposalsEl.childNodes));
    card.append(proposalsBox);
  }

  if (!slots.noticesEl.hidden && slots.noticesEl.childNodes.length > 0) {
    const noticesBox = document.createElement('ul');
    noticesBox.className = 'ki-home-answer-notices';
    noticesBox.append(...Array.from(slots.noticesEl.childNodes));
    card.append(noticesBox);
  }

  wrap.append(card);
  historyEl.append(wrap);
  show(historyEl, true);
  turn.archivedEl = wrap;
  return wrap;
}

/**
 * Replace an older archived invoice draft card with a quiet status line once a
 * follow-up turn produces an updated version of the same draft, preventing two
 * live issue buttons for one draft.
 */
export function markArchivedInvoiceSuperseded(turn: HomeKiCompletedTurn): void {
  const wrap = turn.archivedEl;
  if (wrap === null || wrap === undefined) return;
  const proposalsBox = wrap.querySelector('.ki-home-answer-proposals');
  if (proposalsBox === null) return;
  const note = document.createElement('p');
  note.className = 'ki-home-history-note';
  note.textContent = t(
    'Fakturautkastet ble oppdatert under.',
    'The invoice draft was updated below.',
  );
  proposalsBox.replaceWith(note);
}

/** Supersede any earlier archived invoice turns referencing the same draft ID. */
export function supersedeArchivedInvoiceDrafts(
  turns: readonly HomeKiCompletedTurn[],
  draftId: number | null,
): void {
  if (draftId === null) return;
  for (const prev of turns) {
    if (prev.kind === 'invoice' && prev.invoiceDraftId === draftId) {
      markArchivedInvoiceSuperseded(prev);
    }
  }
}

/** Clear all archived front-page turns and hide the thread wrapper. */
export function clearHomeKiHistory(threadEl: HTMLElement, historyEl: HTMLElement): void {
  historyEl.replaceChildren();
  show(historyEl, false);
  delete threadEl.dataset.multiTurn;
  show(threadEl, false);
}

/** Build the multi-turn follow-up context sent to `POST …/ki/ruter/strom`. */
export function buildHomeFollowupContext(
  turns: readonly HomeKiCompletedTurn[],
): KiRouteFollowupContext | null {
  const history: KiRouteHistoryTurn[] = [];
  for (const turn of turns) {
    const q = turn.promptText.trim();
    const a = turn.answerText.trim();
    if (q !== '' && a !== '') {
      history.push({ question: q, answer: a });
    }
  }
  const bounded = history.slice(-MAX_FRONTEND_HISTORY_TURNS);
  if (bounded.length === 0) return null;
  const last = bounded[bounded.length - 1]!;
  return {
    previous_question: last.question,
    previous_answer: last.answer,
    ...(bounded.length > 1 ? { history: bounded } : {}),
  };
}

/** Convert completed front-page turns into `initial_turns` for `/ki/` thread creation. */
export function toInitialChatTurns(turns: readonly HomeKiCompletedTurn[]): KiChatInitialTurn[] {
  const out: KiChatInitialTurn[] = [];
  for (const turn of turns) {
    if (turn.kind !== 'inline') continue;
    const answerText = turn.answerText.trim();
    if (answerText === '' && turn.proposals.length === 0) continue;
    out.push({
      user_content: turn.promptText,
      assistant_content: answerText,
      level: turn.decision.ki_level ?? null,
      requested_level: turn.chosenLevel,
      thinking: turn.thinkingText,
      notices: turn.decision.notices ?? [],
      user_attachments: turn.attachments,
      proposed_actions: turn.proposals.map((item) => ({
        action_type: item.action_type,
        payload: item.payload,
      })),
    });
  }
  return out.slice(-MAX_FRONTEND_HISTORY_TURNS);
}

/** Match server-assigned action IDs from a seeded thread back onto live front-page proposals. */
export function hydrateSeededProposals(
  latestTurn: HomeKiCompletedTurn | null,
  created: KiChatThreadDetail,
): void {
  if (latestTurn === null) return;
  const assistantMessages = created.messages.filter((msg) => msg.role === 'assistant');
  const seededAssistant = assistantMessages[assistantMessages.length - 1];
  const savedActions = seededAssistant?.proposed_actions ?? [];
  if (savedActions.length === latestTurn.proposals.length) {
    savedActions.forEach((saved, idx) => {
      const target = latestTurn.proposals[idx];
      if (target !== undefined && saved.action_id !== null) {
        target.action_id = saved.action_id;
        if (saved.attachable_files && saved.attachable_files.length > 0) {
          target.attachable_files = saved.attachable_files;
        }
      }
    });
    return;
  }
  if (savedActions.length === 0) return;
  const remaining = [...savedActions];
  for (const target of latestTurn.proposals) {
    const matchIdx = remaining.findIndex(
      (saved) => saved.action_type === target.action_type && saved.action_id !== null,
    );
    if (matchIdx >= 0) {
      const [matched] = remaining.splice(matchIdx, 1);
      if (matched !== undefined && matched.action_id !== null) {
        target.action_id = matched.action_id;
        if (matched.attachable_files && matched.attachable_files.length > 0) {
          target.attachable_files = matched.attachable_files;
        }
      }
    }
  }
}

/** Update the active answer card's level pill, thinking block, and notices list. */
export function renderHomeAnswerMetaSlots(
  els: {
    levelEl: HTMLElement;
    thinkingEl: HTMLElement;
    noticesEl: HTMLUListElement;
  },
  resolvedLevel: KiLevel | null,
  thinkingText: string | null,
  notices: readonly string[],
  thinkingOptions?: { open?: boolean; label?: string },
): void {
  if (resolvedLevel !== null) {
    els.levelEl.textContent = KI_LEVEL_NAMES[resolvedLevel];
    els.levelEl.dataset.level = resolvedLevel;
    show(els.levelEl, true);
  } else {
    delete els.levelEl.dataset.level;
    show(els.levelEl, false);
  }

  els.thinkingEl.replaceChildren();
  const savedThinking = createSavedThinkingBlock(thinkingText, thinkingOptions);
  if (savedThinking !== null) {
    els.thinkingEl.append(savedThinking);
    show(els.thinkingEl, true);
  } else {
    show(els.thinkingEl, false);
  }

  els.noticesEl.replaceChildren();
  if (notices.length > 0) {
    for (const notice of notices) {
      const li = document.createElement('li');
      li.textContent = notice;
      els.noticesEl.append(li);
    }
    show(els.noticesEl, true);
  } else {
    show(els.noticesEl, false);
  }
}

/** Attach a `Lukk` control to the last archived turn when a follow-up fails before streaming. */
export function attachCloseToLastArchivedTurn(
  historyEl: HTMLElement,
  onClose: () => void,
): void {
  const turns = historyEl.querySelectorAll<HTMLElement>('.ki-home-history-turn');
  const last = turns[turns.length - 1];
  const head = last?.querySelector<HTMLElement>('.ki-home-answer-head');
  if (head === null || head === undefined) return;
  if (head.querySelector('.ki-home-answer-close') !== null) return;
  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'ki-home-answer-close';
  closeBtn.setAttribute('aria-label', t('Lukk svar', 'Close answer'));
  closeBtn.textContent = t('Lukk', 'Close');
  closeBtn.addEventListener('click', onClose);
  head.append(closeBtn);
}

/** Remove any temporary close buttons from archived turns once a live answer card returns. */
export function clearArchivedCloseButtons(historyEl: HTMLElement): void {
  for (const btn of historyEl.querySelectorAll('.ki-home-answer-close')) {
    btn.remove();
  }
}

export interface ActiveTurnDomSlots {
  promptEl: HTMLElement;
  answerEl: HTMLElement;
  titleEl: HTMLElement;
  levelEl: HTMLElement;
  thinkingEl: HTMLElement;
  bodyEl: HTMLElement;
  proposalsEl: HTMLElement;
  noticesEl: HTMLUListElement;
  actionsEl: HTMLElement;
}

/** Reset only the active turn DOM slots while preserving earlier archived turns. */
export function resetHomeActiveTurnSlots(slots: ActiveTurnDomSlots): void {
  delete slots.answerEl.dataset.mode;
  clearHomeKiPrompt(slots.promptEl);
  show(slots.answerEl, false);
  slots.titleEl.textContent = t('Svar', 'Answer');
  slots.thinkingEl.replaceChildren();
  show(slots.thinkingEl, false);
  slots.bodyEl.classList.remove('ki-home-streaming');
  slots.bodyEl.replaceChildren();
  show(slots.bodyEl, true);
  slots.proposalsEl.replaceChildren();
  show(slots.proposalsEl, false);
  slots.noticesEl.replaceChildren();
  show(slots.noticesEl, false);
  slots.actionsEl.replaceChildren();
  delete slots.levelEl.dataset.level;
  show(slots.levelEl, false);
}

export interface HomeKiDomElements {
  kiWelcome: HTMLElement;
  kiHomeForm: HTMLFormElement;
  kiHomeInput: HTMLTextAreaElement;
  kiHomeSend: HTMLButtonElement;
  kiHomeStatus: HTMLParagraphElement;
  kiHomeThread: HTMLDivElement;
  kiHomeHistory: HTMLDivElement;
  kiHomePrompt: HTMLDivElement;
  kiHomeAnswer: HTMLDivElement;
  kiHomeAnswerTitle: HTMLSpanElement;
  kiHomeAnswerLevel: HTMLSpanElement;
  kiHomeAnswerClose: HTMLButtonElement;
  kiHomeAnswerThinking: HTMLDivElement;
  kiHomeAnswerBody: HTMLDivElement;
  kiHomeAnswerProposals: HTMLDivElement;
  kiHomeAnswerNotices: HTMLUListElement;
  kiHomeAnswerActions: HTMLDivElement;
  contextSlot: HTMLDivElement | null;
}

/** Query the front-page `#ki-welcome` DOM slots mounted from `#dashboard-view`. */
export function queryHomeKiElements(): HomeKiDomElements {
  return {
    kiWelcome: el('#ki-welcome'),
    kiHomeForm: el<HTMLFormElement>('#ki-home-form'),
    kiHomeInput: el<HTMLTextAreaElement>('#ki-home-input'),
    kiHomeSend: el<HTMLButtonElement>('#ki-home-send'),
    kiHomeStatus: el<HTMLParagraphElement>('#ki-home-status'),
    kiHomeThread: el<HTMLDivElement>('#ki-home-thread'),
    kiHomeHistory: el<HTMLDivElement>('#ki-home-history'),
    kiHomePrompt: el<HTMLDivElement>('#ki-home-prompt'),
    kiHomeAnswer: el<HTMLDivElement>('#ki-home-answer'),
    kiHomeAnswerTitle: el<HTMLSpanElement>('#ki-home-answer-title'),
    kiHomeAnswerLevel: el<HTMLSpanElement>('#ki-home-answer-level'),
    kiHomeAnswerClose: el<HTMLButtonElement>('#ki-home-answer-close'),
    kiHomeAnswerThinking: el<HTMLDivElement>('#ki-home-answer-thinking'),
    kiHomeAnswerBody: el<HTMLDivElement>('#ki-home-answer-body'),
    kiHomeAnswerProposals: el<HTMLDivElement>('#ki-home-answer-proposals'),
    kiHomeAnswerNotices: el<HTMLUListElement>('#ki-home-answer-notices'),
    kiHomeAnswerActions: el<HTMLDivElement>('#ki-home-answer-actions'),
    contextSlot: maybe<HTMLDivElement>('#ki-home-context-warning'),
  };
}

export function homeActiveTurnSlots(dom: HomeKiDomElements): ActiveTurnDomSlots {
  return {
    promptEl: dom.kiHomePrompt,
    answerEl: dom.kiHomeAnswer,
    titleEl: dom.kiHomeAnswerTitle,
    levelEl: dom.kiHomeAnswerLevel,
    thinkingEl: dom.kiHomeAnswerThinking,
    bodyEl: dom.kiHomeAnswerBody,
    proposalsEl: dom.kiHomeAnswerProposals,
    noticesEl: dom.kiHomeAnswerNotices,
    actionsEl: dom.kiHomeAnswerActions,
  };
}

/** Default placeholder for the front-page KI composer (`/`). */
export function defaultHomeKiPlaceholder(): string {
  return t(
    'Spør om frister, tall eller regler, send en faktura, eller før en utgift …',
    'Ask about deadlines, numbers, or rules, send an invoice, or record an expense …',
  );
}

/** Follow-up placeholder while an inline invoice draft is active on `/`. */
export function invoiceDraftHomeKiPlaceholder(): string {
  return t(
    'Skriv endringer på fakturaen (f.eks. ny pris eller forfall), eller spør om noe nytt …',
    'Type invoice changes (e.g. new price or due date), or ask something new …',
  );
}

/** Render destination links and optional «Fortsett i KI-chat →» button for an inline answer. */
export function renderHomeAnswerActions(
  actionsEl: HTMLElement,
  links: NonNullable<KiRouteDecision['links']>,
  hasProposals: boolean,
  onContinueInChat: ((button: HTMLButtonElement) => Promise<void>) | null,
): void {
  actionsEl.replaceChildren();
  links.forEach((link, idx) => {
    const a = document.createElement('a');
    a.className =
      idx === 0 && !hasProposals ? 'btn btn-primary btn-small' : 'btn btn-ghost btn-small';
    a.href = safeRouteHref(link.href);
    a.title = link.description;
    a.textContent = `${t('Gå til', 'Go to')} ${link.label} →`;
    actionsEl.append(a);
  });

  if (onContinueInChat !== null) {
    const continueBtn = document.createElement('button');
    continueBtn.type = 'button';
    continueBtn.className = 'btn btn-ghost btn-small';
    continueBtn.dataset.continueChat = 'true';
    continueBtn.textContent = t('Fortsett i KI-chat →', 'Continue in AI chat →');
    continueBtn.addEventListener('click', () => {
      void onContinueInChat(continueBtn);
    });
    actionsEl.append(continueBtn);
  }
}

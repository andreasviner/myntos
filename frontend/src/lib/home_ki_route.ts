/**
 * Front-page KI route suggestion renderer and automatic forwarding for
 * recurring-invoice prefill decisions (`fast_faktura_fyll` -> `/faktura/#faste`).
 */
import type {
  Company,
  KiChatAttachmentInput,
  KiChatAttachmentSummary,
  KiLevel,
  KiRouteDecision,
} from './api';
import { setStatus, show } from './dom';
import { currentLanguage, t } from './i18n';
import { KI_LEVEL_NAMES } from './kiinput';
import { buildKiHandoff, describeRouteSuggestion, safeRouteHref, storeKiHandoff } from './kirouter';
import { createSavedThinkingBlock } from './kithinking';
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
  renderAttachmentHeader: (summaries?: readonly KiChatAttachmentSummary[]) => void;
}

export interface HomeRouteRenderOptions {
  thinkingOpen?: boolean;
  thinkingLabel?: string;
  fallbackThinking?: string;
  attachments?: KiChatAttachmentInput[];
  attachmentSummaries?: KiChatAttachmentSummary[];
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
  if (decision.ki_level !== null && decision.ki_level !== undefined) {
    els.levelEl.textContent = KI_LEVEL_NAMES[decision.ki_level];
    els.levelEl.dataset.level = decision.ki_level;
    show(els.levelEl, true);
  } else {
    delete els.levelEl.dataset.level;
    show(els.levelEl, false);
  }

  els.renderAttachmentHeader(options?.attachmentSummaries);

  const thinkingText = (decision.thinking ?? options?.fallbackThinking ?? '').trim() || null;
  els.thinkingEl.replaceChildren();
  const savedThinking = createSavedThinkingBlock(thinkingText, {
    open: options?.thinkingOpen,
    label: options?.thinkingLabel,
  });
  if (savedThinking !== null) {
    els.thinkingEl.append(savedThinking);
    show(els.thinkingEl, true);
  } else {
    show(els.thinkingEl, false);
  }

  const messageEl = document.createElement('p');
  messageEl.textContent = suggestion.message;
  els.bodyEl.classList.remove('ki-home-streaming');
  els.bodyEl.replaceChildren(messageEl);
  show(els.bodyEl, true);

  els.noticesEl.replaceChildren();
  if (decision.notices.length > 0) {
    for (const notice of decision.notices) {
      const li = document.createElement('li');
      li.textContent = notice;
      els.noticesEl.append(li);
    }
    show(els.noticesEl, true);
  } else {
    show(els.noticesEl, false);
  }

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
      window.location.href = suggestion.href;
    });
    els.actionsEl.append(openBtn);
  } else {
    const openLink = document.createElement('a');
    openLink.className = 'btn btn-primary btn-small';
    openLink.href = suggestion.href;
    openLink.textContent = suggestion.actionLabel;
    els.actionsEl.append(openLink);
  }

  show(els.answerCard, true);
}

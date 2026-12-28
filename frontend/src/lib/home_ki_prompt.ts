/**
 * Front-page user prompt bubble rendered above `#ki-home-answer`.
 *
 * Uses `createUserChatMessageElement` (pure `textContent`) so user-typed text
 * never touches the Markdown renderer, matching `/ki/`'s user bubble styling
 * and attachment-chip placement.
 */

import type { KiChatAttachmentSummary } from './api';
import { createUserChatMessageElement } from './chat_user_message';
import { show } from './dom';
import { t } from './i18n';
import { renderMessageAttachments } from './kiattachments';

/** Clear and hide the front-page user prompt bubble slot. */
export function clearHomeKiPrompt(container: HTMLElement): void {
  container.replaceChildren();
  show(container, false);
}

/**
 * Render the active question (and any attached file pills) as a user bubble
 * directly above the front-page KI answer card.
 */
export function showHomeKiPrompt(
  container: HTMLElement,
  content: string,
  attachments?: readonly KiChatAttachmentSummary[] | null,
): void {
  const trimmed = content.trim();
  const hasAttachments = attachments !== undefined && attachments !== null && attachments.length > 0;
  if (trimmed === '' && !hasAttachments) {
    clearHomeKiPrompt(container);
    return;
  }

  let messageEl: HTMLElement;
  if (trimmed !== '') {
    messageEl = createUserChatMessageElement({
      content: trimmed,
      attachments,
      articleClass: 'ki-home-prompt-msg',
      bubbleClass: 'ki-home-prompt-bubble',
    });
  } else {
    messageEl = document.createElement('article');
    messageEl.className = 'ki-home-prompt-msg';
    const attEl = renderMessageAttachments(attachments);
    if (attEl !== null) messageEl.append(attEl);
  }
  messageEl.setAttribute('aria-label', t('Spørsmålet ditt', 'Your question'));

  container.replaceChildren(messageEl);
  show(container, true);
}

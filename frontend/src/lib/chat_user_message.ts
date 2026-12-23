/**
 * Pure `textContent` builder for user-authored chat messages across KI surfaces.
 *
 * Kept strictly separate from `kichat.ts` (`renderMarkdown`) so DOM input text
 * (`textarea.value`) can never flow into markdown link/DOM parsing.
 */

import type { KiChatAttachmentSummary } from './api';
import { renderMessageAttachments } from './kiattachments';

export interface UserChatMessageOptions {
  content: string;
  attachments?: readonly KiChatAttachmentSummary[] | null;
  articleClass: string;
  bubbleClass: string;
}

export function createUserChatMessageElement(options: UserChatMessageOptions): HTMLElement {
  const wrap = document.createElement('article');
  wrap.className = options.articleClass;

  const attEl = renderMessageAttachments(options.attachments);
  if (attEl !== null) wrap.append(attEl);

  const bubble = document.createElement('div');
  bubble.className = options.bubbleClass;
  bubble.textContent = options.content;
  wrap.append(bubble);

  return wrap;
}

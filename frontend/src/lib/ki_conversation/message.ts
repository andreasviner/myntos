/** One answer from the KI as it stands when it is finished, or read from a saved conversation. */

import type { Chart, Company, KiChatMessage } from '../api';
import type { KiChatMessageWithActions } from '../api_autopost';
import { renderChart } from '../charts';
import { renderChatPdfCard, type PdfUrlRegistry } from '../chatpdf';
import { t } from '../i18n';
import { renderChatActionCard, type ChatActionCardHost } from '../ki_chat_action_card';
import { chartPeriodLabel, renderMarkdown } from '../kichat';
import { KI_LEVEL_NAMES } from '../kiinput';
import { createSavedThinkingBlock } from '../kithinking';

/** What a message needs to know about the conversation it is in. */
export interface MessageContext {
  company(): Company | undefined;
  threadId(): number | null;
  pdfUrls: PdfUrlRegistry;
  /** A narrow place, such as the help window. */
  compact: boolean;
  actions: ChatActionCardHost;
}

export interface ThinkingState {
  open?: boolean;
  label?: string;
}

function box(className: string, ...children: Node[]): HTMLElement {
  const element = document.createElement('div');
  element.className = className;
  element.append(...children);
  return element;
}

export function chartCard(chart: Chart): HTMLElement {
  const figure = renderChart(chart);
  const card = box('chat-chart-card', figure);
  card.dataset.dataset = chart.dataset.name;
  const period = chartPeriodLabel(chart);
  if (period !== null && period !== '') {
    const caption = document.createElement('p');
    caption.className = 'chat-chart-period';
    caption.textContent = t(`Periode: ${period}`, `Period: ${period}`);
    const title = figure.querySelector('.chart-title');
    if (title !== null) {
      const header = box('chat-chart-head');
      title.replaceWith(header);
      header.append(title, caption);
    } else {
      card.append(caption);
    }
  }
  return card;
}

export function pdfCard(
  doc: NonNullable<KiChatMessage['documents']>[number],
  context: MessageContext,
): HTMLElement {
  return renderChatPdfCard(doc, {
    companyId: context.company()?.id ?? null,
    threadId: context.threadId(),
    compact: context.compact,
    urlRegistry: context.pdfUrls,
  });
}

function noticeBox(notices: string[]): HTMLElement {
  return box(
    'chat-notices',
    ...notices.map((notice) => {
      const line = document.createElement('span');
      const link = document.createElement('a');
      link.href = '/planer/';
      link.textContent = t('Se KI-planene', 'See the AI plans');
      line.append(notice, ' ', link);
      return line;
    }),
  );
}

/** The KI's side of a conversation. Markdown is rendered here, and only for what the KI wrote. */
export function createAssistantMessage(
  message: KiChatMessage,
  context: MessageContext,
  thinking?: ThinkingState,
): HTMLElement {
  const wrap = document.createElement('article');
  wrap.className = 'chat-msg chat-msg--assistant';

  const thought = createSavedThinkingBlock(message.thinking, thinking);
  if (thought !== null) wrap.append(thought);

  const charts = message.charts ?? [];
  const documents = message.documents ?? [];
  const actions = (message as KiChatMessageWithActions).proposed_actions ?? [];
  const somethingElse = charts.length + documents.length + actions.length > 0;
  if (message.content.trim() !== '' || !somethingElse) {
    wrap.append(box('chat-bubble', renderMarkdown(message.content)));
  }
  if (charts.length > 0) wrap.append(box('chat-charts', ...charts.map(chartCard)));
  if (documents.length > 0) {
    wrap.append(box('chat-pdfs', ...documents.map((doc) => pdfCard(doc, context))));
  }
  if (actions.length > 0) {
    wrap.append(
      box('chat-actions', ...actions.map((action) => renderChatActionCard(action, context.actions))),
    );
  }
  if (message.notices.length > 0) wrap.append(noticeBox(message.notices));
  if (message.level !== null) {
    const pill = document.createElement('span');
    pill.className = 'chat-level-pill';
    pill.dataset.level = message.level;
    pill.textContent = KI_LEVEL_NAMES[message.level] ?? message.level;
    wrap.append(box('chat-msg-meta', pill));
  }
  return wrap;
}

/** One answer from the KI as it stands when it is finished, or read from a saved conversation. */

import type { Chart, Company, KiChatMessage } from '../api';
import type { KiChatMessageWithActions } from '../api_autopost';
import { renderChart } from '../charts';
import { renderChatActionGroup } from '../chat_cards/inline_batch_stack';
import { renderChatPdfCard, type PdfUrlRegistry } from '../chatpdf';
import { t } from '../i18n';
import type { ChatActionCardHost } from '../ki_chat_action_card';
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

function makeCompactionChevronSvg(): SVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const mk = <K extends keyof SVGElementTagNameMap>(
    tag: K,
    attrs: Record<string, string>,
  ): SVGElement => {
    const node =
      typeof document.createElementNS === 'function'
        ? document.createElementNS(ns, tag)
        : (document.createElement(tag) as unknown as SVGElement);
    for (const [key, value] of Object.entries(attrs)) {
      node.setAttribute(key, value);
    }
    return node;
  };
  const svg = mk('svg', {
    class: 'chat-compaction-divider__chev',
    viewBox: '0 0 16 16',
    width: '14',
    height: '14',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.append(
    mk('path', {
      d: 'M4 6l4 4 4-4',
      stroke: 'currentColor',
      'stroke-width': '1.6',
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
    }),
  );
  return svg;
}

/**
 * Subtle hairline divider with collapsed `<details>` for `role === 'compaction'`
 * messages (both live after compacting and when reopening a saved thread).
 * Never rendered as a fake user or assistant chat bubble.
 */
export function createCompactionMessage(content: string): HTMLElement {
  const details = document.createElement('details');
  details.className = 'chat-compaction-divider';
  details.dataset.role = 'compaction-divider';

  const summary = document.createElement('summary');
  summary.className = 'chat-compaction-divider__summary';

  const label = document.createElement('span');
  label.className = 'chat-compaction-divider__label';
  label.textContent = t(
    'Samtalen ble komprimert · tidligere meldinger oppsummert for KI',
    'Conversation compacted · earlier messages summarized for AI',
  );

  summary.append(label, makeCompactionChevronSvg());

  const body = document.createElement('div');
  body.className = 'chat-compaction-divider__body';
  const trimmed = content.trim();
  if (trimmed !== '') {
    body.setAttribute('data-no-translate', '');
    body.append(renderMarkdown(trimmed));
  } else {
    const fallback = document.createElement('p');
    fallback.textContent = t(
      'Tidligere meldinger ble oppsummert for å frigjøre kontekst.',
      'Earlier messages were summarized to free up context.',
    );
    body.append(fallback);
  }

  details.append(summary, body);
  return details;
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
    wrap.append(box('chat-actions', renderChatActionGroup(actions, context.actions)));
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

/** An answer while it is being written: what the KI is doing, then the words, charts and PDFs as they come. */

import type { KiChatStreamHandlers } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { renderChatActionGroup } from '../chat_cards/inline_batch_stack';
import { renderBuildingPdfCard } from '../chatpdf';
import { show } from '../dom';
import { renderMarkdown } from '../kichat';
import { createLiveThinkingBlock, type FinishedThinking } from '../kithinking';
import { chartCard, pdfCard, type MessageContext } from './message';

export interface LiveAnswer {
  readonly element: HTMLElement;
  readonly handlers: Pick<
    KiChatStreamHandlers,
    'onStatus' | 'onThinking' | 'onDelta' | 'onReset' | 'onChart' | 'onDocument' | 'onAction'
  >;
  /** Stop the thinking line, and say what was thought. */
  finish(): FinishedThinking;
  /** Stop any live thinking ticker immediately without changing finished copy. */
  stop(): void;
  /** It stopped before it was done: what came stays, without the blinking cursor. */
  cutShort(): void;
  /** Whether anything a person can read has come. */
  hasContent(): boolean;
}

export interface LiveAnswerOptions {
  signal?: AbortSignal;
  hasAttachments?: boolean;
}

function part(className: string): HTMLElement {
  const element = document.createElement('div');
  element.className = className;
  element.hidden = true;
  return element;
}

/** `listening` is false once the conversation was cleared or changed, and then nothing is drawn. */
export function createLiveAnswer(
  context: MessageContext,
  listening: () => boolean,
  onGrow: () => void,
  options: LiveAnswerOptions = {},
): LiveAnswer {
  const element = document.createElement('article');
  element.className = 'chat-msg chat-msg--assistant';
  const thinking = createLiveThinkingBlock({
    initialPhase: 'tenker',
    loaderSize: context.compact ? 26 : 30,
    signal: options.signal,
    hasAttachments: options.hasAttachments,
  });
  const words = part('chat-bubble chat-streaming-cursor');
  const charts = part('chat-charts');
  const documents = part('chat-pdfs');
  const actions = part('chat-actions');
  element.append(thinking.element, words, charts, documents, actions);

  let text = '';
  let others = 0;
  let building: HTMLElement | null = null;
  let streamedProposals: ChatActionProposal[] = [];

  const hasContent = (): boolean => text !== '' || others > 0;
  /** Draw something, unless nobody is listening any more. */
  const draw = (change: () => void): void => {
    if (!listening()) return;
    change();
    onGrow();
  };
  const stopBuilding = (): void => {
    building?.remove();
    building = null;
    if (documents.childElementCount === 0) show(documents, false);
  };

  return {
    element,
    hasContent,
    finish: () => thinking.finish(),
    stop: () => thinking.stop(),
    cutShort: () => {
      words.classList.remove('chat-streaming-cursor');
      stopBuilding();
    },
    handlers: {
      onStatus: (status) =>
        draw(() => {
          thinking.setPhase(status.fase, status.detalj, status.ferdigheter);
          if (status.fase !== 'bygger_pdf' || !hasContent() || building !== null) return;
          building = renderBuildingPdfCard(status.detalj);
          documents.append(building);
          show(documents, true);
        }),
      onThinking: (piece) => draw(() => thinking.appendThinking(piece)),
      onDelta: (piece) =>
        draw(() => {
          if (!hasContent()) thinking.finish();
          text += piece;
          words.replaceChildren(renderMarkdown(text));
          show(words, true);
        }),
      onReset: () =>
        draw(() => {
          text = '';
          others = 0;
          building = null;
          streamedProposals = [];
          for (const each of [words, charts, documents, actions]) {
            each.replaceChildren();
            show(each, false);
          }
          thinking.resume();
        }),
      onChart: (chart) =>
        draw(() => {
          if (!hasContent()) thinking.finish();
          others += 1;
          charts.append(chartCard(chart));
          show(charts, true);
        }),
      onDocument: (doc) =>
        draw(() => {
          if (!hasContent()) thinking.finish();
          stopBuilding();
          others += 1;
          documents.append(pdfCard(doc, context));
          show(documents, true);
        }),
      onAction: (proposal) =>
        draw(() => {
          if (!hasContent()) thinking.finish();
          others += 1;
          streamedProposals.push(proposal);
          actions.replaceChildren(renderChatActionGroup(streamedProposals, context.actions));
          show(actions, true);
        }),
    },
  };
}

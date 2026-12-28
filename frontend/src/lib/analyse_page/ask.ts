/** The box a question is typed in, and the saved topics under Nøkkeltall. */

import type { AnalysisTopic } from '../api';
import { el, show } from '../dom';
import { t } from '../i18n';
import { mountComposer, type Composer } from '../ki_conversation/composer';
import { h, pressable } from './build';

/** An answer usually comes sooner than this, and then the button need not say anything. */
const PATIENCE_MS = 350;

export interface Ask {
  readonly composer: Composer;
  readonly submit: HTMLButtonElement;
  /** Whether the KI can be asked here. Without it the box is for figures only, and says so. */
  setKi(on: boolean): void;
  setBusy(busy: boolean): void;
  /** A line under the box, about the question itself, and what can be done about it. */
  say(text: string | null, action?: HTMLElement): void;
  drawTopics(topics: AnalysisTopic[], chosen: string[]): void;
}

export interface AskHandlers {
  /** Something was typed, or files were attached. */
  onAsk: (typed: string) => void;
  onTopic: (id: string) => void;
}

export function mountAsk({ onAsk, onTopic }: AskHandlers): Ask {
  const field = el<HTMLTextAreaElement>('#an-question');
  const submit = el<HTMLButtonElement>('#an-ask-submit');
  const box = el('#an-ask');
  const attach = box.querySelector<HTMLElement>('[data-ki-attach]');
  const forKiOnly = box.querySelectorAll<HTMLElement>('[data-ki-levels], [data-ki-hint]');
  const said = el('#an-ask-said');
  const topicRow = el('#an-topics');
  const composer = mountComposer(el<HTMLFormElement>('#an-ask'), field, () => {
    // Enter works while the button is waiting, and a second question is not for that.
    if (!submit.disabled) onAsk(composer.text);
  });
  let patience: number | undefined;

  return {
    composer,
    submit,
    setKi: (on) => {
      if (attach !== null) show(attach, on);
      // With the KI, the box itself decides what there is to choose between.
      if (!on) for (const part of forKiOnly) show(part, false);
      field.placeholder = on
        ? t(
            'Spør om en graf eller regnskapet, f.eks. «Vis meg en graf over lønn i år»',
            'Ask for a chart or about your books, e.g. "Show me a graph of payroll this year"',
          )
        : t('Hvor mye papir kjøpte vi fra Staples i fjor?', 'How much paper did we buy from Staples last year?');
    },
    setBusy: (busy) => {
      submit.disabled = busy;
      window.clearTimeout(patience);
      if (busy) {
        patience = window.setTimeout(() => {
          submit.textContent = t('Leter …', 'Looking …');
        }, PATIENCE_MS);
      } else {
        submit.textContent = t('Spør', 'Ask');
      }
    },
    say: (text, action) => {
      said.replaceChildren(...(text === null ? [] : [text]), ...(action === undefined ? [] : [' ', action]));
      show(said, text !== null);
    },
    drawTopics: (topics, chosen) => {
      topicRow.replaceChildren(
        h('span', { class: 'an-row-label' }, t('Temaene deres', 'Your topics')),
        ...topics.map((topic) => {
          const id = String(topic.id);
          const button = pressable(topic.navn, 'an-choice', () => onTopic(id));
          button.setAttribute('data-no-translate', '');
          button.setAttribute('aria-pressed', String(chosen.includes(id)));
          return button;
        }),
      );
      show(topicRow, topics.length > 0);
    },
  };
}

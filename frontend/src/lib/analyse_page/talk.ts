/**
 * The KI in the box on Analyse: the same conversation as on `/ki/`, held where
 * the question was asked. It can do everything the full chat can, such as making
 * an invoice. Fetched the first time somebody asks for more than a figure.
 */

import type { Company } from '../api';
import { reportUnexpectedError } from '../clienterrors';
import { el, setStatus, show } from '../dom';
import { t } from '../i18n';
import type { Conversation } from '../ki_conversation/conversation';
import type { KiInputs } from '../kiinput';
import type { Ask } from './ask';

const BOX = 'analyse-ki';

export interface Talk {
  /** Ask the KI `question`, or what is in the box when there are only files. */
  ask(question: string): Promise<void>;
  /** Whether a conversation is on screen. What is typed then is part of it. */
  isOpen(): boolean;
  /** Files go to the KI: the figures cannot read them. */
  hasFiles(): boolean;
}

export function mountTalk(company: Company, box: Ask, inputs: KiInputs): Talk {
  const panel = el('#an-talk');
  const error = el('#an-talk-error');
  let conversation: Conversation | null = null;

  async function open(): Promise<Conversation> {
    if (conversation !== null) return conversation;
    const { mountConversation } = await import('../ki_conversation/styled');
    conversation ??= mountConversation({
      composer: box.composer,
      send: box.submit,
      sendLabel: () => t('Spør', 'Ask'),
      inputId: BOX,
      inputs: () => inputs,
      company: () => company,
      list: el('#an-talk-list'),
      error,
      page: '/analyse/',
      compact: true,
      fullChat: el<HTMLAnchorElement>('#an-talk-full'),
      onOpen: (on) => show(panel, on),
    });
    return conversation;
  }

  el('#an-talk-close').addEventListener('click', () => {
    conversation?.clear();
    box.composer.answered();
  });

  return {
    ask: async (question) => {
      box.say(null);
      try {
        await (await open()).ask(question);
      } catch (failed: unknown) {
        reportUnexpectedError(failed);
        setStatus(
          error,
          t('Fikk ikke åpnet samtalen med KI-en. Prøv igjen.', 'Could not open the conversation with the AI. Try again.'),
        );
      }
    },
    isOpen: () => conversation?.isOpen() ?? false,
    hasFiles: () => inputs.isReadingFiles(BOX) || inputs.attachments(BOX).length > 0,
  };
}

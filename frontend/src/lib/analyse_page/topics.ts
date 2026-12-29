/** Topics: words saved under a name. Saving one from a search, and changing or deleting them. */

import {
  changeAnalysisTopic,
  createAnalysisTopic,
  deleteAnalysisTopic,
  type AnalysisTopic,
  type AnalysisTopicInput,
} from '../api';
import { NO_FILTERS, type Filters } from '../analyse_filters';
import { wordsFrom } from '../analyse_options';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { errorText, h, pressable, whileBusy, type PageContext } from './build';

export interface Topics {
  /** Offer «Lagre som tema» for the words of a search. */
  offer(filters: Filters): void;
  draw(topics: AnalysisTopic[]): void;
}

interface Fields {
  name: HTMLInputElement;
  words: HTMLInputElement;
  excluded: HTMLInputElement;
}

export function mountTopics(ctx: PageContext, onChanged: () => Promise<void>): Topics {
  const saveBox = el('#an-topic-save');
  const manager = el<HTMLDetailsElement>('#an-topic-manager');
  const list = el('#an-topic-list');
  const status = el('#an-topic-status');

  function field(label: string, value: string, hint?: string): [HTMLLabelElement, HTMLInputElement] {
    const input = h('input', { attrs: { type: 'text', maxlength: '200', autocomplete: 'off' } });
    input.value = value;
    return [
      h('label', { class: 'field' }, h('span', {}, label), input, hint === undefined ? null : h('span', { class: 'field-hint' }, hint)),
      input,
    ];
  }

  /** The three fields of a topic, the same when making one and when changing one. */
  function form(topic: AnalysisTopicInput, submitLabel: string, onSubmit: (body: AnalysisTopicInput) => Promise<void>, ...others: HTMLElement[]): { form: HTMLFormElement; fields: Fields } {
    const [nameField, name] = field(t('Navn', 'Name'), topic.navn);
    const [wordField, words] = field(
      t('Ord å lete etter', 'Words to look for'),
      topic.ord.join(', '),
      t('Skill med komma. «papir» finner også «kopipapir».', 'Separate with commas. "papir" also finds "kopipapir".'),
    );
    const [excludedField, excluded] = field(
      t('Ikke ta med linjer med', 'Leave out lines with'),
      topic.uten_ord.join(', '),
      t('Valgfritt, for eksempel «toalettpapir».', 'Optional, for example "toalettpapir".'),
    );
    name.required = true;
    name.maxLength = 60;
    const node = h(
      'form',
      { class: 'an-topic-form' },
      nameField,
      wordField,
      excludedField,
      h('div', { class: 'an-choices' }, h('button', { class: 'btn btn-primary btn-small', attrs: { type: 'submit' } }, submitLabel), ...others),
    );
    node.addEventListener('submit', (event) => {
      event.preventDefault();
      clearStatus(status);
      void whileBusy(
        node,
        () => onSubmit({ navn: name.value.trim(), ord: wordsFrom(words.value), uten_ord: wordsFrom(excluded.value) }),
        (error) => setStatus(status, errorText(error, t('Vi fikk ikke lagret temaet. Prøv igjen.', 'We could not save the topic. Try again.'))),
      );
    });
    return { form: node, fields: { name, words, excluded } };
  }

  function drawOffer(filters: Filters): void {
    const open = pressable(t('Lagre som tema', 'Save as a topic'), 'btn btn-ghost btn-small', () => {
      const [word = ''] = filters.ord;
      const { form: node, fields } = form(
        { navn: word.charAt(0).toUpperCase() + word.slice(1), ord: filters.ord, uten_ord: filters.uten_ord },
        t('Lagre tema', 'Save topic'),
        async (body) => {
          const saved = await createAnalysisTopic(ctx.companyId, body);
          await onChanged();
          // The topic takes the place of its words, so the same answer now has a name.
          ctx.go({ ...filters, ord: [], uten_ord: [], tema: [...filters.tema, String(saved.id)] });
        },
        pressable(t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small', () => drawOffer(filters)),
      );
      saveBox.replaceChildren(
        h(
          'p',
          { class: 'card-hint' },
          t(
            'Et tema er ord dere leter etter ofte, lagret under et navn. Nye bilag kommer med av seg selv.',
            'A topic is words you look for often, saved under a name. New vouchers are included by themselves.',
          ),
        ),
        node,
      );
      fields.name.select();
      fields.name.focus();
    });
    saveBox.replaceChildren(open);
  }

  function drawRow(topic: AnalysisTopic): HTMLElement {
    const row = h('li', { class: 'an-topic' });
    const closed = (): void => {
      const change = pressable(t('Endre', 'Change'), 'btn btn-ghost btn-small', opened);
      change.setAttribute('aria-label', t(`Endre ${topic.navn}`, `Change ${topic.navn}`));
      row.replaceChildren(
        h(
          'div',
          {},
          h('strong', { own: true }, topic.navn),
          h('p', { class: 'card-hint', own: true }, topic.ord.join(', ')),
        ),
        change,
      );
    };
    const opened = (): void => {
      const remove = pressable(t('Slett tema', 'Delete topic'), 'btn-danger-link', () => {
        clearStatus(status);
        void whileBusy(
          row,
          async () => {
            await deleteAnalysisTopic(ctx.companyId, topic.id);
            await onChanged();
            setStatus(status, t(`${topic.navn} er slettet. Bilagene er uendret.`, `${topic.navn} is deleted. The vouchers are unchanged.`), 'ok');
          },
          (error) => setStatus(status, errorText(error, t('Vi fikk ikke slettet temaet. Prøv igjen.', 'We could not delete the topic. Try again.'))),
        );
      });
      const { form: node, fields } = form(
        topic,
        t('Lagre', 'Save'),
        async (body) => {
          await changeAnalysisTopic(ctx.companyId, topic.id, body);
          await onChanged();
          setStatus(status, t('Lagret.', 'Saved.'), 'ok');
          ctx.refresh();
        },
        pressable(t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small', closed),
        remove,
      );
      row.replaceChildren(node);
      fields.name.focus();
    };
    closed();
    return row;
  }

  return {
    offer: (filters) => {
      const offered = ctx.canWrite && filters.ord.length > 0;
      show(saveBox, offered);
      if (offered) drawOffer(filters);
      else saveBox.replaceChildren();
    },
    draw: (topics) => {
      show(manager, ctx.canWrite && topics.length > 0);
      if (topics.length === 0) manager.open = false;
      list.replaceChildren(...topics.map(drawRow));
    },
  };
}

/** A search for one topic and nothing else, in the period on the page. */
export function onlyTopic(filters: Filters, id: string): Filters {
  return {
    ...NO_FILTERS,
    fra: filters.fra,
    til: filters.til,
    allTid: filters.allTid,
    tema: filters.tema.includes(id) ? [] : [id],
  };
}

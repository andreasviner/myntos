/** «Verdt en titt»: a short list, with the one press that settles each thing. */

import {
  confirmAnalysisDocument,
  dismissAnalysisFinding,
  getAnalysisAttention,
  getAnalysisDocument,
  getAnalysisRun,
  startDocumentReading,
  undoAnalysisFindingDismissal,
  type AnalysisAttention,
  type KiLevel,
  type KiStatus,
} from '../api';
import { alikeText, shortList, type Shown } from '../analyse_attention';
import { amountText } from '../analyse_figures';
import type { Dates } from '../analyse_period';
import { costText, nextReading } from '../analyse_levels';
import { DEEP_POLL_MS, runErrorText, voucherHref } from '../analyse_reports';
import { watchReading } from '../analyse_watch';
import { reportUnexpectedError } from '../clienterrors';
import { el, show } from '../dom';
import { t } from '../i18n';
import { KI_LEVEL_NAMES } from '../kiinput';
import { errorText, h, linkTo, pressable, whileBusy, type PageContext } from './build';
import { documentPanel } from './document_panel';
import { mountProgress } from './progress_bar';

/** Shown before «Vis alle». */
const TOP = 5;

export interface Attention {
  /** Fetched once per period, unless `again`. */
  load(dates: Dates, again?: boolean): Promise<void>;
  setKiStatus(status: KiStatus | null): void;
}

export function mountAttention(ctx: PageContext): Attention {
  const section = el('#an-attention');
  const list = el('#an-attention-list');
  const more = el('#an-attention-more');

  let kiStatus: KiStatus | null = null;
  let shownFor: Dates | null = null;
  let periodFrom: string | undefined;
  let asked = 0;
  let watching: Array<() => void> = [];
  let panelCleanups = new Set<() => void>();
  let resourceEpoch = 0;

  function stopRowResources(): void {
    resourceEpoch += 1;
    for (const stop of watching) stop();
    watching = [];
    for (const cleanup of panelCleanups) cleanup();
    panelCleanups = new Set();
  }

  window.addEventListener('pagehide', stopRowResources);

  async function load(dates: Dates, again = false): Promise<void> {
    if (
      !again &&
      shownFor !== null &&
      shownFor.fra === dates.fra &&
      shownFor.til === dates.til &&
      Boolean(shownFor.allTid) === Boolean(dates.allTid)
    ) {
      return;
    }
    shownFor = dates;
    const ask = ++asked;
    list.setAttribute('aria-busy', 'true');
    try {
      const { periode, funn } = await getAnalysisAttention(ctx.companyId, {
        ...(dates.fra === null ? {} : { fra: dates.fra }),
        ...(dates.til === null ? {} : { til: dates.til }),
        ...(dates.allTid === true && dates.fra === null && dates.til === null ? { all_tid: true } : {}),
      });
      if (ask !== asked) return;
      periodFrom = periode.fra;
      draw(funn, false);
      show(section, true);
    } catch (error: unknown) {
      if (ask !== asked) return;
      // The figures above stand without it.
      stopRowResources();
      show(section, false);
      shownFor = null;
      reportUnexpectedError(error);
    } finally {
      if (ask === asked) {
        list.removeAttribute('aria-busy');
        list.removeAttribute('data-first');
      }
    }
  }

  function draw(items: AnalysisAttention[], all: boolean): void {
    stopRowResources();
    const shown = all ? items.map((item) => ({ item, alike: 0 })) : shortList(items, TOP);
    list.replaceChildren(...shown.map(row));
    if (items.length === 0) {
      list.append(
        h('li', { class: 'card-hint' }, t('Kontrollene fant ingenting å se på i denne perioden.', 'The checks found nothing to look at in this period.')),
      );
    }
    more.replaceChildren(
      ...(items.length > shown.length
        ? [pressable(t(`Vis alle ${items.length}`, `Show all ${items.length}`), 'btn btn-ghost btn-small', () => draw(items, true))]
        : []),
    );
  }

  function row({ item, alike }: Shown): HTMLElement {
    const actions = h('div', { class: 'an-choices an-attention-actions' });
    const said = h('p', { class: 'an-attention-said', attrs: { role: 'status', hidden: '' } });
    const below = h('div', { attrs: { hidden: '' } });
    const say = (...text: Array<Node | string>): void => {
      said.replaceChildren(...text);
      show(said, text.length > 0);
    };
    const failed = (error: unknown): void =>
      say(errorText(error, t('Det gikk ikke. Prøv igjen.', 'That did not work. Try again.')));

    let closeActivePanel: (() => void) | null = null;

    /** Settled: the row stays, quieter, so the list does not jump under the finger. */
    const settled = (text: string, undo?: HTMLElement): void => {
      closeActivePanel?.();
      node.dataset.settled = '';
      show(actions, false);
      show(below, false);
      below.replaceChildren();
      say(text, ...(undo === undefined ? [] : [' ', undo]));
    };

    const node = h(
      'li',
      { class: 'an-attention', data: { alvor: item.alvor } },
      h(
        'div',
        { class: 'an-attention-head' },
        h('h3', { own: true }, item.tittel),
        item.alvor === 'viktig' ? h('span', { class: 'an-tag' }, t('Viktig', 'Important')) : null,
        item.belop === null ? null : h('span', { class: 'an-attention-amount', own: true }, amountText(item.belop)),
      ),
      h('p', { own: true }, `${item.forklaring} ${item.hva_gjore}`.trim()),
      item.bilag.length === 0 ? null : voucherLinks(item.bilag.map((voucher) => voucher.bilagsnr)),
      alike === 0 ? null : h('p', { class: 'an-alike' }, alikeText(alike)),
      actions,
      said,
      below,
    );

    if (!ctx.canWrite) {
      show(actions, false);
    } else if (item.type === 'kontroll') {
      actions.append(
        pressable(t('Dette er riktig', 'This is right'), 'btn btn-ghost btn-small', () => {
          say();
          void whileBusy(
            actions,
            async () => {
              await dismissAnalysisFinding(ctx.companyId, { kode: item.kode, emne: item.emne });
              settled(t('Markert som riktig.', 'Marked as right.'), undoButton());
            },
            failed,
          );
        }),
      );
    } else if (item.dokument_id !== null) {
      drawDocumentActions(item.dokument_id);
    }

    function undoButton(): HTMLButtonElement {
      return pressable(t('Angre', 'Undo'), 'btn-link', () => {
        void whileBusy(
          said,
          async () => {
            await undoAnalysisFindingDismissal(ctx.companyId, { kode: item.kode, emne: item.emne });
            delete node.dataset.settled;
            show(actions, true);
            say();
          },
          failed,
        );
      });
    }

    function drawDocumentActions(documentId: number): void {
      let activePanelDestroy: (() => void) | null = null;
      const closePanel = (): void => {
        if (activePanelDestroy !== null) {
          panelCleanups.delete(activePanelDestroy);
          activePanelDestroy();
          activePanelDestroy = null;
        }
        show(below, false);
        below.replaceChildren();
        correct.setAttribute('aria-expanded', 'false');
      };
      closeActivePanel = closePanel;
      const correct = pressable(t('Rett opp', 'Correct it'), 'btn btn-ghost btn-small', () => {
        const open = below.hidden;
        if (!open) {
          closePanel();
          return;
        }
        correct.setAttribute('aria-expanded', 'true');
        show(below, true);
        below.replaceChildren();
        const panel = documentPanel(ctx, documentId, {
          onSaved: () => {
            if (activePanelDestroy !== null) {
              panelCleanups.delete(activePanelDestroy);
              activePanelDestroy = null;
            }
            settled(t('Rettet og lagret. Det brukes i alle svar fra nå av.', 'Corrected and saved. All answers use it from now on.'));
            ctx.refresh();
          },
          onClose: () => {
            closePanel();
            correct.focus();
          },
        });
        activePanelDestroy = panel.destroy;
        panelCleanups.add(panel.destroy);
        below.append(panel.element);
      });
      correct.setAttribute('aria-expanded', 'false');
      actions.append(
        pressable(t('Stemmer', 'That is right'), 'btn btn-ghost btn-small', () => {
          say();
          const epoch = resourceEpoch;
          void whileBusy(
            actions,
            async () => {
              await confirmAnalysisDocument(ctx.companyId, documentId, null);
              if (epoch !== resourceEpoch || !node.isConnected) return;
              settled(t('Bekreftet. KI leser ikke dette dokumentet på nytt.', 'Confirmed. AI will not read this document again.'));
              ctx.refresh();
            },
            failed,
          );
        }),
        correct,
      );
      if (item.kan_leses_pa_nytt && kiStatus?.ki_enabled === true) {
        actions.append(
          pressable(t('Les på nytt med sterkere KI', 'Read again with a stronger AI'), 'btn btn-ghost btn-small', () => {
            say();
            void whileBusy(actions, () => chooseLevel(documentId), failed);
          }),
        );
      }
    }

    /** Free first when it has not been tried. A level that spends the plan is asked about before it starts. */
    async function chooseLevel(documentId: number): Promise<void> {
      const epoch = resourceEpoch;
      const read = await getAnalysisDocument(ctx.companyId, documentId);
      if (epoch !== resourceEpoch || !node.isConnected) return;
      const next = nextReading(read.niva, kiStatus);
      if (next === null) {
        say(t('Den sterkeste KI-en har alt lest dette. Se på dokumentet og rett det opp.', 'The strongest AI has already read this. Look at the document and correct it.'));
        return;
      }
      if (next === 'plan') {
        say(
          t('Gratisnivået har alt lest dette. En sterkere KI krever en KI-plan. ', 'The free level has already read this. A stronger AI needs an AI plan. '),
          linkTo('/planer/', t('Se KI-planene', 'See the AI plans')),
        );
        return;
      }
      if (next === 'free') {
        await readAgain(next);
        return;
      }
      const name = KI_LEVEL_NAMES[next];
      say(
        h('span', { own: true }, costText(next, kiStatus)),
        h(
          'span',
          { class: 'an-choices' },
          pressable(t(`Les med ${name}`, `Read with ${name}`), 'btn btn-primary btn-small', () => {
            void whileBusy(said, () => readAgain(next), failed);
          }),
          pressable(t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small', () => say()),
        ),
      );
    }

    async function readAgain(level: KiLevel): Promise<void> {
      const epoch = resourceEpoch;
      const { kjoring } = await startDocumentReading(ctx.companyId, item.bilag.map((voucher) => voucher.id), level);
      if (epoch !== resourceEpoch || !node.isConnected) return;
      if (kjoring === null) {
        say(t('Det var ingenting å lese på nytt.', 'There was nothing to read again.'));
        return;
      }
      closeActivePanel?.();
      show(actions, false);
      const name = KI_LEVEL_NAMES[level];
      const place = h('div', {});
      const bar = mountProgress(place, {
        note: [t(`${name} leser dokumentet på nytt.`, `${name} is reading the document again.`)],
      });
      bar.draw(kjoring);
      say(place);
      watching.push(
        watchReading({
          interval: DEEP_POLL_MS,
          fetchRun: () => getAnalysisRun(ctx.companyId, kjoring.id),
          onProgress: bar.draw,
          onEnd: (status, run) => {
            if (status !== 'done') {
              show(actions, true);
              say(runErrorText(status, run?.error_code ?? null, 'lesing'));
              return;
            }
            ctx.refresh();
            void readingEnded(run?.notices ?? []);
          },
        }),
      );
    }

    /** After a new reading the backend knows whether the document still needs a person. */
    async function readingEnded(notices: string[]): Promise<void> {
      if (item.dokument_id === null || !node.isConnected) return;
      try {
        const read = await getAnalysisDocument(ctx.companyId, item.dokument_id);
        if (!node.isConnected) return;
        const settledNow = read.sikkerhet === 'sikker' || read.sikkerhet === 'bekreftet';
        if (settledNow) {
          settled(t('Lest på nytt. Nå stemmer lesingen med bilaget.', 'Read again. The reading now agrees with the voucher.'));
          return;
        }
        show(actions, true);
        say(
          [...notices, t('Lest på nytt, men KI er fortsatt usikker. Se på dokumentet og rett det opp.', 'Read again, but AI is still not sure. Look at the document and correct it.')].join(' '),
        );
      } catch (error: unknown) {
        if (!node.isConnected) return;
        show(actions, true);
        failed(error);
      }
    }

    return node;
  }

  function voucherLinks(numbers: string[]): HTMLElement {
    return h(
      'p',
      { class: 'an-vouchers' },
      t('Bilag ', numbers.length === 1 ? 'Voucher ' : 'Vouchers '),
      ...numbers.flatMap((number, at) => {
        const link = linkTo(voucherHref(number, periodFrom), number);
        link.setAttribute('data-no-translate', '');
        return at === 0 ? [link] : [', ', link];
      }),
    );
  }

  return {
    load,
    setKiStatus: (status) => {
      kiStatus = status;
    },
  };
}

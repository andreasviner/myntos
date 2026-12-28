/**
 * The answer: one sentence, what has to be said beside it, and the figures.
 *
 * Without a question it is how the period went, in the backend's own
 * sentences. With one it is the sentence from `lib/analyse_sentences.ts`.
 */

import type { AnalysisAnswer, AnalysisFigures, AnalysisKeyFigures, AnalysisPeriod, Chart } from '../api';
import { NO_FILTERS, chipsOf, without, type Filters } from '../analyse_filters';
import { against, amountText, changeText, isNegative, toOre, type Figure } from '../analyse_figures';
import { endsAfterBooks, mainValues, startsBeforeBooks } from '../analyse_months';
import { choiceOf, datesOf, dayText, monthText } from '../analyse_period';
import { answerSentence, caveatsOf, hoursSentence, sideOf, yearBeforeSentence } from '../analyse_sentences';
import { el, show } from '../dom';
import { t } from '../i18n';
import { h, linkTo, pressable, type PageContext } from './build';

export interface AnswerView {
  drawOverview(figures: AnalysisFigures): void;
  drawAnswer(answer: AnalysisAnswer, filters: Filters): void;
}

export function mountAnswer(ctx: PageContext): AnswerView {
  const sentence = el('#an-sentence');
  const more = el('#an-more');
  const caveats = el('#an-caveats');
  const figures = el('#an-figures');
  const hours = el('#an-hours');
  const dates = el('#an-dates');
  const way = el('#an-way');
  const basis = el('#an-basis-list');

  function drawMore(lines: Array<string | null>): void {
    const said = lines.filter((line): line is string => line !== null);
    more.replaceChildren(...said.map((line) => h('p', { own: true }, line)));
    show(more, said.length > 0);
  }

  function marginLabel(shown: AnalysisKeyFigures): string | null {
    const rev = toOre(shown.inntekter);
    const res = toOre(shown.resultat);
    if (rev === null || res === null || rev <= 0n) return null;
    const scaled = (res * 1000n + (res >= 0n ? rev / 2n : -(rev / 2n))) / rev;
    const neg = scaled < 0n;
    const abs = neg ? -scaled : scaled;
    const whole = abs / 10n;
    const tenth = abs % 10n;
    const sign = neg && abs > 0n ? '−' : '';
    const pct =
      tenth === 0n
        ? `${sign}${whole}${t(' %', '%')}`
        : `${sign}${whole}${t(',', '.')}${tenth}${t(' %', '%')}`;
    return t(`${pct} margin`, `${pct} margin`);
  }

  function drawFigures(shown: AnalysisKeyFigures | null, period: AnalysisPeriod): void {
    show(figures, shown !== null);
    if (shown === null) return;
    const measured = against(period, ctx.today);
    const names: Record<Figure, string> = {
      inntekter: t('Inntekter', 'Revenue'),
      kostnader: t('Kostnader', 'Expenses'),
      // Tax and what the owners take out are not in it, so it is not the year's result.
      resultat: t('Resultat før skatt', 'Profit before tax'),
    };
    const margin = marginLabel(shown);
    figures.replaceChildren(
      ...(['inntekter', 'kostnader', 'resultat'] as const).map((figure) => {
        const change =
          shown.forrige === null ? null : changeText(figure, shown[figure], shown.forrige[figure], measured);
        const minus = figure === 'resultat' && isNegative(shown.resultat);
        const positive = figure === 'resultat' && !minus && (toOre(shown.resultat) ?? 0n) > 0n;
        const figClass = minus ? 'an-figure amount-out' : positive ? 'an-figure amount-in' : 'an-figure';
        return h(
          'div',
          { class: 'an-kpi-tile', data: { metric: figure } },
          h(
            'dt',
            {},
            h('span', {}, names[figure]),
            figure === 'resultat' && margin !== null ? h('span', { class: 'an-kpi-badge', own: true }, margin) : null,
          ),
          h('dd', { class: figClass, own: true }, amountText(shown[figure])),
          change === null ? null : h('dd', { class: 'an-change', own: true }, change),
        );
      }),
    );
  }

  function drawBasis(answer: AnalysisAnswer | null): void {
    const without = answer?.dekning?.uten_dokument.bilag ?? 0;
    const bank = h(
      'li',
      {},
      t('Tallene er fra regnskapet, ikke fra banken, så de kan avvike fra det som står på ', 'The figures are from the books, not the bank, so they can differ from the '),
      linkTo('/', t('oversikten', 'overview')),
      '.',
    );
    const lines = [
      t(
        'Mva dere får igjen, er ikke med. Det er heller ikke skatt.',
        'VAT you get back is not included. Neither is tax.',
      ),
      t(
        'Varer på lager og utstyr som varer i flere år, blir en kostnad først når de er brukt eller avskrevet (fordelt over årene).',
        'Goods in stock and equipment that lasts for years become a cost only when used or depreciated (spread over the years).',
      ),
      ...(without > 0
        ? [
            without === 1
              ? t('1 bilag har ikke noe dokument, så der leter vi bare i teksten på bilaget.', '1 voucher has no document, so there we only look in its text.')
              : t(
                  `${without} bilag har ikke noe dokument, så der leter vi bare i teksten på bilaget.`,
                  `${without} vouchers have no document, so there we only look in their text.`,
                ),
          ]
        : []),
    ];
    basis.replaceChildren(bank, ...lines.map((line) => h('li', {}, line)));
  }

  return {
    drawOverview: (all) => {
      const months = all.diagrammer[0];
      const [first, ...rest] = all.tekst;
      sentence.replaceChildren(first ?? '');
      drawMore([...rest, ...bookSpan(all, months)]);
      show(caveats, false);
      show(hours, false);
      show(way, false);
      drawFigures(all.nokkeltall, all.periode);
      dates.textContent = overviewDates(all);
      drawBasis(null);
    },

    drawAnswer: (answer, filters) => {
      const side = sideOf(answer);
      const text = answerSentence(answer, ctx.today);
      sentence.replaceChildren(...withStrong(text, side === null ? null : amountText(answer.nokkeltall[side])));
      drawMore([yearBeforeSentence(answer, ctx.today)]);
      drawCaveats(answer);
      const said = hoursSentence(answer.timer);
      hours.textContent = said ?? '';
      show(hours, said !== null);
      drawFigures(side === null && answer.antall_treff > 0 ? answer.nokkeltall : null, answer.periode);
      dates.textContent = spanText(answer.periode);
      drawWayOut(answer, filters);
      drawBasis(answer);
    },

  };

  function drawCaveats(answer: AnalysisAnswer): void {
    const found = caveatsOf(answer);
    caveats.replaceChildren(
      ...found.map((caveat) =>
        h(
          'li',
          { data: { kind: caveat.kind } },
          h('span', { own: true }, caveat.text),
          caveat.kind === 'ikke_lest' && answer.ki === null && ctx.canManage ? ' ' : null,
          caveat.kind === 'ikke_lest' && answer.ki === null && ctx.canManage
            ? linkTo('/organisasjon/#ki', t('Slå på KI', 'Turn on AI'))
            : null,
        ),
      ),
    );
    show(caveats, found.length > 0);
  }

  /** Nothing found: the two things most likely to help, to press. */
  function drawWayOut(answer: AnalysisAnswer, filters: Filters): void {
    show(way, answer.antall_treff === 0);
    if (answer.antall_treff > 0) return;
    const chips = chipsOf(answer.forstatt);
    const last = chips.at(-1);
    const buttons: HTMLElement[] = [];
    if (last !== undefined && chips.length > 1) {
      const button = pressable(
        t(`Let uten «${last.label}»`, `Look without "${last.label}"`),
        'btn btn-soft btn-small',
        () => ctx.go(without(filters, last)),
      );
      button.setAttribute('data-no-translate', '');
      buttons.push(button);
    }
    if (choiceOf(filters, ctx.today) === 'i-ar') {
      buttons.push(
        pressable(t('Let i de siste 12 månedene', 'Look in the last 12 months'), 'btn btn-soft btn-small', () =>
          ctx.go({ ...filters, ...datesOf('siste-12', ctx.today) }),
        ),
      );
    }
    buttons.push(
      pressable(t('Se alt i perioden', 'See everything in the period'), 'btn btn-ghost btn-small', () =>
        ctx.go({ ...NO_FILTERS, fra: filters.fra, til: filters.til, allTid: filters.allTid }),
      ),
    );
    way.replaceChildren(
      ...(filters.ord.length > 0
        ? [
            h(
              'p',
              { class: 'card-hint' },
              t(
                'Et kortere eller videre ord finner ofte mer: «papir» finner også «kopipapir».',
                'A shorter or broader word often finds more: "papir" also finds "kopipapir". The vouchers are searched for the words that are on them, which are often Norwegian.',
              ),
            ),
          ]
        : []),
      h('div', { class: 'an-choices' }, ...buttons),
    );
  }
}

/** The sentence with its amount in bold, since that is what was asked for. */
function withStrong(text: string, amount: string | null): Array<Node | string> {
  const at = amount === null ? -1 : text.indexOf(amount);
  if (amount === null || at < 0) return [text];
  return [text.slice(0, at), h('strong', {}, amount), text.slice(at + amount.length)];
}

function spanText({ fra, til }: AnalysisPeriod): string {
  return t(`${dayText(fra)} til ${dayText(til)}`, `${dayText(fra)} to ${dayText(til)}`);
}

function overviewDates({ periode, sammenligning }: AnalysisFigures): string {
  if (sammenligning === null) {
    // «+300 %» against two months of books would be right arithmetic and a wrong claim.
    return `${spanText(periode)}. ${t(
      'Regnskapet i Myntos dekker ikke hele samme periode året før, så tallene sammenlignes ikke.',
      'The books in Myntos do not cover all of the same period the year before, so the figures are not compared.',
    )}`;
  }
  return t(
    `${spanText(periode)}, sammenlignet med ${spanText(sammenligning)}`,
    `${spanText(periode)}, compared with ${spanText(sammenligning)}`,
  );
}

/** Empty months before the first and after the last voucher are not months without sales. */
function bookSpan(figures: AnalysisFigures, months: Chart | undefined): string[] {
  const said: string[] = [];
  const first = startsBeforeBooks(months?.x?.labels ?? [], mainValues(months));
  if (first !== null) {
    said.push(
      t(
        `Regnskapet i Myntos begynner i ${monthText(first)}, så månedene før står tomme.`,
        `The books in Myntos begin in ${monthText(first)}, so the months before are empty.`,
      ),
    );
  }
  if (figures.bokfort_til !== null && endsAfterBooks(figures.bokfort_til, figures.periode.til)) {
    said.push(
      t(
        `Det siste bilaget er datert ${dayText(figures.bokfort_til)}, så månedene etter står tomme til noe er ført.`,
        `The last voucher is dated ${dayText(figures.bokfort_til)}, so the months after are empty until something is posted.`,
      ),
    );
  }
  return said;
}

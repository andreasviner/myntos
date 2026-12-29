/** The lines behind a figure: where, when, how much, and why each one counted. */

import type { AnalysisAnswer, AnalysisHit } from '../api';
import { voucherHref } from '../analyse_reports';
import { isUnsure, whyText } from '../analyse_sentences';
import { el, show } from '../dom';
import { formatDecimalDisplay, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { errorText, h, linkTo, pressable } from './build';

/** Shown at first, and how many more each press gives. */
const PAGE = 20;
/** The most the API gives; more lines than this are for the voucher list. */
const MOST = 500;

export interface Lines {
  /** `folded` for the overview, where the lines are every voucher in the period. */
  draw(answer: AnalysisAnswer, folded: boolean): void;
}

export function mountLines(fetchAll: (count: number) => Promise<AnalysisHit[]>): Lines {
  const section = el<HTMLDetailsElement>('#an-lines');
  const summary = el('#an-lines-title');
  const body = el('#an-lines-body');
  const foot = el('#an-lines-foot');

  let hits: AnalysisHit[] = [];
  let total = 0;
  let shown = PAGE;
  let drawn = 0;

  function drawRows(): void {
    body.replaceChildren(...hits.slice(0, shown).map(row));
    drawFoot();
  }

  function drawFoot(problem?: string): void {
    const visible = Math.min(shown, hits.length);
    const said =
      visible < total
        ? t(`Viser ${visible} av ${formatDecimalDisplay(String(total))} linjer.`, `Showing ${visible} of ${formatDecimalDisplay(String(total))} lines.`)
        : '';
    const more =
      visible < total && visible < MOST
        ? pressable(t('Vis flere', 'Show more'), 'btn btn-ghost btn-small', (button) => void showMore(button))
        : null;
    foot.replaceChildren(
      h('span', {}, problem ?? said),
      ...(more === null ? [] : [more]),
      ...(visible === MOST && total > MOST
        ? [linkTo('/bilag/', t('Se resten blant bilagene', 'See the rest among the vouchers'))]
        : []),
    );
    show(foot, said !== '' || problem !== undefined);
  }

  async function showMore(button: HTMLButtonElement): Promise<void> {
    const next = shown + PAGE;
    if (next > hits.length && hits.length < total) {
      const ask = drawn;
      button.disabled = true;
      try {
        const fetched = await fetchAll(MOST);
        if (ask !== drawn) return;
        hits = fetched;
      } catch (error: unknown) {
        if (ask !== drawn) return;
        drawFoot(errorText(error, t('Vi fikk ikke hentet flere linjer. Prøv igjen.', 'We could not get more lines. Try again.')));
        return;
      }
    }
    const first = shown;
    shown = next;
    drawRows();
    // The button moved down with the list, so the keyboard goes on from the first new line.
    body.children[first]?.querySelector('a')?.focus();
  }

  return {
    draw: (answer, folded) => {
      drawn += 1;
      hits = answer.treff;
      total = answer.antall_treff;
      shown = PAGE;
      const count = formatDecimalDisplay(String(total));
      summary.textContent =
        total === 1 ? t('Linjen bak tallet', 'The line behind the figure') : t(`De ${count} linjene bak tallene`, `The ${count} lines behind the figures`);
      section.open = !folded;
      show(section, total > 0);
      drawRows();
    },
  };
}

function row(hit: AnalysisHit): HTMLTableRowElement {
  const cell = (name: string, ...children: Array<Node | string | null>): HTMLTableCellElement =>
    h('td', { class: `an-line-${name}`, attrs: { role: 'cell' } }, ...children);
  const why = whyText(hit);
  const quantity =
    hit.antall === null ? null : `${formatDecimalDisplay(hit.antall)}${hit.enhet === null ? '' : ` ${hit.enhet}`}`;
  const notes = [why, quantity].filter((note): note is string => note !== null && note !== '');
  return h(
    'tr',
    { attrs: { role: 'row' } },
    cell('date', h('span', { own: true }, isoDate(hit.dato))),
    cell(
      'text',
      h('span', { class: 'an-line-what', own: true }, hit.tekst),
      isUnsure(hit) ? h('span', { class: 'an-tag' }, t('Usikker lesing', 'Uncertain reading')) : null,
      notes.length === 0 ? null : h('span', { class: 'an-line-why', own: true }, notes.join(' · ')),
    ),
    cell('party', hit.motpart === null ? null : h('span', { own: true }, hit.motpart)),
    cell('voucher', voucherLink(hit)),
    cell(
      'amount',
      h('span', { own: true }, kroner(hit.belop)),
      // Only worth saying when the list holds both.
      hit.side === 'inntekter' ? h('span', { class: 'an-line-side' }, t('Inntekt', 'Revenue')) : null,
    ),
  );
}

function voucherLink(hit: AnalysisHit): HTMLAnchorElement {
  const link = linkTo(voucherHref(hit.bilagsnr, hit.dato), hit.bilagsnr);
  link.setAttribute('data-no-translate', '');
  link.setAttribute('aria-label', t(`Bilag ${hit.bilagsnr}`, `Voucher ${hit.bilagsnr}`));
  return link;
}

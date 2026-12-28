/** The bar shown wherever the page waits for KI: what it is doing, how far it has come, and what comes next. */

import { placeText, shown, waitingText, type RunProgress, type Shown } from '../analyse_progress';
import { show } from '../dom';
import { t } from '../i18n';
import { createLoaderElement } from '../mascot';
import { h } from './build';

export interface ProgressBar {
  draw(run: RunProgress): void;
  /** Everything is done: the bar is full and every part is ticked. */
  finish(): void;
}

export interface ProgressBarOptions {
  /** What the reading is good for, or that the page can be closed. */
  note?: Array<Node | string>;
  /** Mynt beside the text, where there is no other sign of life. */
  mascot?: boolean;
  /** Parts the run has, when it is known before the server has answered. Holds their place. */
  parts?: number;
  /** Levels to choose instead of waiting, for the parts of the run where it helps. */
  instead?: { levels: string; helps: (run: RunProgress) => boolean };
}

function buildTickSvg(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', 'M4.4 8.4l2.4 2.4 4.8-5.4');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.8');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

/**
 * Builds the bar inside `host`, for one run. Another run gets a bar of its own.
 * Nothing in it changes size on the way, so what is below stays where it is.
 */
export function mountProgress(host: HTMLElement, options: ProgressBarOptions = {}): ProgressBar {
  const text = h('p', { class: 'an-progress-text', own: true });
  const percent = h('p', { class: 'an-progress-percent', attrs: { 'aria-hidden': 'true' }, own: true });
  const fill = h('span', {});
  const bar = h(
    'div',
    {
      class: 'an-bar',
      attrs: { role: 'progressbar', 'aria-label': t('Framdrift', 'Progress'), 'aria-valuemin': '0', 'aria-valuemax': '100' },
      own: true,
    },
    fill,
  );
  const place = h('p', { class: 'an-progress-place', own: true });
  const list = h('ol', { class: 'an-parts', own: true });
  const usual = h('p', {}, ...(options.note ?? []));
  const wait = h('p', { own: true });
  // The longest message there can be, never seen: it holds the place for the others.
  const longest = waitingText({ grunn: 'i_bruk', foran: null }, options.instead?.levels);
  const room = h('p', { attrs: { 'aria-hidden': 'true' }, own: true }, longest);
  // Read aloud when the part changes or it has to wait, not for every document.
  const aloud = h('p', { class: 'visually-hidden', attrs: { role: 'status' }, own: true });
  const body = h(
    'div',
    { class: 'an-progress-body' },
    h('div', { class: 'an-progress-head' }, text, percent, bar, place),
    list,
    h('div', { class: 'an-progress-notes' }, usual, wait, room),
    aloud,
  );
  const box = h('div', { class: 'an-progress' }, body);
  let highest = 0;
  let last: Shown = shown(null);

  if (options.mascot === true) {
    const mark = createLoaderElement({ variant: 'mark', size: 44, shadow: false });
    mark.setAttribute('aria-hidden', 'true');
    mark.removeAttribute('role');
    mark.removeAttribute('aria-live');
    box.classList.add('an-progress-mynt');
    box.prepend(mark);
  }
  host.replaceChildren(box);

  function drawBar(share: number | null, now: string): void {
    text.textContent = now;
    bar.toggleAttribute('data-indeterminate', share === null);
    if (share === null) {
      percent.textContent = '';
      fill.style.width = '';
      bar.removeAttribute('aria-valuenow');
      bar.setAttribute('aria-valuetext', now);
      return;
    }
    // After a restart the server counts up again from what is stored. The bar waits for it.
    highest = Math.max(highest, share);
    const whole = Math.floor(highest);
    percent.textContent = `${whole}\u00a0%`;
    fill.style.width = `${Math.max(1.5, highest).toFixed(1)}%`;
    bar.setAttribute('aria-valuenow', String(whole));
    bar.setAttribute('aria-valuetext', `${whole} %, ${now}`);
  }

  function drawParts(parts: Shown['deler']): void {
    if (parts.length < 2) {
      const held = options.parts ?? 0;
      show(list, held > 1);
      list.setAttribute('aria-hidden', 'true');
      if (list.childElementCount !== held) {
        list.replaceChildren(...Array.from({ length: held }, () => h('li', {}, h('span', { class: 'skeleton' }))));
      }
      return;
    }
    show(list, true);
    list.removeAttribute('aria-hidden');
    list.replaceChildren(
      ...parts.map(({ navn, status }) => {
        const mark = h('span', { class: 'an-part-mark', attrs: { 'aria-hidden': 'true' } });
        if (status === 'ferdig') mark.append(buildTickSvg());
        const done = status === 'ferdig' ? h('span', { class: 'visually-hidden' }, t(' (ferdig)', ' (done)')) : null;
        return h(
          'li',
          { data: { part: status }, attrs: status === 'na' ? { 'aria-current': 'step' } : {} },
          mark,
          h('span', {}, navn, done),
        );
      }),
    );
  }

  function draw(next: Shown, instead: string | null = null): void {
    const { deler, venter } = next;
    const key = (parts: Shown['deler']): string => parts.map((part) => part.navn + part.status).join();
    drawBar(next.prosent, next.na);
    place.textContent = placeText(next);
    if (list.childElementCount === 0 || key(deler) !== key(last.deler)) drawParts(deler);

    const why = venter === null ? null : waitingText(venter, instead);
    wait.textContent = why;
    box.toggleAttribute('data-waiting', why !== null);
    usual.setAttribute('aria-hidden', String(why !== null));

    const at = deler.length > 1 ? deler.find((part) => part.status === 'na')?.navn : undefined;
    const say = why ?? at ?? '';
    if (aloud.textContent !== say) aloud.textContent = say;
    last = next;
  }

  draw(last);
  return {
    draw: (run) => draw(shown(run), options.instead?.helps(run) === true ? options.instead.levels : null),
    finish: () =>
      draw({
        prosent: 100,
        na: t('Ferdig', 'Done'),
        deler: last.deler.map((part) => ({ ...part, status: 'ferdig' })),
        igjen_sekunder: null,
        venter: null,
      }),
  };
}

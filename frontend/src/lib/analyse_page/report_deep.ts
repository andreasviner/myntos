/**
 * A finished «Dyp analyse» report:
 *
 * 1. Start: concise summary with a factual count of parts, charts, and
 *    follow-up suggestions.
 * 2. Middle: guided point-by-point section viewer so one insight and its live
 *    Myntos chart have room to breathe without a multi-screen text dump.
 * 3. End: complete overview list of every part (click any row to jump to it)
 *    and all «Verdt å se nærmere på» suggestions.
 */

import type { AnalysisReport, AnalysisReportSection } from '../api';
import { renderChart } from '../charts';
import { t } from '../i18n';
import { h, pressable } from './build';

const SVG_NS = 'http://www.w3.org/2000/svg';

export function deepBody(report: AnalysisReport): HTMLElement[] {
  const parts = report.avsnitt;
  const suggestions = report.forslag;
  let activeIndex = 0;

  const fullListSection = h('section', { class: 'an-full-list' });
  const stepperSection = h('section', { class: 'an-stepper' });
  const stepperCount = h('span', { class: 'an-stepper-count' });
  const stepperRail = h('div', { class: 'an-stepper-rail' });
  const stepStage = h('div', { class: 'an-step-stage' });
  const stepNav = h('div', { class: 'an-stepper-nav' });
  const indexRows = new Map<number, HTMLLIElement>();

  const chartCount = parts.filter((part) => part.diagram !== null).length;

  const summaryBits: string[] = [];
  if (parts.length > 0) {
    summaryBits.push(parts.length === 1 ? t('1 punkt', '1 point') : t(`${parts.length} punkter`, `${parts.length} points`));
  }
  if (chartCount > 0) {
    summaryBits.push(chartCount === 1 ? t('1 diagram', '1 chart') : t(`${chartCount} diagrammer`, `${chartCount} charts`));
  }
  if (suggestions.length > 0) {
    summaryBits.push(
      suggestions.length === 1 ? t('1 forslag', '1 suggestion') : t(`${suggestions.length} forslag`, `${suggestions.length} suggestions`),
    );
  }

  if (parts.length > 0) {
    if (parts.length > 1) {
      stepperSection.append(
        h(
          'div',
          { class: 'an-stepper-head' },
          h('h4', { class: 'an-report-title an-stepper-heading' }, t('Gå gjennom punkt for punkt', 'Go through point by point')),
          stepperCount,
        ),
        stepperRail,
      );
    }
    stepperSection.append(stepStage);
    if (parts.length > 1) stepperSection.append(stepNav);
    stepperSection.addEventListener('keydown', (event) => {
      if (parts.length <= 1 || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight')) return;
      const target = event.target as HTMLElement | null;
      if (target === null || target.closest('.an-stepper-rail, .an-stepper-nav') === null) return;
      event.preventDefault();
      goTo(activeIndex + (event.key === 'ArrowRight' ? 1 : -1), true);
    });
    drawStep(false);
  }

  // Full overview at the end: numbered section list + all «Verdt å se nærmere på» suggestions.
  if (parts.length > 1 || suggestions.length > 0) {
    fullListSection.append(
      h(
        'div',
        { class: 'an-full-head' },
        h('h4', { class: 'an-report-title' }, t('Full oversikt', 'Full overview')),
        h(
          'p',
          { class: 'card-hint' },
          t('Alle deler og forslag fra analysen samlet på ett sted.', 'All parts and suggestions from the analysis in one place.'),
        ),
      ),
      ...(parts.length > 1 ? [buildPartsIndex(parts)] : []),
      ...(suggestions.length > 0 ? [buildSuggestionsList(suggestions)] : []),
    );
  }

  // Print-only full copy of every section and chart so printed analyses stay complete.
  const printParts =
    parts.length <= 1
      ? null
      : h(
          'section',
          { class: 'an-print-only an-print-findings' },
          ...parts.map((part, idx) =>
            h(
              'section',
              { class: 'an-report-part' },
              h('h4', { own: true }, `${idx + 1}. ${part.tittel}`),
              h('p', { own: true }, part.tekst),
              part.diagram === null ? null : renderChart(part.diagram),
            ),
          ),
        );

  return [
    report.sammendrag === '' ? null : h('p', { class: 'an-report-lead', own: true }, report.sammendrag),
    summaryBits.length > 0 ? h('p', { class: 'an-deep-facts' }, summaryBits.join(' · ')) : null,
    parts.length > 0 ? stepperSection : null,
    printParts,
    parts.length > 1 || suggestions.length > 0 ? fullListSection : null,
  ].filter((node): node is HTMLElement => node !== null);

  function goTo(next: number, focusTitle: boolean): void {
    activeIndex = Math.max(0, Math.min(next, parts.length - 1));
    drawStep(focusTitle);
  }

  function drawStep(focusTitle: boolean): void {
    const part = parts[activeIndex];
    if (part === undefined) return;
    const total = parts.length;
    stepperCount.textContent = t(`Punkt ${activeIndex + 1} av ${total}`, `Point ${activeIndex + 1} of ${total}`);

    if (total > 1) {
      const pills = parts.map((item, idx) => {
        const button = h(
          'button',
          {
            class: 'an-step-pill',
            attrs: {
              type: 'button',
              ...(idx === activeIndex ? { 'aria-current': 'step' } : {}),
              'aria-label': t(`Punkt ${idx + 1} av ${total}: ${item.tittel}`, `Point ${idx + 1} of ${total}: ${item.tittel}`),
              title: item.tittel,
            },
          },
          String(idx + 1),
          item.diagram === null ? null : chartIconSvg(),
        );
        button.addEventListener('click', () => goTo(idx, true));
        return button;
      });
      stepperRail.replaceChildren(
        h('div', { class: 'an-step-pills', attrs: { role: 'navigation', 'aria-label': t('Velg punkt', 'Choose point') } }, ...pills),
      );
    }

    const card = h(
      'article',
      { class: 'an-step-card an-deep-card' },
      h('h5', { class: 'an-step-title', own: true, attrs: { tabindex: '-1' } }, part.tittel),
      h('p', { class: 'an-step-explain', own: true }, part.tekst),
      part.diagram === null ? null : h('div', { class: 'an-deep-chart' }, renderChart(part.diagram)),
    );
    stepStage.replaceChildren(card);

    if (total > 1) {
      const isFirst = activeIndex === 0;
      const isLast = activeIndex === total - 1;
      const prevBtn = h(
        'button',
        {
          class: 'btn btn-ghost btn-small an-step-nav-btn',
          attrs: { type: 'button', ...(isFirst ? { disabled: '' } : {}) },
        },
        arrowSvg('left'),
        h('span', {}, t('Forrige', 'Previous')),
      );
      prevBtn.addEventListener('click', () => goTo(activeIndex - 1, true));

      const nextBtn = isLast
        ? h(
            'button',
            { class: 'btn btn-soft btn-small an-step-nav-btn', attrs: { type: 'button' } },
            h('span', {}, t('Til full oversikt', 'To full overview')),
            arrowSvg('down'),
          )
        : h(
            'button',
            { class: 'btn btn-primary btn-small an-step-nav-btn', attrs: { type: 'button' } },
            h('span', {}, t('Neste punkt', 'Next point')),
            arrowSvg('right'),
          );
      nextBtn.addEventListener('click', () => {
        if (isLast) scrollToNode(fullListSection);
        else goTo(activeIndex + 1, true);
      });

      const listJump = pressable(t('Se hele oversikten under', 'See the full overview below'), 'btn-link an-quiet', () =>
        scrollToNode(fullListSection),
      );
      stepNav.replaceChildren(prevBtn, listJump, nextBtn);
    }

    for (const [idx, row] of indexRows) {
      if (idx === activeIndex) row.dataset.active = 'true';
      else delete row.dataset.active;
    }

    if (focusTitle) {
      const heading = card.querySelector<HTMLElement>('.an-step-title');
      heading?.focus({ preventScroll: true });
    }
  }

  function buildPartsIndex(items: AnalysisReportSection[]): HTMLElement {
    return h(
      'div',
      { class: 'an-index-wrap' },
      h('h5', { class: 'an-subhead' }, t(`Alle deler (${items.length})`, `All parts (${items.length})`)),
      h(
        'ol',
        { class: 'an-index-list' },
        ...items.map((part, idx) => {
          const button = h(
            'button',
            { class: 'an-index-open', attrs: { type: 'button' } },
            h('span', { class: 'an-index-num' }, String(idx + 1)),
            h('span', { class: 'an-index-copy' }, h('span', { class: 'an-index-title', own: true }, part.tittel)),
            part.diagram === null ? null : h('span', { class: 'an-tag an-tag-quiet' }, t('Diagram', 'Chart')),
          );
          button.addEventListener('click', () => {
            goTo(idx, true);
            scrollToNode(stepperSection);
          });
          const li = h('li', { class: 'an-index-row' }, button);
          indexRows.set(idx, li);
          if (idx === activeIndex) li.dataset.active = 'true';
          return li;
        }),
      ),
    );
  }
}

function buildSuggestionsList(suggestions: AnalysisReport['forslag']): HTMLElement {
  return h(
    'div',
    { class: 'an-deep-suggestions' },
    h('h5', { class: 'an-subhead' }, t('Verdt å se nærmere på', 'Worth a closer look')),
    h(
      'ul',
      { class: 'an-tasks' },
      ...suggestions.map((one) => h('li', { own: true }, h('strong', {}, one.tittel), h('p', {}, one.tekst))),
    ),
  );
}

function scrollToNode(node: HTMLElement): void {
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  node.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' });
}

function chartIconSvg(): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', 'an-inline-ico an-step-chart-ico');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '13');
  svg.setAttribute('height', '13');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', 'M3 13V9M8 13V5M13 13V7');
  svg.append(path);
  return svg;
}

function arrowSvg(direction: 'left' | 'right' | 'down'): SVGSVGElement {
  const paths: Record<typeof direction, string> = {
    left: 'M10.5 3.5L5.5 8l5 4.5',
    right: 'M5.5 3.5L10.5 8l-5 4.5',
    down: 'M3.5 5.5L8 10.5l4.5-5',
  };
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', 'an-inline-ico');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', paths[direction]);
  svg.append(path);
  return svg;
}

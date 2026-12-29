/**
 * A finished KI-revisor review:
 *
 * 1. Start: fixed legal disclaimer (D1), concise summary, a quiet factual
 *    count line, and an explicit callout for any unchecked areas (never
 *    blended into «clean»).
 * 2. Main: one unified «Punkter å se på» section with a switch between
 *    guided «Punkt for punkt» walkthrough and full «Liste» view, never both
 *    stacked on top of each other.
 * 3. Below: supporting details shown once each: folded «Trolig greit»,
 *    folded «Dere har sagt at dette er riktig», folded «Områder som ble gått
 *    gjennom», and visible «Neste steg for dere».
 */

import {
  dismissAnalysisFinding,
  undoAnalysisFindingDismissal,
  type AnalysisReport,
  type RevisorArea,
  type RevisorFinding,
  type RevisorTask,
} from '../api';
import {
  areaCountText,
  areaGroupText,
  auditorNote,
  auditorPrintNote,
  findingFixActions,
  layoutReview,
  pageLinkText,
  reviewFactsText,
  reviewOverview,
  reviewSteps,
  severityLabel,
  sharedText,
  voucherHref,
  type AreaGroups,
  type DismissedView,
  type ReviewStep,
} from '../analyse_reports';
import { show } from '../dom';
import { t } from '../i18n';
import { safeInternalPath } from '../links';
import { errorText, h, linkTo, pressable, whileBusy, type PageContext } from './build';

const SVG_NS = 'http://www.w3.org/2000/svg';

/** More vouchers than this under one finding are folded. */
const MAX_VOUCHERS = 8;

/** Above this count, the numbered step rail switches to a compact progress bar. */
const MAX_STEP_PILLS = 12;

export type ReviewViewMode = 'stepper' | 'list';

export interface ReviewViewState {
  activeIndex: number;
  activeArea: string | null;
  viewMode?: ReviewViewMode;
  statusMessage: string | null;
}

export function reviewBody(
  ctx: PageContext,
  report: AnalysisReport,
  reload: (nextState?: ReviewViewState) => Promise<void>,
  initialState?: Partial<ReviewViewState>,
): HTMLElement[] {
  const layout = layoutReview(report);
  const overview = reviewOverview(layout);
  const allSteps = reviewSteps(layout);

  const validArea =
    initialState?.activeArea != null && allSteps.some((step) => step.areaCode === initialState.activeArea)
      ? initialState.activeArea
      : null;

  let activeArea: string | null = validArea;
  let visibleSteps = filterSteps(allSteps, activeArea);
  let activeIndex = clampIndex(initialState?.activeIndex ?? 0, visibleSteps.length);
  let viewMode: ReviewViewMode = initialState?.viewMode === 'list' ? 'list' : 'stepper';
  let statusMessage: string | null = initialState?.statusMessage ?? null;

  const findingsSection = h('section', { class: 'an-stepper an-rev-findings' });
  const modeSwitch = h('div', {
    class: 'an-segments',
    attrs: { role: 'group', 'aria-label': t('Visning av punkter', 'How to view points') },
  });
  const areaFilters = h('div', { class: 'an-choices an-stepper-filters' });
  const statusToast = h('p', { class: 'an-stepper-toast', attrs: { role: 'status', hidden: '' } });
  const findingsBody = h('div', { class: 'an-rev-findings-body' });

  const factsText = reviewFactsText(overview);
  const uncheckedNote = uncheckedCallout(layout.areas.notChecked);

  if (allSteps.length === 0) {
    statusToast.textContent = statusMessage ?? '';
    show(statusToast, statusMessage !== null && statusMessage !== '');
    findingsSection.append(
      statusToast,
      h(
        'p',
        { class: 'an-rev-clean-note' },
        overview.dismissedCount > 0
          ? t(
              'Ingen åpne punkter å gå gjennom. Kontrollene fant ikke flere avvik i det de kan se.',
              'No open points to go through. The checks found no further issues in what they can see.',
            )
          : t(
              'Kontrollene fant ingen avvik i det de kan se.',
              'The checks found nothing wrong in what they can see.',
            ),
      ),
    );
  } else {
    const head = h(
      'div',
      { class: 'an-stepper-head' },
      h('h4', { class: 'an-report-title an-stepper-heading' }, t('Punkter å se på', 'Points to look at')),
      allSteps.length > 1 ? modeSwitch : null,
    );
    findingsSection.append(head);
    if (overview.bars.length > 1) findingsSection.append(areaFilters);
    findingsSection.append(statusToast, findingsBody);
    findingsSection.addEventListener('keydown', (event) => {
      if (viewMode !== 'stepper' || (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight')) return;
      const target = event.target as HTMLElement | null;
      if (target === null || target.closest('input, textarea, select') !== null) return;
      if (target.closest('.an-stepper-rail, .an-stepper-nav') === null) return;
      event.preventDefault();
      goToVisibleIndex(activeIndex + (event.key === 'ArrowRight' ? 1 : -1), true);
    });
    drawFindings(false);
  }

  const minorFold =
    layout.minor.length === 0
      ? null
      : folded(
          t(`Trolig greit (${layout.minor.length})`, `Probably fine (${layout.minor.length})`),
          'minor',
          layout.minor.map(compactFindingRow),
        );
  const dismissedFold =
    layout.dismissed.length === 0
      ? null
      : folded(
          t(
            `Dere har sagt at dette er riktig (${layout.dismissed.length})`,
            `You have said this is right (${layout.dismissed.length})`,
          ),
          'dismissed',
          layout.dismissed.map(dismissedRow),
        );
  const areasFold = buildAreasFold(layout.areas);
  const humanTasks = tasks(report.ma_gjores_av_mennesker ?? []);

  const moreItems = [minorFold, dismissedFold, areasFold, ...humanTasks].filter(
    (node): node is HTMLElement => node !== null,
  );
  const moreSection = moreItems.length === 0 ? null : h('section', { class: 'an-rev-more' }, ...moreItems);

  // Print-only full rendering of every open finding so paper copies never lose content.
  const printFindings =
    allSteps.length === 0
      ? null
      : h(
          'section',
          { class: 'an-print-only an-print-findings' },
          h('h4', { class: 'an-report-title' }, t('Alle punkter å se på', 'All points to look at')),
          ...allSteps.map((step) => printFindingCard(step)),
        );

  return [
    disclaimer(report),
    report.sammendrag === '' ? null : h('p', { class: 'an-report-lead', own: true }, report.sammendrag),
    factsText === '' ? null : h('p', { class: 'an-deep-facts' }, factsText),
    uncheckedNote,
    findingsSection,
    printFindings,
    moreSection,
    h('p', { class: 'an-print-only' }, auditorPrintNote()),
  ].filter((node): node is HTMLElement => node !== null);

  function setAreaFilter(areaCode: string | null): void {
    activeArea = areaCode;
    visibleSteps = filterSteps(allSteps, activeArea);
    activeIndex = 0;
    statusMessage = null;
    drawFindings(false);
  }

  function setViewMode(next: ReviewViewMode): void {
    if (viewMode === next) return;
    viewMode = next;
    statusMessage = null;
    drawFindings(false);
  }

  function goToVisibleIndex(next: number, focusTitle: boolean): void {
    activeIndex = clampIndex(next, visibleSteps.length);
    statusMessage = null;
    drawFindings(focusTitle);
  }

  function drawFindings(focusTitle: boolean): void {
    statusToast.textContent = statusMessage ?? '';
    show(statusToast, statusMessage !== null && statusMessage !== '');

    if (allSteps.length > 1) {
      modeSwitch.replaceChildren(
        modeButton(t('Punkt for punkt', 'Point by point'), viewMode === 'stepper', () => setViewMode('stepper')),
        modeButton(t('Liste', 'List'), viewMode === 'list', () => setViewMode('list')),
      );
    }

    if (overview.bars.length > 1) {
      areaFilters.replaceChildren(
        filterChip(t(`Alle (${allSteps.length})`, `All (${allSteps.length})`), activeArea === null, () =>
          setAreaFilter(null),
        ),
        ...overview.bars.map((bar) =>
          filterChip(`${bar.areaTitle} (${bar.totalOpen})`, activeArea === bar.areaCode, () =>
            setAreaFilter(activeArea === bar.areaCode ? null : bar.areaCode),
          ),
        ),
      );
    }

    if (viewMode === 'list') {
      const list = h(
        'ol',
        { class: 'an-rev-list' },
        ...visibleSteps.map((step, idx) =>
          h('li', { class: 'an-rev-list-item' }, buildFindingCard(step, 'list', idx + 1)),
        ),
      );
      findingsBody.replaceChildren(list);
      return;
    }

    const current = visibleSteps[activeIndex];
    if (current === undefined) return;
    const total = visibleSteps.length;
    const nodes: HTMLElement[] = [];

    if (total > 1) {
      const countLabel = h(
        'span',
        { class: 'an-stepper-count' },
        t(`Punkt ${activeIndex + 1} av ${total}`, `Point ${activeIndex + 1} of ${total}`),
      );
      const rail = h('div', { class: 'an-stepper-rail' });
      if (total <= MAX_STEP_PILLS) {
        const pills = visibleSteps.map((step, idx) => {
          const button = h(
            'button',
            {
              class: 'an-step-pill',
              data: { severity: step.finding.alvor },
              attrs: {
                type: 'button',
                ...(idx === activeIndex ? { 'aria-current': 'step' } : {}),
                'aria-label': t(
                  `Punkt ${idx + 1} av ${total}: ${step.finding.tittel}`,
                  `Point ${idx + 1} of ${total}: ${step.finding.tittel}`,
                ),
                title: step.finding.tittel,
              },
            },
            String(idx + 1),
          );
          button.addEventListener('click', () => goToVisibleIndex(idx, true));
          return button;
        });
        rail.append(
          h(
            'div',
            { class: 'an-step-pills', attrs: { role: 'navigation', 'aria-label': t('Velg punkt', 'Choose point') } },
            ...pills,
          ),
        );
      } else {
        const pct = Math.round(((activeIndex + 1) / total) * 100);
        const track = h('div', { class: 'an-step-track', attrs: { 'aria-hidden': 'true' } }, h('span', {}));
        (track.firstElementChild as HTMLElement).style.width = `${pct}%`;
        rail.append(track);
      }
      nodes.push(h('div', { class: 'an-stepper-rail-row' }, rail, countLabel));
    }

    const card = buildFindingCard(current, 'card');
    nodes.push(h('div', { class: 'an-step-stage' }, card));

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
      prevBtn.addEventListener('click', () => goToVisibleIndex(activeIndex - 1, true));

      const nextBtn = h(
        'button',
        {
          class: `btn ${isLast ? 'btn-ghost' : 'btn-primary'} btn-small an-step-nav-btn`,
          attrs: { type: 'button', ...(isLast ? { disabled: '' } : {}) },
        },
        h('span', {}, t('Neste punkt', 'Next point')),
        arrowSvg('right'),
      );
      nextBtn.addEventListener('click', () => goToVisibleIndex(activeIndex + 1, true));

      nodes.push(h('div', { class: 'an-stepper-nav' }, prevBtn, nextBtn));
    }

    findingsBody.replaceChildren(...nodes);

    if (focusTitle) {
      const heading = card.querySelector<HTMLElement>('.an-step-title');
      heading?.focus({ preventScroll: true });
    }
  }

  function buildFindingCard(step: ReviewStep, variant: 'card' | 'list', displayNumber?: number): HTMLElement {
    const { finding } = step;
    const fixActions = findingFixActions(finding, report.periode.fra);
    const said = h('p', { class: 'an-attention-said', attrs: { role: 'status' } });
    const dismissSlot = h('div', { class: 'an-step-dismiss-slot' });

    const fixLinks = fixActions.map((action, index) => {
      const cls = index === 0 ? 'btn btn-soft btn-small an-fix-link' : 'btn btn-ghost btn-small an-fix-link';
      return h('a', { class: cls, attrs: { href: action.href } }, action.label, arrowSvg('up-right'));
    });

    const fixRow = h('div', { class: 'an-choices an-step-actions' }, ...fixLinks, dismissSlot);
    if (ctx.canWrite) {
      mountDismissControl(dismissSlot, finding, said, () => ({
        activeIndex,
        activeArea,
        viewMode,
        statusMessage: t('Markert som riktig.', 'Marked as right.'),
      }));
    }

    const fixBox = h(
      'div',
      { class: 'an-step-fix' },
      finding.hva_gjore === ''
        ? null
        : h(
            'p',
            { class: 'an-step-fix-text' },
            h('strong', {}, t('Slik fikser dere det: ', 'How to fix it: ')),
            h('span', { own: true }, finding.hva_gjore),
          ),
      fixLinks.length > 0 || ctx.canWrite ? fixRow : null,
      said,
    );

    const numBadge =
      displayNumber === undefined
        ? null
        : h(
            'span',
            { class: 'an-rev-list-num', data: { severity: finding.alvor }, attrs: { 'aria-hidden': 'true' } },
            String(displayNumber),
          );

    return h(
      'article',
      {
        class: variant === 'card' ? 'an-step-card' : 'an-rev-list-card',
        data: { severity: finding.alvor },
      },
      h(
        'div',
        { class: 'an-step-meta' },
        numBadge,
        h('span', { class: 'an-step-area', own: true }, step.areaTitle),
        finding.alvor === 'viktig'
          ? h('span', { class: 'an-tag' }, severityLabel('viktig'))
          : h('span', { class: 'an-tag an-tag-quiet' }, severityLabel(finding.alvor)),
        finding.kilde === 'ki' ? h('span', { class: 'an-tag an-tag-quiet' }, t('KI-observasjon', 'AI observation')) : null,
      ),
      h('h5', { class: 'an-step-title', own: true, attrs: variant === 'card' ? { tabindex: '-1' } : {} }, finding.tittel),
      finding.forklaring === '' ? null : h('p', { class: 'an-step-explain', own: true }, finding.forklaring),
      // When a single voucher already appears as the primary fix button below, avoid repeating it right above.
      fixActions.some((action) => action.kind === 'voucher') ? null : voucherChips(finding.bilag, report.periode.fra),
      fixBox,
    );
  }

  function compactFindingRow(finding: RevisorFinding): HTMLElement {
    const said = h('p', { class: 'an-attention-said', attrs: { role: 'status' } });
    const actions = h('div', { class: 'an-choices' });
    for (const action of findingFixActions(finding, report.periode.fra)) {
      actions.append(
        h('a', { class: 'btn btn-ghost btn-small an-fix-link', attrs: { href: action.href } }, action.label, arrowSvg('up-right')),
      );
    }
    if (ctx.canWrite) {
      const dismissWrap = h('span', { class: 'an-step-dismiss-slot' });
      actions.append(dismissWrap);
      mountDismissControl(dismissWrap, finding, said, () => ({
        activeIndex,
        activeArea,
        viewMode,
        statusMessage: null,
      }));
    }

    return h(
      'article',
      { class: 'an-finding' },
      h(
        'div',
        { class: 'an-attention-head' },
        h('h6', { own: true }, finding.tittel),
        finding.kilde === 'ki' ? h('span', { class: 'an-tag an-tag-quiet' }, t('KI-observasjon', 'AI observation')) : null,
      ),
      finding.forklaring === '' ? null : h('p', { own: true }, finding.forklaring),
      finding.hva_gjore === '' ? null : h('p', { own: true }, h('strong', {}, t('Forslag: ', 'Suggestion: ')), finding.hva_gjore),
      voucherChips(finding.bilag, report.periode.fra),
      actions.childElementCount > 0 ? actions : null,
      said,
    );
  }

  function mountDismissControl(
    slot: HTMLElement,
    finding: RevisorFinding,
    said: HTMLElement,
    nextState: () => ReviewViewState,
  ): void {
    const closed = (): void => {
      slot.replaceChildren(pressable(t('Dette er riktig', 'This is right'), 'btn btn-ghost btn-small', opened));
    };
    const opened = (): void => {
      const note = h('input', {
        attrs: {
          type: 'text',
          maxlength: '400',
          'aria-label': t('Hvorfor er det riktig?', 'Why is it right?'),
          placeholder: t(
            'Hvorfor? Valgfritt, for eksempel «kvittering i perm»',
            'Why? Optional, for example "receipt in a binder"',
          ),
        },
      });
      const form = h(
        'form',
        { class: 'an-dismiss' },
        note,
        h('button', { class: 'btn btn-primary btn-small', attrs: { type: 'submit' } }, t('Lagre', 'Save')),
        pressable(t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small', closed),
      );
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        said.textContent = '';
        void whileBusy(
          form,
          async () => {
            const merknad = note.value.trim();
            await dismissAnalysisFinding(ctx.companyId, {
              kode: finding.kode,
              emne: finding.emne,
              ...(merknad === '' ? {} : { merknad }),
            });
            await reload(nextState());
          },
          (error) => {
            said.textContent = errorText(
              error,
              t('Vi fikk ikke lagret det. Prøv igjen.', 'We could not save that. Try again.'),
            );
          },
        );
      });
      slot.replaceChildren(form);
      note.focus();
    };
    closed();
  }

  function dismissedRow(item: DismissedView): HTMLElement {
    const said = h('p', { class: 'an-attention-said', attrs: { role: 'status' } });
    const undo = pressable(t('Angre', 'Undo'), 'btn btn-ghost btn-small', () => {
      void whileBusy(
        row,
        async () => {
          await undoAnalysisFindingDismissal(ctx.companyId, { kode: item.kode, emne: item.emne });
          await reload({ activeIndex, activeArea, viewMode, statusMessage: null });
        },
        (error) => {
          said.textContent = errorText(
            error,
            t('Vi fikk ikke angret. Prøv igjen.', 'We could not undo that. Try again.'),
          );
        },
      );
    });
    const row = h(
      'article',
      { class: 'an-finding' },
      h('h6', { own: true }, item.tittel),
      item.merknad === null || item.merknad === '' ? null : h('p', { own: true }, item.merknad),
      voucherChips(item.bilag, report.periode.fra),
      ctx.canWrite ? h('div', { class: 'an-choices' }, undo) : null,
      said,
    );
    return row;
  }
}

function filterSteps(steps: ReviewStep[], areaCode: string | null): ReviewStep[] {
  if (areaCode === null) return steps;
  const matched = steps.filter((step) => step.areaCode === areaCode);
  return matched.length > 0 ? matched : steps;
}

function clampIndex(index: number, length: number): number {
  if (length <= 0) return 0;
  return Math.max(0, Math.min(index, length - 1));
}

function modeButton(label: string, active: boolean, onPress: () => void): HTMLButtonElement {
  const button = h(
    'button',
    { class: 'an-segment', attrs: { type: 'button', 'aria-pressed': String(active) } },
    label,
  );
  button.addEventListener('click', onPress);
  return button;
}

function filterChip(label: string, active: boolean, onPress: () => void): HTMLButtonElement {
  const button = h(
    'button',
    { class: 'an-choice', own: true, attrs: { type: 'button', 'aria-pressed': String(active) } },
    label,
  );
  button.addEventListener('click', onPress);
  return button;
}

function disclaimer(report: AnalysisReport): HTMLElement {
  return h('p', { class: 'an-auditor-note', own: true }, report.forbehold ?? auditorNote());
}

/**
 * Unchecked areas stay explicitly visible at the start of the report so a
 * missing check is never mistaken for an area without findings.
 */
function uncheckedCallout(areas: RevisorArea[]): HTMLElement | null {
  if (areas.length === 0) return null;
  if (areas.length === 1) {
    const area = areas[0]!;
    const note = area.merknad?.trim() ?? '';
    const link = pageLink(area.lenke);
    return h(
      'div',
      { class: 'an-rev-unchecked' },
      h(
        'p',
        {},
        h(
          'strong',
          {},
          t('Ikke kontrollert', 'Not checked'),
          ' (',
          h('span', { own: true }, area.navn),
          note === '' ? ')' : '): ',
        ),
        note === '' ? null : h('span', { own: true }, note),
        link === null ? null : ' ',
        link,
      ),
    );
  }
  return h(
    'div',
    { class: 'an-rev-unchecked' },
    h(
      'p',
      { class: 'an-rev-unchecked-lead' },
      h('strong', {}, t(`Ikke kontrollert (${areas.length} områder)`, `Not checked (${areas.length} areas)`)),
    ),
    ...areas.map((area) => {
      const link = pageLink(area.lenke);
      const note = area.merknad?.trim() ?? '';
      return h(
        'p',
        {},
        h('strong', { own: true }, note === '' ? area.navn : `${area.navn}: `),
        note === '' ? null : h('span', { own: true }, note),
        link === null ? null : ' ',
        link,
      );
    }),
  );
}

/**
 * Full breakdown of all reviewed areas folded behind one `<details>` so it
 * never repeats open findings or unchecked notices on screen, while staying
 * one click away (and automatically unfolded when printing).
 */
function buildAreasFold(groups: AreaGroups): HTMLDetailsElement | null {
  const order = ['found', 'notChecked', 'clean', 'notRelevant'] as const;
  const used = order.filter((group) => groups[group].length > 0);
  if (used.length === 0) return null;
  const totalAreas = used.reduce((sum, group) => sum + groups[group].length, 0);
  const body = h(
    'div',
    { class: 'an-areas' },
    ...used.map((group) => {
      const items = groups[group];
      const groupBasis = sharedText(items.map((area) => area.grunnlag));
      const groupNote = items.some((area) => area.lenke) ? null : sharedText(items.map((area) => area.merknad));
      const list = h(
        'ul',
        {},
        ...items.map((area) => areaRow(area, { basis: groupBasis !== null, note: groupNote !== null })),
      );
      const basisLine = groupBasis === null ? null : h('p', { class: 'an-area-basis', own: true }, groupBasis);
      const noteLine = groupNote === null ? null : h('p', { class: 'an-area-basis', own: true }, groupNote);
      return h('section', { data: { group } }, h('h6', {}, areaGroupText(group, items.length)), basisLine, noteLine, list);
    }),
  );
  return h(
    'details',
    { class: 'an-fold', data: { foldId: 'areas' } },
    h('summary', {}, t(`Områder som ble gått gjennom (${totalAreas})`, `Areas reviewed (${totalAreas})`)),
    body,
  );
}

function areaRow(area: RevisorArea, once: { basis: boolean; note: boolean }): HTMLElement {
  const count = areaCountText(area);
  const said = (text: string | null | undefined): HTMLElement | null =>
    text === null || text === undefined || text === '' ? null : h('span', { class: 'an-area-note', own: true }, text);
  const note = once.note ? null : said(area.merknad);
  const page = pageLink(area.lenke);
  if (note !== null && page !== null) note.append(' ', page);
  return h(
    'li',
    {},
    h('span', { own: true }, area.navn),
    count === '' ? null : h('span', { class: 'an-area-count', own: true }, count),
    note ?? page,
    once.basis ? null : said(area.grunnlag),
  );
}

/** What KI-revisor cannot do, as next steps, with the page that helps when there is one. */
function tasks(items: Array<string | RevisorTask>): HTMLElement[] {
  if (items.length === 0) return [];
  return [
    h('h5', { class: 'an-subhead' }, t('Neste steg for dere', 'Next steps for you')),
    h(
      'ul',
      { class: 'an-tasks' },
      ...items.map((item) =>
        typeof item === 'string'
          ? h('li', { own: true }, item)
          : h('li', {}, h('span', { own: true }, item.tekst), ' ', pageLink(item.lenke)),
      ),
    ),
  ];
}

/** Only to pages of this site, whatever a report says. */
function pageLink(page: string | null | undefined): HTMLAnchorElement | null {
  const safe = safeInternalPath(page);
  if (safe === null || !/^\/[a-z]/.test(safe)) return null;
  return linkTo(safe, pageLinkText(safe));
}

function folded(title: string, foldId: string, rows: HTMLElement[]): HTMLDetailsElement {
  return h('details', { class: 'an-fold', data: { foldId } }, h('summary', {}, title), ...rows);
}

function voucherChips(numbers: string[], near: string): HTMLElement | null {
  if (numbers.length === 0) return null;
  const chips = numbers.map((number) =>
    h('a', { class: 'an-voucher-chip', attrs: { href: voucherHref(number, near) } }, h('span', { own: true }, number)),
  );
  if (numbers.length <= MAX_VOUCHERS) {
    return h(
      'div',
      { class: 'an-voucher-row' },
      h('span', { class: 'an-voucher-label' }, t('Bilag:', numbers.length === 1 ? 'Voucher:' : 'Vouchers:')),
      ...chips,
    );
  }
  return h(
    'details',
    { class: 'an-vouchers', data: { foldId: `vouchers-${numbers[0] ?? 'all'}` } },
    h('summary', {}, t(`Se de ${numbers.length} bilagene`, `See the ${numbers.length} vouchers`)),
    h('div', { class: 'an-voucher-row' }, ...chips),
  );
}

function printFindingCard(step: ReviewStep): HTMLElement {
  const { finding } = step;
  return h(
    'article',
    { class: 'an-finding' },
    h(
      'div',
      { class: 'an-attention-head' },
      h('h6', { own: true }, `${step.index + 1}. ${finding.tittel}`),
      h('span', { class: 'an-tag an-tag-quiet', own: true }, step.areaTitle),
      finding.alvor === 'viktig' ? h('span', { class: 'an-tag' }, severityLabel('viktig')) : null,
    ),
    finding.forklaring === '' ? null : h('p', { own: true }, finding.forklaring),
    finding.hva_gjore === '' ? null : h('p', { own: true }, h('strong', {}, t('Forslag: ', 'Suggestion: ')), finding.hva_gjore),
    finding.bilag.length === 0
      ? null
      : h('p', { class: 'an-vouchers', own: true }, `${t('Bilag', 'Vouchers')}: ${finding.bilag.join(', ')}`),
  );
}

function arrowSvg(direction: 'left' | 'right' | 'up-right'): SVGSVGElement {
  const paths: Record<typeof direction, string> = {
    left: 'M10.5 3.5L5.5 8l5 4.5',
    right: 'M5.5 3.5L10.5 8l-5 4.5',
    'up-right': 'M5 11L11 5M6 5h5v5',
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

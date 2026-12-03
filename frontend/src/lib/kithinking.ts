/**
 * Shared mascot loading status and collapsible thinking dropdown for KI surfaces
 * (`/ki/`, `/` front-page box, help drawer, and Kontohjelp).
 *
 * Truthfulness invariant:
 * - Shows «Leser regnskapet …» ONLY when the server reports
 *   `phase === 'leser_regnskapet'` (i.e. while actually querying the company's
 *   ledger/vouchers).
 * - Otherwise displays «Tenker …» with the animated «Kjerne» mascot mark.
 * - Clicking the summary expands a live `<details>` panel showing the active
 *   step and any streamed reasoning text (`textContent` only, never `innerHTML`).
 */

import type { KiStatusPhase } from './api';
import { show } from './dom';
import { t } from './i18n';
import { createLoaderMarkSvg } from './mascot';

const SVG_NS = 'http://www.w3.org/2000/svg';

export interface LiveThinkingOptions {
  initialPhase?: KiStatusPhase;
  loaderSize?: number;
  now?: () => number;
}

export interface FinishedThinking {
  hasThinking: boolean;
  thinking: string;
  wasOpen: boolean;
  label: string;
  readBooks: boolean;
}

export interface LiveThinkingController {
  readonly element: HTMLDetailsElement;
  setPhase(phase: KiStatusPhase): void;
  appendThinking(piece: string): void;
  finish(): FinishedThinking;
  isOpen(): boolean;
  getThinking(): string;
}

export interface SavedThinkingOptions {
  open?: boolean;
  label?: string;
}

function createThoughtIconSvg(): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 20 20');
  svg.setAttribute('width', '18');
  svg.setAttribute('height', '18');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('class', 'ki-think-static-icon');

  const spark = document.createElementNS(SVG_NS, 'path');
  spark.setAttribute(
    'd',
    'M10 2.5 11.7 7.1 16.3 8.8 11.7 10.5 10 15.1 8.3 10.5 3.7 8.8 8.3 7.1 10 2.5Z',
  );
  spark.setAttribute('stroke', 'currentColor');
  spark.setAttribute('stroke-width', '1.5');
  spark.setAttribute('stroke-linejoin', 'round');

  const dot = document.createElementNS(SVG_NS, 'circle');
  dot.setAttribute('cx', '15.2');
  dot.setAttribute('cy', '15');
  dot.setAttribute('r', '1.3');
  dot.setAttribute('fill', 'currentColor');

  svg.append(spark, dot);
  return svg;
}

function createChevronSvg(): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');

  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', 'M4.25 6.25 8 10l3.75-3.75');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.6');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');

  svg.append(path);
  return svg;
}

export function thinkingPhaseLabel(phase: KiStatusPhase): string {
  return phase === 'leser_regnskapet'
    ? t('Leser regnskapet …', 'Reading the accounts …')
    : t('Tenker …', 'Thinking …');
}

export function thinkingFinishedLabel(elapsedMs: number): string {
  const seconds = Math.round(elapsedMs / 1000);
  if (seconds >= 1) {
    return t(`Tenkte i ${seconds} s`, `Thought for ${seconds} s`);
  }
  return t('Tankeprosess', 'Thought process');
}

export function thinkingStepCopy(state: {
  phase: KiStatusPhase;
  readBooks: boolean;
  hasThinking: boolean;
  finished: boolean;
}): string | null {
  if (!state.finished) {
    if (state.phase === 'leser_regnskapet') {
      return t(
        'Henter resultatregnskap, balanse, fakturaer, frister og relevante bilag …',
        'Fetching income statement, balance sheet, invoices, deadlines, and relevant vouchers …',
      );
    }
    if (state.hasThinking) {
      return state.readBooks ? t('Leste regnskapet.', 'Read the accounts.') : null;
    }
    return state.readBooks
      ? t('Leste regnskapet. Vurderer svaret …', 'Read the accounts. Working out the answer …')
      : t('Vurderer spørsmålet …', 'Working out the answer …');
  }
  if (state.hasThinking) {
    return state.readBooks ? t('Leste regnskapet.', 'Read the accounts.') : null;
  }
  return state.readBooks
    ? t('Leste regnskapet og svarte direkte.', 'Read the accounts and answered directly.')
    : t(
        'Svarte direkte uten egen tankeprosess.',
        'Answered directly without a separate thought trace.',
      );
}

/**
 * Create a live collapsible mascot loader + thinking trace widget for an
 * in-flight KI response.
 */
export function createLiveThinkingBlock(
  options: LiveThinkingOptions = {},
): LiveThinkingController {
  const now = options.now ?? (() => Date.now());
  const startedAt = now();
  const loaderSize = options.loaderSize ?? 30;
  let phase: KiStatusPhase = options.initialPhase ?? 'tenker';
  let readBooks = phase === 'leser_regnskapet';
  let thinking = '';
  let finished = false;
  let finalLabel = t('Tankeprosess', 'Thought process');

  const details = document.createElement('details');
  details.className = 'ki-think';
  details.dataset.active = 'true';
  details.dataset.phase = phase;

  const summary = document.createElement('summary');
  summary.className = 'ki-think-summary';

  const iconSlot = document.createElement('span');
  iconSlot.className = 'ki-think-icon';
  iconSlot.setAttribute('aria-hidden', 'true');
  iconSlot.append(createLoaderMarkSvg({ size: loaderSize, shadow: false, label: '' }));

  const labelEl = document.createElement('span');
  labelEl.className = 'ki-think-label';
  labelEl.setAttribute('role', 'status');
  labelEl.setAttribute('aria-live', 'polite');

  const chevronSlot = document.createElement('span');
  chevronSlot.className = 'ki-think-chevron';
  chevronSlot.setAttribute('aria-hidden', 'true');
  chevronSlot.append(createChevronSvg());

  summary.append(iconSlot, labelEl, chevronSlot);

  const panel = document.createElement('div');
  panel.className = 'ki-think-panel';

  const stepEl = document.createElement('p');
  stepEl.className = 'ki-think-step';

  const contentEl = document.createElement('div');
  contentEl.className = 'ki-think-content';
  contentEl.hidden = true;

  panel.append(stepEl, contentEl);
  details.append(summary, panel);

  function syncActiveCopy(): void {
    details.dataset.phase = phase;
    labelEl.textContent = thinkingPhaseLabel(phase);
    const stepText = thinkingStepCopy({
      phase,
      readBooks,
      hasThinking: thinking.trim() !== '',
      finished: false,
    });
    stepEl.textContent = stepText ?? '';
    show(stepEl, stepText !== null);
  }

  syncActiveCopy();

  return {
    element: details,

    setPhase(nextPhase: KiStatusPhase): void {
      if (finished) return;
      phase = nextPhase;
      if (nextPhase === 'leser_regnskapet') {
        readBooks = true;
      }
      syncActiveCopy();
    },

    appendThinking(piece: string): void {
      if (!piece) return;
      thinking += piece;
      contentEl.textContent = thinking;
      show(contentEl, true);
      if (!finished) {
        if (phase === 'leser_regnskapet') {
          phase = 'tenker';
        }
        syncActiveCopy();
      }
      if (details.open) {
        contentEl.scrollTop = contentEl.scrollHeight;
      }
    },

    finish(): FinishedThinking {
      const trimmed = thinking.trim();
      const hasThinking = trimmed !== '';
      if (!finished) {
        finished = true;
        finalLabel = thinkingFinishedLabel(Math.max(0, now() - startedAt));
        details.dataset.active = 'false';
        details.dataset.phase = 'ferdig';
        iconSlot.replaceChildren(createThoughtIconSvg());
        labelEl.textContent = finalLabel;
        const stepText = thinkingStepCopy({
          phase,
          readBooks,
          hasThinking,
          finished: true,
        });
        if (hasThinking) {
          contentEl.textContent = trimmed;
          show(contentEl, true);
          stepEl.textContent = stepText ?? '';
          show(stepEl, stepText !== null);
        } else if (details.open) {
          stepEl.textContent = stepText ?? '';
          show(stepEl, stepText !== null);
          show(contentEl, false);
        } else {
          show(details, false);
        }
      }
      return {
        hasThinking,
        thinking: trimmed,
        wasOpen: details.open,
        label: finalLabel,
        readBooks,
      };
    },

    isOpen(): boolean {
      return details.open;
    },

    getThinking(): string {
      return thinking.trim();
    },
  };
}

/**
 * Create a collapsed (or expanded) thinking dropdown for a completed or
 * persisted assistant message. Returns `null` when `thinking` is empty.
 */
export function createSavedThinkingBlock(
  thinking: string | null | undefined,
  options: SavedThinkingOptions = {},
): HTMLDetailsElement | null {
  const trimmed = thinking?.trim() ?? '';
  if (trimmed === '') return null;

  const details = document.createElement('details');
  details.className = 'ki-think';
  details.dataset.active = 'false';
  details.dataset.phase = 'ferdig';
  if (options.open) {
    details.open = true;
  }

  const summary = document.createElement('summary');
  summary.className = 'ki-think-summary';

  const iconSlot = document.createElement('span');
  iconSlot.className = 'ki-think-icon';
  iconSlot.setAttribute('aria-hidden', 'true');
  iconSlot.append(createThoughtIconSvg());

  const labelEl = document.createElement('span');
  labelEl.className = 'ki-think-label';
  labelEl.textContent = options.label ?? t('Tankeprosess', 'Thought process');

  const chevronSlot = document.createElement('span');
  chevronSlot.className = 'ki-think-chevron';
  chevronSlot.setAttribute('aria-hidden', 'true');
  chevronSlot.append(createChevronSvg());

  summary.append(iconSlot, labelEl, chevronSlot);

  const panel = document.createElement('div');
  panel.className = 'ki-think-panel';

  const contentEl = document.createElement('div');
  contentEl.className = 'ki-think-content';
  contentEl.textContent = trimmed;

  panel.append(contentEl);
  details.append(summary, panel);
  return details;
}

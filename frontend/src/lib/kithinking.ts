/**
 * Shared mascot loading status and collapsible thinking dropdown for KI surfaces
 * (`/ki/`, `/` front-page box, help drawer, and Kontohjelp).
 *
 * Truthfulness invariant:
 * - Shows «Leser regnskapet …» ONLY when the server reports
 *   `phase === 'leser_regnskapet'` (i.e. while actually querying the company's
 *   ledger/vouchers).
 * - Shows «Leser norsk lovverk …» / «Reading Norwegian laws …» while
 *   `phase === 'leser_lovverk'` (reading statutory rules via `regelverk`).
 * - Shows «Bygger PDF …» / «Building PDF …» while `phase === 'bygger_pdf'`.
 * - During general thinking, runs `createLiveThinkingTicker` to display real
 *   streamed thought headings or rotate calm, strictly truthful status phrases
 *   every ~2 seconds alongside the animated Myntos loader mark.
 * - Clicking the summary expands a live `<details>` panel showing the active
 *   step and any streamed reasoning text (`textContent` only, never `innerHTML`).
 */

import type { AiStreamStatusEvent, InterpretStatus, KiStatusPhase } from './api';
import { show } from './dom';
import { t } from './i18n';
import { createLiveThinkingTicker } from './kithinking_ticker';
import { createLoaderMarkSvg } from './mascot';

const SVG_NS = 'http://www.w3.org/2000/svg';

export interface LiveThinkingOptions {
  initialPhase?: KiStatusPhase;
  /** `'chat'` (pill beside messages) or `'inline'` (full-width card inside form panels). */
  variant?: 'chat' | 'inline';
  /** `'chat'` uses calm fallbacks between turns; `'pipeline'` sticks strictly to real backend steps. */
  mode?: 'chat' | 'pipeline';
  /** Optional truthful opening step shown immediately before the first SSE frame arrives. */
  initialLabel?: string;
  loaderSize?: number;
  hasAttachments?: boolean;
  cadenceMs?: number;
  signal?: AbortSignal;
  now?: () => number;
}

export interface FinishedThinking {
  hasThinking: boolean;
  thinking: string;
  steps: readonly string[];
  wasOpen: boolean;
  label: string;
  readBooks: boolean;
  readLaws: boolean;
}

export interface LiveThinkingController {
  readonly element: HTMLDetailsElement;
  setPhase(phase: KiStatusPhase | string, detail?: string | null, skills?: readonly string[]): void;
  /** Feed any Myntos SSE `status` event (`chat`, `bilag`, `mottak`, `faktura`) directly. */
  pushStatus(status: AiStreamStatusEvent | InterpretStatus): void;
  /** Update the optional progress bar (e.g. multi-image OCR `step` of `total`). */
  setProgress(step?: number, total?: number): void;
  resume(phase?: KiStatusPhase | string, detail?: string | null, skills?: readonly string[]): void;
  appendThinking(piece: string): void;
  finish(): FinishedThinking;
  stop(): void;
  isOpen(): boolean;
  getThinking(): string;
  getSteps(): readonly string[];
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

export function thinkingPhaseLabel(phase: KiStatusPhase, detail?: string | null): string {
  const cleanedDetail = detail?.trim() ?? '';
  if (cleanedDetail !== '') return cleanedDetail;
  if (phase === 'leser_regnskapet') {
    return t('Leser regnskapet …', 'Reading the accounts …');
  }
  if (phase === 'leser_lovverk') {
    return t('Leser norsk lovverk …', 'Reading Norwegian laws …');
  }
  if (phase === 'bygger_pdf') {
    return t('Bygger PDF …', 'Building PDF …');
  }
  return t('Tenker …', 'Thinking …');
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
  readLaws?: boolean;
  hasThinking: boolean;
  finished: boolean;
}): string | null {
  const readLaws = state.readLaws ?? false;
  if (!state.finished) {
    if (state.phase === 'leser_regnskapet') {
      return t(
        'Henter resultatregnskap, balanse, fakturaer, frister og relevante bilag …',
        'Fetching income statement, balance sheet, invoices, deadlines, and relevant vouchers …',
      );
    }
    if (state.phase === 'leser_lovverk') {
      return t(
        'Leser relevante norske lover, satser og grenser …',
        'Reading relevant Norwegian laws, rates, and thresholds …',
      );
    }
    if (state.phase === 'bygger_pdf') {
      return t(
        'Setter sammen og genererer PDF-dokumentet …',
        'Composing and generating the PDF document …',
      );
    }
    if (state.hasThinking) {
      if (state.readBooks && readLaws) {
        return t(
          'Leste regnskapet og norsk lovverk.',
          'Read the accounts and Norwegian laws.',
        );
      }
      if (state.readBooks) {
        return t('Leste regnskapet.', 'Read the accounts.');
      }
      if (readLaws) {
        return t('Leste norsk lovverk.', 'Read Norwegian laws.');
      }
      return null;
    }
    if (state.readBooks && readLaws) {
      return t(
        'Leste regnskapet og norsk lovverk. Vurderer svaret …',
        'Read the accounts and Norwegian laws. Working out the answer …',
      );
    }
    if (state.readBooks) {
      return t('Leste regnskapet. Vurderer svaret …', 'Read the accounts. Working out the answer …');
    }
    if (readLaws) {
      return t(
        'Leste norsk lovverk. Vurderer svaret …',
        'Read Norwegian laws. Working out the answer …',
      );
    }
    return t('Vurderer spørsmålet …', 'Working out the answer …');
  }
  if (state.hasThinking) {
    if (state.readBooks && readLaws) {
      return t(
        'Leste regnskapet og norsk lovverk.',
        'Read the accounts and Norwegian laws.',
      );
    }
    if (state.readBooks) {
      return t('Leste regnskapet.', 'Read the accounts.');
    }
    if (readLaws) {
      return t('Leste norsk lovverk.', 'Read Norwegian laws.');
    }
    return null;
  }
  if (state.readBooks && readLaws) {
    return t(
      'Leste regnskapet og norsk lovverk, og svarte direkte.',
      'Read the accounts and Norwegian laws, and answered directly.',
    );
  }
  if (state.readBooks) {
    return t('Leste regnskapet og svarte direkte.', 'Read the accounts and answered directly.');
  }
  if (readLaws) {
    return t('Leste norsk lovverk og svarte direkte.', 'Read Norwegian laws and answered directly.');
  }
  return t(
    'Svarte direkte uten egen tankeprosess.',
    'Answered directly without a separate thought trace.',
  );
}

function setAnimatedLabel(node: HTMLElement, text: string): void {
  if (node.textContent === text) return;
  const hadText = (node.textContent ?? '') !== '';
  node.textContent = text;
  if (!hadText) return;
  node.classList.remove('is-updating');
  // Force a style flush so consecutive 2-second status updates replay the calm reveal.
  void node.offsetWidth;
  node.classList.add('is-updating');
}

function normalizePhase(raw: string | undefined): KiStatusPhase {
  if (raw === 'leser_regnskapet' || raw === 'leser_lovverk' || raw === 'bygger_pdf') {
    return raw;
  }
  return 'tenker';
}

function createStepCheckSvg(): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '13');
  svg.setAttribute('height', '13');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('class', 'ki-think-step-ico');
  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', 'M3.5 8.3 6.5 11.2 12.5 5');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.6');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

/**
 * Create a live collapsible mascot loader + thinking trace widget for ANY
 * in-flight KI response (chat, Mottatt, Kontantstrøm, Faktura, or Bank).
 */
export function createLiveThinkingBlock(
  options: LiveThinkingOptions = {},
): LiveThinkingController {
  const now = options.now ?? (() => Date.now());
  const startedAt = now();
  const variant = options.variant ?? 'chat';
  const loaderSize = options.loaderSize ?? (variant === 'inline' ? 26 : 30);
  let phase: KiStatusPhase = options.initialPhase ?? 'tenker';
  let activeDetail: string | null = options.initialLabel?.trim() || null;
  let readBooks = phase === 'leser_regnskapet';
  let readLaws = phase === 'leser_lovverk';
  let thinking = '';
  let finished = false;
  let hasBeenConnected = false;
  let finalLabel = t('Tankeprosess', 'Thought process');
  let latestSteps: readonly string[] = [];

  const details = document.createElement('details');
  details.className = variant === 'inline' ? 'ki-think ki-think-inline' : 'ki-think';
  details.dataset.active = 'true';
  details.dataset.phase = phase;

  const summary = document.createElement('summary');
  summary.className = 'ki-think-summary';

  const iconSlot = document.createElement('span');
  iconSlot.className = 'ki-think-icon';
  iconSlot.setAttribute('aria-hidden', 'true');
  iconSlot.append(createLoaderMarkSvg({ size: loaderSize, shadow: false, label: '' }));

  const labelWrap = document.createElement('span');
  labelWrap.className = 'ki-think-label-wrap';

  const labelEl = document.createElement('span');
  labelEl.className = 'ki-think-label';
  // Keep automatic 2-second ticker updates quiet for screen readers so they do
  // not interrupt every two seconds while the surrounding answer region stays polite.
  labelEl.setAttribute('aria-live', 'off');
  labelWrap.append(labelEl);

  let progressBar: HTMLDivElement | null = null;
  let progressFill: HTMLDivElement | null = null;
  if (variant === 'inline') {
    progressBar = document.createElement('div');
    progressBar.className = 'myntos-loader-bar ki-think-progress';
    progressBar.setAttribute('aria-hidden', 'true');
    progressFill = document.createElement('div');
    progressFill.className = 'myntos-loader-bar-fill';
    progressBar.append(progressFill);
    labelWrap.append(progressBar);
  }

  const chevronSlot = document.createElement('span');
  chevronSlot.className = 'ki-think-chevron';
  chevronSlot.setAttribute('aria-hidden', 'true');
  chevronSlot.append(createChevronSvg());

  summary.append(iconSlot, labelWrap, chevronSlot);

  const panel = document.createElement('div');
  panel.className = 'ki-think-panel';

  const stepsList = document.createElement('ul');
  stepsList.className = 'ki-think-steps';
  stepsList.hidden = true;

  const stepEl = document.createElement('p');
  stepEl.className = 'ki-think-step';

  const contentEl = document.createElement('div');
  contentEl.className = 'ki-think-content';
  contentEl.hidden = true;

  panel.append(stepsList, stepEl, contentEl);
  details.append(summary, panel);

  function renderStepsTimeline(steps: readonly string[]): void {
    latestSteps = steps;
    stepsList.replaceChildren();
    if (steps.length === 0) {
      show(stepsList, false);
      return;
    }
    for (let i = 0; i < steps.length; i++) {
      const li = document.createElement('li');
      const isCurrent = !finished && i === steps.length - 1;
      li.className = isCurrent ? 'ki-think-step-item is-current' : 'ki-think-step-item is-done';
      if (isCurrent) {
        const dot = document.createElement('span');
        dot.className = 'ki-think-step-dot';
        dot.setAttribute('aria-hidden', 'true');
        li.append(dot);
      } else {
        li.append(createStepCheckSvg());
      }
      const txt = document.createElement('span');
      txt.textContent = steps[i]!;
      li.append(txt);
      stepsList.append(li);
    }
    show(stepsList, true);
  }

  const ticker = createLiveThinkingTicker({
    hasAttachments: options.hasAttachments,
    mode: options.mode ?? (variant === 'inline' ? 'pipeline' : 'chat'),
    initialLabel: options.initialLabel,
    cadenceMs: options.cadenceMs,
    now,
    isAlive: () => {
      if (details.isConnected) hasBeenConnected = true;
      return !hasBeenConnected || details.isConnected;
    },
    onLabelChange: (label) => {
      if (!finished) {
        setAnimatedLabel(labelEl, label);
      }
    },
    onStepsChange: (steps) => {
      renderStepsTimeline(steps);
    },
  });

  let abortBound = false;
  const onAbort = (): void => {
    abortBound = false;
    ticker.stop();
  };
  const bindAbort = (): void => {
    if (!options.signal || abortBound) return;
    if (options.signal.aborted) {
      ticker.stop();
      return;
    }
    options.signal.addEventListener('abort', onAbort, { once: true });
    abortBound = true;
  };
  const unbindAbort = (): void => {
    if (!options.signal || !abortBound) return;
    options.signal.removeEventListener('abort', onAbort);
    abortBound = false;
  };
  bindAbort();

  function syncActiveStepCopy(): void {
    details.dataset.phase = phase;
    if (latestSteps.length > 0) {
      show(stepEl, false);
      return;
    }
    const defaultLabel = thinkingPhaseLabel(phase);
    const hasCustomDetail = activeDetail !== null && activeDetail !== defaultLabel;
    const stepText = hasCustomDetail
      ? activeDetail
      : thinkingStepCopy({
          phase,
          readBooks,
          readLaws,
          hasThinking: thinking.trim() !== '',
          finished: false,
        });
    stepEl.textContent = stepText ?? '';
    show(stepEl, stepText !== null);
  }

  function applyPhase(
    rawPhase: KiStatusPhase | string,
    detail?: string | null,
    skills?: readonly string[],
  ): void {
    if (finished) return;
    const nextPhase = normalizePhase(rawPhase);
    phase = nextPhase;
    activeDetail = detail?.trim() ? detail.trim() : null;
    if (nextPhase === 'leser_regnskapet') {
      readBooks = true;
    } else if (nextPhase === 'leser_lovverk') {
      readLaws = true;
    }
    ticker.handlePhase(nextPhase, activeDetail, skills);
    syncActiveStepCopy();
  }

  function updateProgress(step?: number, total?: number): void {
    if (!progressBar || !progressFill) return;
    if (typeof step === 'number' && typeof total === 'number' && total > 0) {
      const pct = Math.max(8, Math.min(100, Math.round((step / total) * 100)));
      progressBar.classList.add('is-determinate');
      progressFill.style.width = `${pct}%`;
    } else {
      progressBar.classList.remove('is-determinate');
      progressFill.style.width = '';
    }
  }

  if (options.signal?.aborted) {
    labelEl.textContent = thinkingPhaseLabel(phase, activeDetail);
  } else if (phase === 'tenker') {
    ticker.start();
  } else {
    ticker.handlePhase(phase);
  }
  syncActiveStepCopy();

  return {
    element: details,

    setPhase(
      nextPhase: KiStatusPhase | string,
      detail?: string | null,
      skills?: readonly string[],
    ): void {
      applyPhase(nextPhase, detail, skills);
    },

    pushStatus(status: AiStreamStatusEvent | InterpretStatus): void {
      if (finished) return;
      const detail =
        ('detalj' in status && typeof status.detalj === 'string' && status.detalj.trim()) ||
        ('melding' in status && typeof status.melding === 'string' && status.melding.trim()) ||
        null;
      const skills = 'ferdigheter' in status ? status.ferdigheter : undefined;
      const mappedPhase =
        'leser_regnskapet' in status && status.leser_regnskapet
          ? 'leser_regnskapet'
          : normalizePhase(status.fase);
      applyPhase(mappedPhase, detail, skills);
      if (typeof status.steg === 'number' && typeof status.totalt === 'number') {
        updateProgress(status.steg, status.totalt);
      }
    },

    setProgress(step?: number, total?: number): void {
      updateProgress(step, total);
    },

    resume(
      rawPhase: KiStatusPhase | string = 'tenker',
      detail?: string | null,
      skills?: readonly string[],
    ): void {
      if (options.signal?.aborted) return;
      if (finished) {
        finished = false;
        details.dataset.active = 'true';
        iconSlot.replaceChildren(createLoaderMarkSvg({ size: loaderSize, shadow: false, label: '' }));
        if (progressBar) show(progressBar, true);
        show(details, true);
      }
      bindAbort();
      const nextPhase = normalizePhase(rawPhase);
      phase = nextPhase;
      activeDetail = detail?.trim() ? detail.trim() : null;
      if (nextPhase === 'leser_regnskapet') {
        readBooks = true;
      } else if (nextPhase === 'leser_lovverk') {
        readLaws = true;
      }
      ticker.resume(nextPhase, activeDetail, skills);
      renderStepsTimeline(ticker.steps);
      syncActiveStepCopy();
    },

    appendThinking(piece: string): void {
      if (!piece) return;
      thinking += piece;
      contentEl.textContent = thinking;
      show(contentEl, true);
      if (!finished) {
        if (
          phase !== 'bygger_pdf' &&
          phase !== 'leser_lovverk' &&
          (phase === 'leser_regnskapet' || activeDetail !== null)
        ) {
          phase = 'tenker';
          activeDetail = null;
        }
        ticker.pushThinking(thinking);
        syncActiveStepCopy();
      }
      if (details.open) {
        contentEl.scrollTop = contentEl.scrollHeight;
      }
    },

    finish(): FinishedThinking {
      const trimmed = thinking.trim();
      const hasThinking = trimmed !== '';
      const steps = ticker.steps;
      ticker.stop();
      unbindAbort();
      if (!finished) {
        finished = true;
        finalLabel = thinkingFinishedLabel(Math.max(0, now() - startedAt));
        details.dataset.active = 'false';
        details.dataset.phase = 'ferdig';
        iconSlot.replaceChildren(createThoughtIconSvg());
        if (progressBar) show(progressBar, false);
        labelEl.classList.remove('is-updating');
        labelEl.textContent = finalLabel;
        renderStepsTimeline(steps);
        const stepText =
          steps.length > 0
            ? null
            : thinkingStepCopy({
                phase,
                readBooks,
                readLaws,
                hasThinking,
                finished: true,
              });
        if (hasThinking) {
          contentEl.textContent = trimmed;
          show(contentEl, true);
          stepEl.textContent = stepText ?? '';
          show(stepEl, stepText !== null);
        } else if (steps.length > 0) {
          show(stepEl, false);
          show(contentEl, false);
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
        steps,
        wasOpen: details.open,
        label: finalLabel,
        readBooks,
        readLaws,
      };
    },

    stop(): void {
      ticker.stop();
      unbindAbort();
    },

    isOpen(): boolean {
      return details.open;
    },

    getThinking(): string {
      return thinking.trim();
    },

    getSteps(): readonly string[] {
      return ticker.steps;
    },
  };
}

/**
 * Mount the shared inline live thinking widget into any form slot
 * (`/innkommende/`, `/kontantstrom/`, `/bank/`, `/faktura/`, `/tilbud/`).
 *
 * Uses `'pipeline'` mode by default so every real backend step (PDF reading,
 * Norges Bank FX, PSD2 bank lookup, § 5-1-1 checks, Brønnøysund lookup) stays
 * visible for 2 seconds and upgrades cleanly to live Smart/Ultra thoughts
 * without rotating fake filler copy.
 */
export function mountInlineThinking(
  slot: HTMLElement,
  options: Omit<LiveThinkingOptions, 'variant'> = {},
): LiveThinkingController {
  const ctrl = createLiveThinkingBlock({
    ...options,
    variant: 'inline',
    mode: options.mode ?? 'pipeline',
  });
  slot.replaceChildren(ctrl.element);
  show(slot, true);
  return ctrl;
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

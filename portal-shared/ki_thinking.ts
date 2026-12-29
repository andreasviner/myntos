/**
 * Shared collapsible live thinking indicator for employee KI chat across
 * `ansatt.myntos.no` and `timelister.myntos.no`.
 *
 * Holds each real backend step for at least 2 seconds so rapid server steps
 * remain legible, streams Smart/Ultra thought headings live, and settles
 * immediately with zero added latency when the answer starts streaming.
 */

import type { PortalTranslate } from './api_core';

const STEP_DWELL_MS = 2000;
const SVG_NS = 'http://www.w3.org/2000/svg';

export interface EmployeeThinkingBlock {
  element: HTMLDetailsElement;
  pushStatus: (label: string | null | undefined) => void;
  appendThinking: (piece: string) => void;
  finish: () => { hasContent: boolean };
  stop: () => void;
}

function formatEllipsis(raw: string): string {
  const cleaned = raw.replace(/\s+/g, ' ').trim().replace(/[.!?…]+$/, '').trim();
  return cleaned ? `${cleaned} …` : '';
}

function extractHeadings(raw: string): string[] {
  const found: string[] = [];
  const boldRe = /\*\*([^*\n]{4,96})\*\*/g;
  let m: RegExpExecArray | null = boldRe.exec(raw);
  while (m !== null) {
    const label = formatEllipsis(m[1] ?? '');
    if (label && !found.includes(label)) found.push(label);
    m = boldRe.exec(raw);
  }
  return found;
}

function makeCheckSvg(): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '13');
  svg.setAttribute('height', '13');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', 'M3.5 8.4l2.8 2.8 6.2-6.4');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.8');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.appendChild(path);
  return svg;
}

export function createEmployeeThinkingBlock(
  t: PortalTranslate,
  initialLabel?: string,
): EmployeeThinkingBlock {
  const startedAt = Date.now();
  const details = document.createElement('details');
  details.className = 'emp-ki-think';
  details.dataset.active = 'true';

  const summary = document.createElement('summary');
  summary.className = 'emp-ki-think-summary';

  const dot = document.createElement('span');
  dot.className = 'emp-ki-think-dot';
  dot.setAttribute('aria-hidden', 'true');

  const labelEl = document.createElement('span');
  labelEl.className = 'emp-ki-think-label';
  const defaultLabel = formatEllipsis(initialLabel ?? t('Tenker', 'Thinking'));
  labelEl.textContent = defaultLabel;

  const chev = document.createElement('span');
  chev.className = 'emp-ki-think-chev';
  chev.setAttribute('aria-hidden', 'true');
  chev.textContent = '▾';

  summary.append(dot, labelEl, chev);

  const panel = document.createElement('div');
  panel.className = 'emp-ki-think-panel';

  const stepsList = document.createElement('ul');
  stepsList.className = 'emp-ki-think-steps';
  stepsList.hidden = true;

  const traceEl = document.createElement('div');
  traceEl.className = 'emp-ki-think-trace';
  traceEl.hidden = true;

  panel.append(stepsList, traceEl);
  details.append(summary, panel);

  const steps: string[] = [];
  const queue: string[] = [];
  let finished = false;
  let thinkingRaw = '';
  let lastShownAt = 0;
  let seenHeadings = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const renderSteps = () => {
    stepsList.replaceChildren();
    if (steps.length === 0) {
      stepsList.hidden = true;
      return;
    }
    stepsList.hidden = false;
    steps.forEach((step, idx) => {
      const li = document.createElement('li');
      li.className = 'emp-ki-think-step';
      const isCurrent = !finished && idx === steps.length - 1;
      if (isCurrent) {
        const activeDot = document.createElement('span');
        activeDot.className = 'emp-ki-think-dot';
        activeDot.setAttribute('aria-hidden', 'true');
        li.appendChild(activeDot);
      } else {
        li.appendChild(makeCheckSvg());
      }
      const txt = document.createElement('span');
      txt.textContent = step.replace(/\s*…$/, '');
      li.appendChild(txt);
      stepsList.appendChild(li);
    });
  };

  const showStep = (label: string) => {
    labelEl.textContent = label;
    lastShownAt = Date.now();
    if (steps[steps.length - 1] !== label) {
      steps.push(label);
      renderSteps();
    }
  };

  const stopTimer = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const scheduleDrain = () => {
    if (finished || queue.length === 0 || timer !== null) return;
    const waitMs = Math.max(0, STEP_DWELL_MS - (Date.now() - lastShownAt));
    timer = setTimeout(() => {
      timer = null;
      if (finished || queue.length === 0) return;
      const next = queue.shift();
      if (next) showStep(next);
      scheduleDrain();
    }, waitMs);
  };

  return {
    element: details,
    pushStatus(raw) {
      if (finished || !raw) return;
      const formatted = formatEllipsis(raw);
      if (!formatted) return;
      if (lastShownAt === 0) {
        showStep(formatted);
        return;
      }
      if (steps[steps.length - 1] === formatted || queue[queue.length - 1] === formatted) return;
      if (Date.now() - lastShownAt >= STEP_DWELL_MS && queue.length === 0) {
        showStep(formatted);
      } else {
        queue.push(formatted);
        scheduleDrain();
      }
    },
    appendThinking(piece) {
      if (finished || !piece) return;
      thinkingRaw += piece;
      traceEl.textContent = thinkingRaw.trim();
      traceEl.hidden = traceEl.textContent.length === 0;
      const headings = extractHeadings(thinkingRaw);
      while (seenHeadings < headings.length) {
        const heading = headings[seenHeadings++];
        if (heading) this.pushStatus(heading);
      }
    },
    finish() {
      if (finished) return { hasContent: thinkingRaw.trim().length > 0 || steps.length > 0 };
      finished = true;
      stopTimer();
      while (queue.length > 0) {
        const rem = queue.shift();
        if (rem && steps[steps.length - 1] !== rem) steps.push(rem);
      }
      details.dataset.active = 'false';
      const elapsedSec = Math.round((Date.now() - startedAt) / 1000);
      labelEl.textContent =
        elapsedSec >= 1
          ? t(`Tenkte i ${elapsedSec} s`, `Thought for ${elapsedSec} s`)
          : t('Tankeprosess', 'Thought process');
      renderSteps();
      return { hasContent: thinkingRaw.trim().length > 0 || steps.length > 0 };
    },
    stop() {
      finished = true;
      stopTimer();
    },
  };
}

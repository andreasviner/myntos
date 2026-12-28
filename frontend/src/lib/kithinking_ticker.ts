/**
 * Dynamic 2-second live status & thought-heading ticker for Myntos KI surfaces.
 *
 * Truthfulness invariant:
 * - Always displays real backend skill/phase updates (`leser_regnskapet`,
 *   `leser_lovverk`, `bygger_pdf`, or explicit backend `detail` strings) as
 *   soon as they arrive.
 * - Extracts genuine live thought headings from streamed reasoning traces
 *   (`**Heading**`, `### Heading`, or complete opening sentences) and paces
 *   them cleanly on a ~2-second cadence so rapid headings stay legible.
 * - Cycles through calm, strictly truthful bilingual fallback phrases every
 *   2 seconds while waiting for the first thought, between skill rounds, or
 *   during non-streaming form-prefill calls. Never claims to read books, laws,
 *   or mail unless the backend actually reported doing so.
 */

import type { KiStatusPhase } from './api';
import { t } from './i18n';

export type ThinkingContextGroup = 'books' | 'law' | 'mail' | 'document' | null;

export const DEFAULT_THINKING_CADENCE_MS = 2000;
const MIN_THOUGHT_SWITCH_MS = 350;
const STALE_THOUGHT_ADVANCE_TICKS = 2; // ~4 s on a quiet heading before advancing
const MAX_LABEL_CHARS = 58;

const BOOKS_SKILLS = new Set([
  'regnskap',
  'sok',
  'bilag',
  'frister',
  'selskap',
  'diagrammer',
  'vedlegg',
  'api_les',
  'finn_endepunkt',
  'psd2',
  'mottak',
  'finn_mottaker',
]);
const LAW_SKILLS = new Set(['regelverk', 'kontohjelp', 'hjelp']);
const MAIL_SKILLS = new Set(['epost']);
const DOCUMENT_SKILLS = new Set(['pdf', 'fast_faktura', 'tilbud', 'faktura', 'handlinger', 'valuta']);

// Reject internal markup/tool tokens so implementation syntax never leaks into the UI.
const INTERNAL_PLUMBING_RE =
  /```|<\/?[a-z_]+(?:\s|>|$)|\b(?:myntos-action|myntos-pdf|skill_resultat|tilgjengelige_diagrammer|aktiv_side|vedlegg)\b|\b[a-z]{2,}_[a-z]{2,}\b|https?:\/\/|[{}[\]]/i;

const GENERIC_THINKING_TEXT_RE = /^(?:tenker|thinking|analyserer|analyzing|analysing)\s*(?:\.\.\.|…)?$/i;

function initialFallbacks(hasAttachments: boolean): readonly string[] {
  if (hasAttachments) {
    return [
      t('Leser vedlegget …', 'Reading the attachment …'),
      t('Går gjennom opplysningene …', 'Reviewing the information …'),
      t('Vurderer hva som trengs …', 'Checking what is needed …'),
      t('Forbereder svaret …', 'Preparing the response …'),
      t('Finpusser svaret …', 'Refining the response …'),
    ];
  }
  return [
    t('Forstår forespørselen …', 'Understanding your request …'),
    t('Vurderer fremgangsmåte …', 'Planning the approach …'),
    t('Går gjennom detaljene …', 'Reviewing the details …'),
    t('Forbereder svaret …', 'Preparing the response …'),
    t('Finpusser svaret …', 'Refining the response …'),
  ];
}

function groupFallbacks(group: Exclude<ThinkingContextGroup, null>): readonly string[] {
  switch (group) {
    case 'books':
      return [
        t('Analyserer tallene …', 'Analysing the figures …'),
        t('Går gjennom hovedpostene …', 'Reviewing the key entries …'),
        t('Dobbeltsjekker detaljene …', 'Double-checking the details …'),
        t('Strukturerer svaret …', 'Structuring the answer …'),
      ];
    case 'law':
      return [
        t('Vurderer lovreglene …', 'Reviewing the rules …'),
        t('Sjekker relevante vilkår …', 'Checking relevant conditions …'),
        t('Knytter reglene til spørsmålet …', 'Applying the rules to your question …'),
        t('Strukturerer svaret …', 'Structuring the answer …'),
      ];
    case 'mail':
      return [
        t('Går gjennom e-posttreffene …', 'Reviewing matching emails …'),
        t('Trekker ut relevante detaljer …', 'Extracting relevant details …'),
        t('Strukturerer svaret …', 'Structuring the answer …'),
      ];
    case 'document':
      return [
        t('Kontrollerer opplysningene …', 'Checking the details …'),
        t('Klargjør oppsettet …', 'Preparing the setup …'),
        t('Ferdigstiller …', 'Finishing up …'),
      ];
  }
}

/** Ensure a live progress label ends cleanly with Myntos's spaced ellipsis (` …`). */
export function ensureSpacedEllipsis(raw: string): string {
  const cleaned = raw.replace(/\s+/g, ' ').trim();
  if (cleaned === '') return '';
  const base = cleaned.replace(/[\s.:;…!?]+$/, '').trim();
  if (base === '') return '';
  return `${base} …`;
}

/** Normalize and validate one extracted thought heading/clause for the status header. */
export function cleanThoughtLabel(raw: string): string | null {
  let text = raw
    .replace(/\r/g, ' ')
    .replace(/\n+/g, ' ')
    .replace(/^\s*#{1,6}\s+/, '')
    .replace(/^\s*(?:[-*•]+|\d+[.)])\s+/, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\*([^*]+)\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/^["'«»„“]+|["'«»„“]+$/g, '')
    .replace(/\s+/g, ' ')
    .trim();

  if (text.length < 4) return null;
  if (INTERNAL_PLUMBING_RE.test(text)) return null;
  if (GENERIC_THINKING_TEXT_RE.test(text)) return null;

  text = text.replace(/[\s.:;…!?]+$/, '').trim();
  if (text.length < 4) return null;
  if (!/[a-zA-ZæøåÆØÅ]{3}/.test(text)) return null;

  if (text.length > MAX_LABEL_CHARS) {
    const slice = text.slice(0, MAX_LABEL_CHARS);
    const lastSpace = slice.lastIndexOf(' ');
    text = (lastSpace >= 20 ? slice.slice(0, lastSpace) : slice).replace(/[\s,;:\-–]+$/, '').trim();
  }

  if (text.length < 4) return null;
  return `${text} …`;
}

/**
 * Extract ordered, unique live thought labels from a streamed reasoning trace.
 *
 * Prefers explicit bold or markdown headings (`**Heading**`, `### Heading`)
 * and falls back to complete opening sentences only when no explicit headings
 * have appeared yet. Never emits unfinished half-streamed headings.
 */
export function extractThoughtHeadings(rawThinking: string): string[] {
  if (!rawThinking || rawThinking.trim() === '') return [];
  const normalized = rawThinking.replace(/\r\n/g, '\n');

  const explicit: string[] = [];
  const seen = new Set<string>();
  const pushUnique = (target: string[], candidate: string | null): void => {
    if (!candidate) return;
    const key = candidate.toLocaleLowerCase('nb-NO');
    if (seen.has(key)) return;
    seen.add(key);
    target.push(candidate);
  };

  const boldHeadingRe =
    /(?:^|\n)[ \t]*(?:[-*•]\s+|\d+\.\s+)?\*\*([^*\n]{4,120})\*\*(?:[ \t]*[:–-]?[ \t]*(?:\n|$|(?=[A-ZÆØÅ0-9])))/g;
  let match: RegExpExecArray | null;
  while ((match = boldHeadingRe.exec(normalized)) !== null) {
    pushUnique(explicit, cleanThoughtLabel(match[1]));
  }

  const mdHeadingRe = /(?:^|\n)[ \t]*#{1,4}[ \t]+([^\n]{4,120})\n/g;
  while ((match = mdHeadingRe.exec(normalized)) !== null) {
    pushUnique(explicit, cleanThoughtLabel(match[1]));
  }

  if (explicit.length > 0) {
    return explicit;
  }

  const plain: string[] = [];
  const paragraphs = normalized.split(/\n{2,}/);
  for (let idx = 0; idx < paragraphs.length; idx++) {
    const para = paragraphs[idx].trim();
    if (para === '') continue;
    if (idx === paragraphs.length - 1 && para.startsWith('**') && !para.includes('**', 2)) {
      continue;
    }
    const sentenceMatch = /^([^.!?\n]{6,120})[.!?](?:\s|$)/.exec(para);
    if (sentenceMatch) {
      pushUnique(plain, cleanThoughtLabel(sentenceMatch[1]));
    } else if (idx < paragraphs.length - 1) {
      const firstLine = para.split('\n')[0];
      pushUnique(plain, cleanThoughtLabel(firstLine));
    }
  }
  return plain;
}

/** Classify backend phase, detail, and optional skill names into a truthful context group. */
export function inferThinkingContextGroup(
  phase: KiStatusPhase,
  detail?: string | null,
  skills?: readonly string[],
): ThinkingContextGroup {
  if (skills) {
    for (const sk of skills) {
      if (LAW_SKILLS.has(sk)) return 'law';
      if (MAIL_SKILLS.has(sk)) return 'mail';
      if (DOCUMENT_SKILLS.has(sk)) return 'document';
      if (BOOKS_SKILLS.has(sk)) return 'books';
    }
  }
  if (phase === 'leser_regnskapet') return 'books';
  if (phase === 'leser_lovverk') return 'law';
  if (phase === 'bygger_pdf') return 'document';
  const cleaned = detail?.trim().toLocaleLowerCase('nb-NO') ?? '';
  if (cleaned === '') return null;
  if (/\b(?:e-?post|mail)\b/.test(cleaned)) return 'mail';
  if (/\b(?:lovverk|regelverk|myntos-hjelp|myntos help|kontohjelp)\b/.test(cleaned)) return 'law';
  if (/\b(?:pdf|faktura|tilbud|ordrebekreftelse|invoice|quote|order confirmation)\b/.test(cleaned)) {
    return 'document';
  }
  return null;
}

/**
 * Return `true` when a backend status update is only a generic thinking phase
 * (no concrete skill or detail), so it must not reset the 2-second live ticker
 * back to a static «Tenker …» label.
 */
export function isGenericThinkingPhase(
  phase: KiStatusPhase,
  detail?: string | null,
  skills?: readonly string[],
): boolean {
  if (phase !== 'tenker') return false;
  if (skills && skills.length > 0) return false;
  const cleaned = detail?.trim() ?? '';
  return cleaned === '' || GENERIC_THINKING_TEXT_RE.test(cleaned);
}

export interface LiveThinkingTickerOptions {
  hasAttachments?: boolean;
  /**
   * `'chat'` (default) uses calm truthful fallback phrases between turns;
   * `'pipeline'` (bilag/Mottatt/Faktura form prefill) stays strictly on real
   * backend steps and streamed reasoning without rotating generic chat filler.
   */
  mode?: 'chat' | 'pipeline';
  /** Optional truthful opening label when starting a pipeline before SSE frames arrive. */
  initialLabel?: string;
  cadenceMs?: number;
  onLabelChange: (label: string) => void;
  /** Optional callback whenever the chronological list of real backend steps grows. */
  onStepsChange?: (steps: readonly string[]) => void;
  now?: () => number;
  setIntervalFn?: (fn: () => void, ms: number) => unknown;
  clearIntervalFn?: (handle: unknown) => void;
  /** Optional liveness probe (for example checking DOM attachment); stops the timer when false. */
  isAlive?: () => boolean;
}

export interface LiveThinkingTicker {
  readonly currentLabel: string;
  readonly steps: readonly string[];
  start(): void;
  handlePhase(phase: KiStatusPhase | string, detail?: string | null, skills?: readonly string[]): void;
  pushThinking(fullStreamedThinking: string): void;
  resume(phase?: KiStatusPhase | string, detail?: string | null, skills?: readonly string[]): void;
  stop(): void;
}

interface QueuedRealStep {
  label: string;
  isLong: boolean;
}

/**
 * Coordinate Myntos's live status label across real backend phases/skills,
 * streamed thought headings, and a calm 2-second paced step queue.
 *
 * Every concrete backend action (PSD2 bank lookup, law search, Norges Bank FX,
 * § 5-1-1 compliance check, Enhetsregisteret lookup) stays visible for at least
 * `cadenceMs` (default 2 s) via a FIFO step queue so fast lookups never flash
 * past unread, while `stop()` still ends immediately the moment the final
 * answer arrives (zero added latency).
 */
export function createLiveThinkingTicker(options: LiveThinkingTickerOptions): LiveThinkingTicker {
  const tickerMode = options.mode ?? 'chat';
  const cadenceMs = options.cadenceMs ?? DEFAULT_THINKING_CADENCE_MS;
  const now = options.now ?? (() => Date.now());
  const setIntervalFn =
    options.setIntervalFn ?? ((fn, ms) => globalThis.setInterval(fn, ms));
  const clearIntervalFn =
    options.clearIntervalFn ??
    ((handle) => globalThis.clearInterval(handle as ReturnType<typeof setInterval>));

  let stopped = false;
  // 'skill' holds a truthful active backend lookup (books/law/PSD2/pipeline step).
  // 'detail' holds a long-running chat generation step (PDF/prefill) for one beat, then advances.
  let mode: 'thinking' | 'skill' | 'detail' = 'thinking';
  let timerHandle: unknown = null;
  let lastGroup: ThinkingContextGroup = null;
  let fallbackIndex = 0;
  let currentLabel = '';
  let currentSource: 'fallback' | 'thought' | 'skill' | 'detail' = 'fallback';
  let lastChangeAt = now();
  let ticksOnCurrentThought = 0;
  let ticksOnRealStep = 0;
  let pendingReturnToThinking = false;

  const seenHeadings = new Set<string>();
  const thoughtQueue: string[] = [];
  const stepQueue: QueuedRealStep[] = [];
  const recordedSteps: string[] = [];
  const seenStepKeys = new Set<string>();

  function fallbackPool(): readonly string[] {
    if (lastGroup !== null) {
      return groupFallbacks(lastGroup);
    }
    return initialFallbacks(Boolean(options.hasAttachments));
  }

  function nextFallbackPhrase(): string {
    const pool = fallbackPool();
    const phrase = pool[fallbackIndex % pool.length];
    fallbackIndex += 1;
    return phrase;
  }

  function recordRealStep(label: string): void {
    const clean = label.replace(/[\s.…]+$/, '').trim();
    if (!clean) return;
    const key = clean.toLocaleLowerCase('nb-NO');
    if (seenStepKeys.has(key)) return;
    seenStepKeys.add(key);
    recordedSteps.push(clean);
    options.onStepsChange?.([...recordedSteps]);
  }

  function isOnRealStep(): boolean {
    return currentSource === 'skill' || currentSource === 'detail';
  }

  function hasServedMinRealDwell(): boolean {
    return ticksOnRealStep >= 1 || now() - lastChangeAt >= cadenceMs;
  }

  function emit(label: string, source: typeof currentSource): void {
    if (stopped || !label) return;
    const changed = label !== currentLabel;
    currentLabel = label;
    currentSource = source;
    if (source === 'skill' || source === 'detail') {
      ticksOnRealStep = 0;
    }
    if (changed) {
      lastChangeAt = now();
      options.onLabelChange(label);
    }
  }

  function clearTimer(): void {
    if (timerHandle !== null) {
      clearIntervalFn(timerHandle);
      timerHandle = null;
    }
  }

  function transitionFromRealStepToThinking(): void {
    pendingReturnToThinking = false;
    mode = 'thinking';
    ticksOnCurrentThought = 0;
    if (thoughtQueue.length > 0) {
      emit(thoughtQueue.shift()!, 'thought');
      return;
    }
    if (tickerMode === 'pipeline') {
      // Never overwrite a truthful pipeline step with generic chat filler.
      return;
    }
    fallbackIndex = 0;
    emit(nextFallbackPhrase(), 'fallback');
  }

  function ensureTimer(): void {
    if (stopped || timerHandle !== null) return;
    timerHandle = setIntervalFn(() => {
      if (stopped) {
        clearTimer();
        return;
      }
      if (options.isAlive && !options.isAlive()) {
        stop();
        return;
      }

      if (isOnRealStep()) {
        ticksOnRealStep += 1;

        // 1. Drain queued concrete backend steps first (each gets its full 2 s beat).
        if (stepQueue.length > 0) {
          const nextStep = stepQueue.shift()!;
          mode = nextStep.isLong && tickerMode === 'chat' ? 'detail' : 'skill';
          emit(nextStep.label, mode === 'detail' ? 'detail' : 'skill');
          return;
        }

        // 2. Backend already moved on to the next thinking round while we finished our 2 s beat.
        if (pendingReturnToThinking) {
          transitionFromRealStepToThinking();
          return;
        }

        // 3. Live streamed reasoning headings arrived while this real step served its 2 s beat.
        if (thoughtQueue.length > 0) {
          mode = 'thinking';
          ticksOnCurrentThought = 0;
          emit(thoughtQueue.shift()!, 'thought');
          return;
        }

        // 4. Long-running chat generation steps advance gently after one beat so they don't look frozen.
        if (mode === 'detail' && tickerMode === 'chat') {
          mode = 'thinking';
          fallbackIndex = 0;
          emit(nextFallbackPhrase(), 'fallback');
          return;
        }

        // Active lookup / pipeline step: stay truthfully on it until the next real event arrives.
        return;
      }

      // Always prefer genuine thought headings extracted from the live stream.
      if (thoughtQueue.length > 0) {
        const nextThought = thoughtQueue.shift()!;
        mode = 'thinking';
        ticksOnCurrentThought = 0;
        emit(nextThought, 'thought');
        return;
      }

      if (tickerMode === 'pipeline') {
        return;
      }

      if (currentSource === 'thought') {
        ticksOnCurrentThought += 1;
        if (ticksOnCurrentThought < STALE_THOUGHT_ADVANCE_TICKS) {
          return;
        }
      }

      emit(nextFallbackPhrase(), 'fallback');
    }, cadenceMs);
  }

  function start(): void {
    stopped = false;
    fallbackIndex = 0;
    ticksOnCurrentThought = 0;
    ticksOnRealStep = 0;
    pendingReturnToThinking = false;
    if (options.initialLabel && options.initialLabel.trim() !== '') {
      const opening = ensureSpacedEllipsis(options.initialLabel);
      mode = 'thinking';
      emit(opening, 'fallback');
    } else {
      mode = 'thinking';
      emit(nextFallbackPhrase(), 'fallback');
    }
    ensureTimer();
  }

  function handlePhase(
    rawPhase: KiStatusPhase | string,
    detail?: string | null,
    skills?: readonly string[],
  ): void {
    if (stopped) return;
    const phase = (
      rawPhase === 'leser_regnskapet' ||
      rawPhase === 'leser_lovverk' ||
      rawPhase === 'bygger_pdf'
        ? rawPhase
        : 'tenker'
    ) as KiStatusPhase;

    if (isGenericThinkingPhase(phase, detail, skills)) {
      if (mode !== 'thinking') {
        if (isOnRealStep() && (!hasServedMinRealDwell() || stepQueue.length > 0)) {
          pendingReturnToThinking = true;
          ensureTimer();
          return;
        }
        transitionFromRealStepToThinking();
        ensureTimer();
      }
      return;
    }

    const group = inferThinkingContextGroup(phase, detail, skills);
    if (group !== null) {
      lastGroup = group;
    }

    const cleanedDetail = detail?.trim() ?? '';
    let label: string;
    if (cleanedDetail !== '') {
      label = ensureSpacedEllipsis(cleanedDetail);
    } else if (phase === 'leser_regnskapet') {
      label = t('Leser regnskapet …', 'Reading the accounts …');
    } else if (phase === 'leser_lovverk') {
      label = t('Leser norsk lovverk …', 'Reading Norwegian laws …');
    } else if (phase === 'bygger_pdf') {
      label = t('Bygger PDF …', 'Building PDF …');
    } else {
      label = nextFallbackPhrase();
    }

    recordRealStep(label);
    pendingReturnToThinking = false;

    const isLongGenerationStep =
      tickerMode === 'chat' &&
      (phase === 'bygger_pdf' ||
        phase === 'leser_lovverk' ||
        (phase === 'tenker' && cleanedDetail !== ''));

    // If another concrete real step is currently serving its 2-second beat, queue
    // this new step in FIFO order so every real tool/check stays readable for 2 s.
    if (isOnRealStep() && !hasServedMinRealDwell()) {
      const lastQueued = stepQueue.at(-1)?.label;
      if (label !== currentLabel && label !== lastQueued) {
        stepQueue.push({ label, isLong: isLongGenerationStep });
        while (stepQueue.length > 6) {
          stepQueue.shift();
        }
      }
      ensureTimer();
      return;
    }

    mode = isLongGenerationStep ? 'detail' : 'skill';
    clearTimer();
    emit(label, mode === 'detail' ? 'detail' : 'skill');
    ensureTimer();
  }

  function pushThinking(fullStreamedThinking: string): void {
    if (stopped) return;
    const headings = extractThoughtHeadings(fullStreamedThinking);
    const newlyFound: string[] = [];
    for (const heading of headings) {
      const key = heading.toLocaleLowerCase('nb-NO');
      if (!seenHeadings.has(key)) {
        seenHeadings.add(key);
        newlyFound.push(heading);
      }
    }
    if (newlyFound.length === 0) return;

    for (const heading of newlyFound) {
      thoughtQueue.push(heading);
    }
    while (thoughtQueue.length > 4) {
      thoughtQueue.shift();
    }

    // Never cut short a real backend tool step before its 2-second beat completes
    // (or while other real tool steps are still queued behind it).
    if (isOnRealStep() && (!hasServedMinRealDwell() || stepQueue.length > 0)) {
      ensureTimer();
      return;
    }

    if (mode !== 'thinking') {
      mode = 'thinking';
    }

    const elapsedSinceSwap = now() - lastChangeAt;
    if (
      (currentSource === 'fallback' && elapsedSinceSwap >= MIN_THOUGHT_SWITCH_MS) ||
      ((currentSource === 'thought' || currentSource === 'skill' || currentSource === 'detail') &&
        (elapsedSinceSwap >= cadenceMs || ticksOnRealStep >= 1))
    ) {
      const nextThought = thoughtQueue.shift();
      if (nextThought) {
        ticksOnCurrentThought = 0;
        emit(nextThought, 'thought');
        clearTimer();
        ensureTimer();
      }
    } else {
      ensureTimer();
    }
  }

  function resume(
    phase: KiStatusPhase | string = 'tenker',
    detail?: string | null,
    skills?: readonly string[],
  ): void {
    stopped = false;
    ticksOnCurrentThought = 0;
    const normPhase = (
      phase === 'leser_regnskapet' || phase === 'leser_lovverk' || phase === 'bygger_pdf'
        ? phase
        : 'tenker'
    ) as KiStatusPhase;
    if (!isGenericThinkingPhase(normPhase, detail, skills)) {
      handlePhase(normPhase, detail, skills);
      return;
    }
    mode = 'thinking';
    if (thoughtQueue.length > 0) {
      emit(thoughtQueue.shift()!, 'thought');
    } else if (tickerMode === 'chat') {
      emit(nextFallbackPhrase(), 'fallback');
    }
    ensureTimer();
  }

  function stop(): void {
    stopped = true;
    stepQueue.length = 0;
    pendingReturnToThinking = false;
    clearTimer();
  }

  return {
    get currentLabel(): string {
      return currentLabel;
    },
    get steps(): readonly string[] {
      return [...recordedSteps];
    },
    start,
    handlePhase,
    pushThinking,
    resume,
    stop,
  };
}

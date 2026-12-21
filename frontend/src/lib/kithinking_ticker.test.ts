import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  cleanThoughtLabel,
  createLiveThinkingTicker,
  DEFAULT_THINKING_CADENCE_MS,
  ensureSpacedEllipsis,
  extractThoughtHeadings,
  inferThinkingContextGroup,
  isGenericThinkingPhase,
} from './kithinking_ticker';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('kithinking_ticker heading extraction and sanitization', () => {
  it('formats labels with Myntos spaced ellipsis', () => {
    expect(ensureSpacedEllipsis('Forbereder fast faktura...')).toBe('Forbereder fast faktura …');
    expect(ensureSpacedEllipsis('Sjekker MVA!')).toBe('Sjekker MVA …');
    expect(ensureSpacedEllipsis('   ')).toBe('');
  });

  it('extracts bold and markdown headings while ignoring incomplete or internal plumbing lines', () => {
    expect(cleanThoughtLabel('**Sjekker kundens mva-status**')).toBe('Sjekker kundens mva-status …');
    expect(cleanThoughtLabel('Tenker …')).toBeNull();
    expect(cleanThoughtLabel('Thinking...')).toBeNull();
    expect(cleanThoughtLabel('Kaller `skill_resultat` nå')).toBeNull();
    expect(cleanThoughtLabel('Åpner https://example.com/foo')).toBeNull();

    const streamed = [
      '**Sjekker kundens mva-status**\nVurderer om bedriften er registrert.',
      '### Beregner neste fakturadato\nSer på kvartalsvis oppstart.',
      '**Uferdig overskrift uten slutt',
    ].join('\n\n');

    expect(extractThoughtHeadings(streamed)).toEqual([
      'Sjekker kundens mva-status …',
      'Beregner neste fakturadato …',
    ]);
  });

  it('falls back to complete opening sentences when plain reasoning has no headings', () => {
    const plain = 'Sjekker forfallsdatoer for tredje kvartal. Resten av teksten.\n\nHalvferdig setning';
    expect(extractThoughtHeadings(plain)).toEqual(['Sjekker forfallsdatoer for tredje kvartal …']);
  });

  it('classifies truthful skill/phase context groups and detects generic thinking phases', () => {
    expect(isGenericThinkingPhase('tenker', null)).toBe(true);
    expect(isGenericThinkingPhase('tenker', 'Tenker …')).toBe(true);
    expect(isGenericThinkingPhase('tenker', 'Forbereder fast faktura …', ['fast_faktura'])).toBe(
      false,
    );
    expect(isGenericThinkingPhase('leser_regnskapet', null)).toBe(false);

    expect(inferThinkingContextGroup('leser_regnskapet')).toBe('books');
    expect(inferThinkingContextGroup('leser_lovverk')).toBe('law');
    expect(inferThinkingContextGroup('bygger_pdf')).toBe('document');
    expect(inferThinkingContextGroup('tenker', 'Forbereder fast faktura …', ['fast_faktura'])).toBe(
      'document',
    );
    expect(inferThinkingContextGroup('tenker', 'Søker i e-post …')).toBe('mail');
  });
});

describe('createLiveThinkingTicker 2-second cadence', () => {
  it('cycles truthful Norwegian fallback phrases every 2 seconds without getting stuck on Tenker', () => {
    vi.useFakeTimers();
    const seen: string[] = [];
    const ticker = createLiveThinkingTicker({
      onLabelChange: (label) => seen.push(label),
    });

    ticker.start();
    expect(seen).toEqual(['Forstår forespørselen …']);

    // Generic backend tenker status must not overwrite the running cadence.
    ticker.handlePhase('tenker', null);
    expect(seen).toEqual(['Forstår forespørselen …']);

    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS);
    expect(seen).toEqual(['Forstår forespørselen …', 'Vurderer fremgangsmåte …']);

    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS);
    expect(seen).toEqual([
      'Forstår forespørselen …',
      'Vurderer fremgangsmåte …',
      'Går gjennom detaljene …',
    ]);

    ticker.stop();
    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS * 3);
    expect(seen).toHaveLength(3);
  });

  it('shows concrete prefill detail and advances smoothly every 2 seconds while waiting', () => {
    vi.useFakeTimers();
    const seen: string[] = [];
    const ticker = createLiveThinkingTicker({
      onLabelChange: (label) => seen.push(label),
    });

    ticker.start();
    ticker.handlePhase('tenker', 'Forbereder fast faktura …', ['fast_faktura']);
    expect(seen.at(-1)).toBe('Forbereder fast faktura …');

    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS);
    expect(seen.at(-1)).toBe('Kontrollerer opplysningene …');

    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS);
    expect(seen.at(-1)).toBe('Klargjør oppsettet …');

    ticker.stop();
  });

  it('upgrades to real streamed thought headings and holds active ledger reads truthfully', () => {
    vi.useFakeTimers();
    let clock = 1000;
    const seen: string[] = [];
    const ticker = createLiveThinkingTicker({
      now: () => clock,
      onLabelChange: (label) => seen.push(label),
    });

    ticker.start();
    expect(seen.at(-1)).toBe('Forstår forespørselen …');

    // Active ledger read holds its truthful label while DB query runs.
    ticker.handlePhase('leser_regnskapet', 'Henter frister og mva-status …', ['frister']);
    expect(seen.at(-1)).toBe('Henter frister og mva-status …');
    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS * 2);
    expect(seen.at(-1)).toBe('Henter frister og mva-status …');

    // Once the next thinking round begins, it uses post-books phrases and prefers real thoughts.
    clock += 500;
    ticker.handlePhase('tenker', null);
    expect(seen.at(-1)).toBe('Analyserer tallene …');

    clock += 500;
    ticker.pushThinking('**Sammenligner mva-terminer**\nGår gjennom innsendte meldinger.');
    expect(seen.at(-1)).toBe('Sammenligner mva-terminer …');

    ticker.stop();
  });

  it('renders English fallback phrases when UI language is English and stops when detached', () => {
    vi.useFakeTimers();
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    let alive = true;
    const seen: string[] = [];
    const ticker = createLiveThinkingTicker({
      hasAttachments: true,
      isAlive: () => alive,
      onLabelChange: (label) => seen.push(label),
    });

    ticker.start();
    expect(seen).toEqual(['Reading the attachment …']);

    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS);
    expect(seen).toEqual(['Reading the attachment …', 'Reviewing the information …']);

    alive = false;
    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS * 3);
    expect(seen).toHaveLength(2);
  });

  it('queues rapid real backend steps so each real tool action stays visible for at least 2 seconds', () => {
    vi.useFakeTimers();
    let clock = 5000;
    const seen: string[] = [];
    const stepSnapshots: string[][] = [];
    const ticker = createLiveThinkingTicker({
      mode: 'pipeline',
      initialLabel: 'Leser vedlegget med KI …',
      now: () => clock,
      onLabelChange: (label) => seen.push(label),
      onStepsChange: (steps) => stepSnapshots.push([...steps]),
    });

    ticker.start();
    expect(seen).toEqual(['Leser vedlegget med KI …']);

    // Three real backend steps arrive within 200 ms.
    clock += 100;
    ticker.handlePhase('leser_regnskapet', 'Sjekker synkroniserte banklinjer (PSD2) …', ['psd2']);
    clock += 50;
    ticker.handlePhase('leser_lovverk', 'Sjekker VOEC- og mva-regler …', ['regelverk']);
    clock += 50;
    ticker.handlePhase('leser_lovverk', 'Kontrollerer bilagskrav (§ 5-1-1) …', ['regelverk']);

    // First real step displays immediately; the next two wait in the 2-second FIFO queue.
    expect(seen.at(-1)).toBe('Sjekker synkroniserte banklinjer (PSD2) …');

    // Pipeline mode does not inject generic filler when advancing; it drains real steps cleanly.
    clock += DEFAULT_THINKING_CADENCE_MS;
    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS);
    expect(seen.at(-1)).toBe('Sjekker VOEC- og mva-regler …');

    clock += DEFAULT_THINKING_CADENCE_MS;
    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS);
    expect(seen.at(-1)).toBe('Kontrollerer bilagskrav (§ 5-1-1) …');

    // No further fake filler rotates in pipeline mode once the real queue is empty.
    clock += DEFAULT_THINKING_CADENCE_MS * 2;
    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS * 2);
    expect(seen.at(-1)).toBe('Kontrollerer bilagskrav (§ 5-1-1) …');

    expect(ticker.steps).toEqual([
      'Sjekker synkroniserte banklinjer (PSD2)',
      'Sjekker VOEC- og mva-regler',
      'Kontrollerer bilagskrav (§ 5-1-1)',
    ]);
    expect(stepSnapshots.at(-1)).toHaveLength(3);

    ticker.stop();
  });

  it('flushes queued real steps into completed history immediately on stop without adding wait latency', () => {
    vi.useFakeTimers();
    let clock = 1000;
    const seen: string[] = [];
    const ticker = createLiveThinkingTicker({
      mode: 'pipeline',
      now: () => clock,
      onLabelChange: (label) => seen.push(label),
    });

    ticker.start();
    ticker.handlePhase('leser_regnskapet', 'Henter USD-kurs fra Norges Bank …', ['valuta']);
    ticker.handlePhase('leser_regnskapet', 'Sjekker synkroniserte banklinjer (PSD2) …', ['psd2']);

    // Answer finishes after 150 ms: stop() cancels timers immediately and keeps both real steps in history.
    clock += 150;
    ticker.stop();
    expect(ticker.steps).toEqual([
      'Henter USD-kurs fra Norges Bank',
      'Sjekker synkroniserte banklinjer (PSD2)',
    ]);
    vi.advanceTimersByTime(DEFAULT_THINKING_CADENCE_MS * 3);
    expect(seen.at(-1)).toBe('Henter USD-kurs fra Norges Bank …');
  });
});

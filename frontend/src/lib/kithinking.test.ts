import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  thinkingFinishedLabel,
  thinkingPhaseLabel,
  thinkingStepCopy,
} from './kithinking';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('kithinking labels and truthful phase copy', () => {
  it('shows Leser regnskapet only for the leser_regnskapet phase in Norwegian', () => {
    expect(thinkingPhaseLabel('tenker')).toBe('Tenker …');
    expect(thinkingPhaseLabel('bygger_pdf')).toBe('Bygger PDF …');
    expect(thinkingPhaseLabel('leser_lovverk')).toBe('Leser norsk lovverk …');
    expect(thinkingPhaseLabel('leser_regnskapet')).toBe('Leser regnskapet …');
    expect(thinkingPhaseLabel('leser_regnskapet', 'Henter frister og mva-status …')).toBe(
      'Henter frister og mva-status …',
    );
    expect(thinkingPhaseLabel('tenker', 'Slår opp i Myntos-hjelp …')).toBe(
      'Slår opp i Myntos-hjelp …',
    );
    expect(thinkingPhaseLabel('tenker', '   ')).toBe('Tenker …');
  });

  it('translates phase and finished labels when UI language is English', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(thinkingPhaseLabel('tenker')).toBe('Thinking …');
    expect(thinkingPhaseLabel('bygger_pdf')).toBe('Building PDF …');
    expect(thinkingPhaseLabel('leser_lovverk')).toBe('Reading Norwegian laws …');
    expect(thinkingPhaseLabel('leser_regnskapet')).toBe('Reading the accounts …');
    expect(thinkingFinishedLabel(2800)).toBe('Thought for 3 s');
    expect(thinkingFinishedLabel(200)).toBe('Thought process');
  });

  it('formats elapsed thinking time in Norwegian', () => {
    expect(thinkingFinishedLabel(4200)).toBe('Tenkte i 4 s');
    expect(thinkingFinishedLabel(400)).toBe('Tankeprosess');
  });

  it('keeps step copy truthful depending on whether books or laws were read', () => {
    expect(
      thinkingStepCopy({
        phase: 'bygger_pdf',
        readBooks: false,
        hasThinking: false,
        finished: false,
      }),
    ).toContain('PDF');

    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: false,
        hasThinking: false,
        finished: false,
      }),
    ).toBe('Vurderer spørsmålet …');

    expect(
      thinkingStepCopy({
        phase: 'leser_regnskapet',
        readBooks: true,
        hasThinking: false,
        finished: false,
      }),
    ).toContain('resultatregnskap');

    expect(
      thinkingStepCopy({
        phase: 'leser_lovverk',
        readBooks: false,
        readLaws: true,
        hasThinking: false,
        finished: false,
      }),
    ).toContain('norske lover');

    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: false,
        readLaws: true,
        hasThinking: true,
        finished: true,
      }),
    ).toBe('Leste norsk lovverk.');

    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: true,
        readLaws: true,
        hasThinking: true,
        finished: true,
      }),
    ).toBe('Leste regnskapet og norsk lovverk.');

    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: false,
        readLaws: true,
        hasThinking: false,
        finished: true,
      }),
    ).toBe('Leste norsk lovverk og svarte direkte.');

    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: true,
        hasThinking: false,
        finished: false,
      }),
    ).toBe('Leste regnskapet. Vurderer svaret …');

    // When reasoning tokens arrive for a non-books query, no extra step line is needed.
    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: false,
        hasThinking: true,
        finished: false,
      }),
    ).toBeNull();

    // When books were read and reasoning arrived, note concisely that books were read.
    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: true,
        hasThinking: true,
        finished: true,
      }),
    ).toBe('Leste regnskapet.');

    expect(
      thinkingStepCopy({
        phase: 'tenker',
        readBooks: false,
        hasThinking: false,
        finished: true,
      }),
    ).toBe('Svarte direkte uten egen tankeprosess.');
  });
});

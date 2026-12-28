import { describe, expect, it } from 'vitest';

import { costText, nextReading } from './analyse_levels';
import type { KiLevel, KiStatus } from './api';

function status(available: KiLevel[], over: Partial<KiStatus> = {}): KiStatus {
  return {
    ki_enabled: true,
    model_available: true,
    plans_on_sale: true,
    levels: available.map((level) => ({ level, available: true })),
    weekly: null,
    current: null,
    subscription: null,
    upcoming: [],
    ...over,
  } as unknown as KiStatus;
}

describe('costText', () => {
  it('omits extra copy for Lite, and says what is left when a level is paid for', () => {
    expect(costText('free', null)).toBe('');
    const weekly = { remaining_percent: 62.4 } as KiStatus['weekly'];
    expect(costText('thinking', status(['free', 'thinking'], { weekly }))).toBe(
      'Smart bruker av KI-planen. Dere har 62 % igjen denne uken.',
    );
    expect(costText('medium', null)).toBe('Medium bruker av KI-planen.');
  });

  it('knows a company on its own connection', () => {
    const custom_backend = { enabled: true, levels: ['medium'], provider: 'custom' } as unknown as KiStatus['custom_backend'];
    expect(costText('medium', status(['free', 'medium'], { custom_backend }))).toContain('egen KI-tilkobling');
  });
});

describe('nextReading', () => {
  it('goes one step up from the level that read it', () => {
    expect(nextReading('free', status(['free', 'medium', 'thinking']))).toBe('medium');
    expect(nextReading('medium', status(['free', 'medium', 'thinking']))).toBe('thinking');
    expect(nextReading('ultra', status(['free', 'ultra']))).toBeNull();
  });

  it('is the free one when no level is known', () => {
    expect(nextReading('', status(['free']))).toBe('free');
  });

  it('asks for a plan only where one can be had', () => {
    expect(nextReading('free', status(['free']))).toBe('plan');
    expect(nextReading('free', status(['free'], { plans_on_sale: false }))).toBeNull();
  });
});

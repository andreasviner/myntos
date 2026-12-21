import { describe, expect, it } from 'vitest';

import {
  computeRangeSeconds,
  fmtDurationClock,
  fmtHours,
  fmtSignedHours,
  formatDuration,
  formatGridCellDuration,
  parseDurationInput,
  resolveDurationSeconds,
} from './format';

describe('timelister format helpers', () => {
  it('formats Norwegian hours and signed flexitime', () => {
    expect(fmtHours('7.5')).toBe('7,50');
    expect(fmtHours(0)).toBe('0,00');
    expect(fmtSignedHours('1.25')).toBe('+1,25');
    expect(fmtSignedHours('-0.5')).toBe('-0,50');
  });

  it('parses H:MM and decimal durations cleanly with optional zero', () => {
    expect(parseDurationInput('1:20')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 80,
      durationSeconds: 4800,
    });
    expect(parseDurationInput('0:45')).toEqual({
      ok: true,
      kind: 'hhmm',
      durationMinutes: 45,
      durationSeconds: 2700,
    });
    expect(parseDurationInput('7,5')).toEqual({
      ok: true,
      kind: 'decimal',
      hours: '7.50',
      durationSeconds: 27000,
    });
    expect(parseDurationInput('0', { allowZero: true })).toEqual({ ok: true, kind: 'zero' });
    expect(parseDurationInput('0:00', { allowZero: true })).toEqual({ ok: true, kind: 'zero' });
    expect(parseDurationInput('0:00')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('1:60')).toEqual({ ok: false, reason: 'minutes_range' });
    expect(parseDurationInput('24:01')).toEqual({ ok: false, reason: 'range' });
    expect(parseDurationInput('-1:00')).toEqual({ ok: false, reason: 'format' });
  });

  it('formats exact durations in Norwegian and English and preserves H:MM in grid cells', () => {
    expect(formatDuration(4800, 'nb')).toBe('1 t 20 min');
    expect(formatDuration(4800, 'en')).toBe('1 h 20 min');
    expect(formatDuration(14400, 'nb')).toBe('4 t 00 min');
    expect(formatDuration(4788, 'nb')).toBe('1,33 t');
    expect(formatDuration(4788, 'en')).toBe('1.33 h');
    expect(formatGridCellDuration(4800)).toBe('1:20');
    expect(formatGridCellDuration(27000)).toBe('7,50');
    expect(formatGridCellDuration(0)).toBe('');
    expect(resolveDurationSeconds(4800, '1.33')).toBe(4800);
    expect(resolveDurationSeconds(undefined, '1.50')).toBe(5400);
  });

  it('computes exact net seconds from HH:MM range minus break', () => {
    expect(computeRangeSeconds('08:00', '16:00', 30)).toBe(27000);
    expect(computeRangeSeconds('08:00', '09:20', 0)).toBe(4800);
    expect(formatDuration(computeRangeSeconds('08:00', '09:20', 0)!, 'nb')).toBe('1 t 20 min');
    expect(computeRangeSeconds('16:00', '08:00', 0)).toBeNull();
  });

  it('formats elapsed stopwatch seconds as HH:MM:SS', () => {
    expect(fmtDurationClock(0)).toBe('00:00:00');
    expect(fmtDurationClock(3665)).toBe('01:01:05');
  });
});

import { describe, expect, it } from 'vitest';

import {
  computeRangeHours,
  fmtDurationClock,
  fmtHours,
  fmtSignedHours,
  parseHoursInput,
} from './format';

describe('timelister format helpers', () => {
  it('formats Norwegian hours and signed flexitime', () => {
    expect(fmtHours('7.5')).toBe('7,50');
    expect(fmtHours(0)).toBe('0,00');
    expect(fmtSignedHours('1.25')).toBe('+1,25');
    expect(fmtSignedHours('-0.5')).toBe('-0,50');
  });

  it('parses decimal and comma hours within 0..24', () => {
    expect(parseHoursInput('7,5')).toBe('7.50');
    expect(parseHoursInput('8.25')).toBe('8.25');
    expect(parseHoursInput('0')).toBe('0.00');
    expect(parseHoursInput('25')).toBeNull();
    expect(parseHoursInput('-1')).toBeNull();
    expect(parseHoursInput('abc')).toBeNull();
  });

  it('computes net hours from HH:MM range minus break', () => {
    expect(computeRangeHours('08:00', '16:00', 30)).toBe(7.5);
    expect(computeRangeHours('16:00', '08:00', 0)).toBeNull();
  });

  it('formats elapsed stopwatch seconds as HH:MM:SS', () => {
    expect(fmtDurationClock(0)).toBe('00:00:00');
    expect(fmtDurationClock(3665)).toBe('01:01:05');
  });
});

import { describe, expect, it } from 'vitest';

import { fmtDateNo, fmtDays, fmtHours, fmtNok } from './format';

describe('ansattportal format helpers', () => {
  it('formats Norwegian dates, days, hours, and NOK', () => {
    expect(fmtDateNo('2026-11-30')).toBe('30.11.2026');
    expect(fmtDays('12.5')).toBe('12,5');
    expect(fmtDays('25')).toBe('25');
    expect(fmtHours('37.5')).toBe('37,50');
    expect(fmtNok('1250.5')).toContain('1');
    expect(fmtNok('1250.5')).toContain('kr');
  });
});

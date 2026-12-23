import { describe, expect, it } from 'vitest';

import { formatLiveTimestamp, localIsoDate } from './betalinger_dates';
import { isoDate } from './format';

describe('betalinger local calendar date formatting', () => {
  it('formats localIsoDate using local calendar year/month/day rather than UTC', () => {
    const dt = new Date(2026, 11, 24, 0, 15, 0); // 2026-12-24 00:15 local time
    expect(localIsoDate(dt)).toBe('2026-12-24');
  });

  it('formats formatLiveTimestamp with matching local date and local HH:MM after midnight', () => {
    const dt = new Date(2026, 11, 24, 0, 30, 0); // 2026-12-24 00:30 local (23:30Z on Dec 23 in CET)
    const formatted = formatLiveTimestamp(dt.toISOString());
    expect(formatted).toBe(`${isoDate('2026-12-24')} 00:30`);
  });

  it('falls back cleanly when given an unparseable string', () => {
    expect(formatLiveTimestamp('2026-12-24')).toContain('2026');
    expect(formatLiveTimestamp('not-a-date')).toBe('not-a-date');
  });
});

import { describe, expect, it } from 'vitest';

import type { MonthLockStatus } from './api';
import {
  auditCategoryLabel,
  formatOsloDateTime,
  lockActionLabel,
  monthName,
  normaliseAuditFilters,
  openMonthsUpTo,
  validateUnlockReason,
  voucherCountLabel,
} from './perioder';

function makeMonth(month: number, locked: boolean): MonthLockStatus {
  return {
    year: 2026,
    month,
    period: `2026-${String(month).padStart(2, '0')}`,
    locked,
    locked_at: locked ? '2026-03-01T10:00:00Z' : null,
    locked_by_name: locked ? 'Kari Nordmann' : null,
    unlocked_at: null,
    unlocked_by_name: null,
    last_reason: null,
    voucher_count: 2,
  };
}

describe('perioder helpers', () => {
  it('returns Norwegian month names for 1..12 and falls back gracefully', () => {
    expect(monthName(1)).toBe('Januar');
    expect(monthName(5)).toBe('Mai');
    expect(monthName(12)).toBe('Desember');
    expect(monthName(13)).toBe('Måned 13');
  });

  it('maps audit categories and lock actions to Bokmål labels', () => {
    expect(auditCategoryLabel('bilag')).toBe('Bilag');
    expect(auditCategoryLabel('periodelas')).toBe('Periodelås');
    expect(auditCategoryLabel('arsavslutning')).toBe('Årsavslutning');
    expect(auditCategoryLabel('innsending')).toBe('Innsending');
    expect(auditCategoryLabel('tilgang')).toBe('Tilgang');
    expect(lockActionLabel('laast')).toBe('Låst');
    expect(lockActionLabel('laast_opp')).toBe('Låst opp');
  });

  it('formats UTC timestamps in Europe/Oslo local time', () => {
    // 2026-06-15 is CEST (UTC+2) in Oslo.
    const formatted = formatOsloDateTime('2026-06-15T12:30:00Z');
    expect(formatted).toContain('15.06.2026');
    expect(formatted).toContain('14:30');
    expect(formatOsloDateTime('not-a-date')).toBe('not-a-date');
  });

  it('computes open months up to a selected cutoff month', () => {
    const months = [
      makeMonth(1, true),
      makeMonth(2, false),
      makeMonth(3, true),
      makeMonth(4, false),
      makeMonth(5, false),
    ];
    expect(openMonthsUpTo(months, 4).map((m) => m.month)).toEqual([2, 4]);
    expect(openMonthsUpTo(months, 1)).toEqual([]);
  });

  it('requires a non-empty unlock reason', () => {
    expect(validateUnlockReason('')).not.toBeNull();
    expect(validateUnlockReason('   ')).not.toBeNull();
    expect(validateUnlockReason('Mangler bilag fra leverandør')).toBeNull();
  });

  it('normalises audit filter inputs and ignores unknown categories', () => {
    expect(normaliseAuditFilters({ fra: ' 2026-01-01 ', til: '', type: 'periodelas' })).toEqual({
      fra: '2026-01-01',
      type: 'periodelas',
    });
    expect(normaliseAuditFilters({ fra: '', til: '2026-03-31', type: 'ukjent' })).toEqual({
      til: '2026-03-31',
    });
  });

  it('formats voucher counts cleanly', () => {
    expect(voucherCountLabel(0)).toBe('0 bilag');
    expect(voucherCountLabel(12)).toBe('12 bilag');
  });
});

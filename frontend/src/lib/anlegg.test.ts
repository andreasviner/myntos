import { describe, expect, it } from 'vitest';
import {
  NORWEGIAN_MONTHS,
  accountingMethodLabel,
  describeTemporaryDifference,
  monthName,
  validateWritedownDraft,
} from './anlegg';

describe('anlegg accounting helpers', () => {
  it('formats accounting depreciation method labels and month names', () => {
    expect(accountingMethodLabel('saldo', null)).toBe('Skattemessig saldo');
    expect(accountingMethodLabel('linear_monthly', 60)).toBe('Lineær månedlig (60 mnd)');
    expect(accountingMethodLabel('linear_monthly', null)).toBe('Lineær månedlig');
    expect(NORWEGIAN_MONTHS).toHaveLength(12);
    expect(monthName(1)).toBe('Januar');
    expect(monthName(12)).toBe('Desember');
  });

  it('classifies positive, negative, and zero temporary differences', () => {
    expect(describeTemporaryDifference('0.00')).toEqual({
      kind: 'none',
      label: 'Ingen midlertidig forskjell',
    });
    expect(describeTemporaryDifference('12000.00')).toEqual({
      kind: 'liability',
      label: 'Skattepliktig forskjell (grunnlag for utsatt skatt)',
    });
    expect(describeTemporaryDifference('-8500.50')).toEqual({
      kind: 'asset',
      label: 'Fradragsberettiget forskjell (grunnlag for utsatt skattefordel)',
    });
  });

  it('validates asset write-down drafts', () => {
    expect(
      validateWritedownDraft({ eventDate: '', amount: '5000', reason: 'Skade' }).error,
    ).toMatch(/dato/i);
    expect(
      validateWritedownDraft({ eventDate: '2025-06-30', amount: '0', reason: 'Skade' }).error,
    ).toMatch(/større enn null/i);
    expect(
      validateWritedownDraft({ eventDate: '2025-06-30', amount: '5000', reason: '   ' }).error,
    ).toMatch(/årsak/i);
    expect(
      validateWritedownDraft({
        eventDate: '2025-06-30',
        amount: '15 000,50',
        reason: 'Varig verdifall etter skade',
      }),
    ).toEqual({
      error: null,
      amount: '15000.50',
      reason: 'Varig verdifall etter skade',
    });
  });
});

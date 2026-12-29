import { describe, expect, it } from 'vitest';

import {
  formatKgCo2e,
  formatNoticeCountdown,
  formatPercent,
  formatTonnesCo2e,
  summarizeChecklist,
  validatePartnerOwnershipTotal,
} from './spesial';

describe('spesial helpers', () => {
  it('formats CO2e kg, tonnes and percentages in Norwegian locale', () => {
    expect(formatKgCo2e('1234.50')).toContain('1');
    expect(formatKgCo2e('1234.50')).toContain('234,50 kg CO2e');
    expect(formatTonnesCo2e('1.234')).toBe('1,234 t CO2e');
    expect(formatPercent('19.00')).toBe('19,00 %');
    expect(formatPercent(null)).toBe('-');
    expect(formatKgCo2e('-0.00')).toBe('0,00 kg CO2e');
    expect(formatKgCo2e('-0.004')).toBe('0,00 kg CO2e');
    expect(formatTonnesCo2e('-0.000')).toBe('0,000 t CO2e');
    expect(formatTonnesCo2e('-0.0004')).toBe('0,000 t CO2e');
    expect(formatPercent('-0.00')).toBe('0,00 %');
    expect(formatPercent('-0.004')).toBe('0,00 %');
    expect(formatPercent('   ')).toBe('-');
  });

  it('summarizes checklist progress and blocks signing while items wait', () => {
    const waiting = summarizeChecklist([
      { result: 'ok' },
      { result: 'avvik' },
      { result: 'venter' },
    ]);
    expect(waiting).toEqual({
      total: 3,
      ok: 1,
      avvik: 1,
      ikke_relevant: 0,
      venter: 1,
      canSign: false,
    });

    const ready = summarizeChecklist([
      { result: 'ok' },
      { result: 'ikke_relevant' },
      { result: 'avvik' },
    ]);
    expect(ready.canSign).toBe(true);
    expect(ready.ok).toBe(1);
    expect(ready.avvik).toBe(1);
    expect(ready.ikke_relevant).toBe(1);
  });

  it('validates DA/ANS partner ownership sums exactly to 100.00 %', () => {
    expect(validatePartnerOwnershipTotal(['60', '40'])).toEqual({
      valid: true,
      totalPercent: '100.00',
    });
    expect(validatePartnerOwnershipTotal(['33,33', '33,33', '33,34'])).toEqual({
      valid: true,
      totalPercent: '100.00',
    });
    expect(validatePartnerOwnershipTotal(['50', '40'])).toEqual({
      valid: false,
      totalPercent: '90.00',
    });
    expect(validatePartnerOwnershipTotal([])).toEqual({
      valid: false,
      totalPercent: '0.00',
    });
    expect(validatePartnerOwnershipTotal(['50.004', '50.004'])).toEqual({
      valid: false,
      totalPercent: '0.00',
    });
  });

  it('formats contract notice countdowns clearly without stress accents', () => {
    expect(formatNoticeCountdown(-5)).toBe('Passert for 5 dager siden');
    expect(formatNoticeCountdown(-1)).toBe('Passert for 1 dag siden');
    expect(formatNoticeCountdown(0)).toBe('Frist i dag');
    expect(formatNoticeCountdown(1)).toBe('1 dag igjen');
    expect(formatNoticeCountdown(24)).toBe('24 dager igjen');
  });
});

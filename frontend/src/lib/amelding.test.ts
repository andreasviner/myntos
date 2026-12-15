import { describe, expect, it } from 'vitest';

import {
  ameldingA03ToAutoPoll,
  ameldingStatusMeta,
  defaultElsewhereFiledDate,
  formatA07Period,
  hasDiscrepancy,
  incomeDescriptionLabel,
  incomeFordelLabel,
  isAmeldingA03Resolved,
  periodFromHash,
  reconciliationSourceLabel,
  sammenstillingYearFromLocation,
} from './amelding';

describe('A-melding helpers', () => {
  it('maps submission statuses to Norwegian labels and tones', () => {
    expect(ameldingStatusMeta('godkjent')).toEqual({ label: 'Godkjent (A03)', tone: 'positive' });
    expect(ameldingStatusMeta('annet_program', 'manuell')).toEqual({
      label: 'Sendt fra et annet program',
      tone: 'positive',
    });
    expect(ameldingStatusMeta('annet_program', 'a07')).toEqual({
      label: 'Bekreftet i A07',
      tone: 'positive',
    });
    expect(ameldingStatusMeta('opphevet')).toEqual({
      label: 'Merking angret',
      tone: 'neutral',
    });
    expect(ameldingStatusMeta('sendt')).toEqual({
      label: 'Sendt (venter på A03)',
      tone: 'warning',
    });
    expect(ameldingStatusMeta('avvist')).toEqual({
      label: 'Avvist av Skatteetaten',
      tone: 'negative',
    });
    expect(ameldingStatusMeta('feilet')).toEqual({
      label: 'Innsending feilet',
      tone: 'negative',
    });
  });

  it('picks a sensible default filed_on date clamped to today', () => {
    expect(defaultElsewhereFiledDate(2025, 12, '2026-04-10')).toBe('2026-01-05');
    expect(defaultElsewhereFiledDate(2026, 3, '2026-04-10')).toBe('2026-04-05');
    expect(defaultElsewhereFiledDate(2026, 4, '2026-04-10')).toBe('2026-04-10');
  });

  it('detects 1 øre discrepancies accurately', () => {
    expect(hasDiscrepancy('0.00')).toBe(false);
    expect(hasDiscrepancy('-0.00')).toBe(false);
    expect(hasDiscrepancy('0.01')).toBe(true);
    expect(hasDiscrepancy('-0.01')).toBe(true);
    expect(hasDiscrepancy('1500.00')).toBe(true);
  });

  it('labels reconciliation sources and income descriptions', () => {
    expect(reconciliationSourceLabel('a07')).toContain('A07');
    expect(reconciliationSourceLabel('innsendte_ameldinger')).toContain('Myntos');
    expect(incomeDescriptionLabel('fastloenn')).toBe('Fastlønn');
    expect(incomeDescriptionLabel('timeloenn')).toBe('Timelønn');
    expect(incomeDescriptionLabel('overtidsgodtgjoerelse')).toBe('Overtidsgodtgjørelse');
    expect(incomeDescriptionLabel('provisjon')).toBe('Provisjon');
    expect(incomeDescriptionLabel('kilometergodtgjoerelseBil')).toBe('Kilometergodtgjørelse bil');
    expect(incomeDescriptionLabel('reiseKostMedOvernatting')).toBe('Diett med overnatting');
    expect(incomeDescriptionLabel('reiseKostUtenOvernatting')).toBe('Diett uten overnatting');
    expect(incomeDescriptionLabel('reiseNattillegg')).toBe('Ulegitimert nattillegg');
    expect(incomeDescriptionLabel('trekkILoennForFerie')).toBe('Trekk i lønn for ferie');
    expect(incomeFordelLabel('utgiftsgodtgjoerelse')).toBe('Utgiftsgodtgjørelse');
    expect(incomeFordelLabel('kontantytelse')).toBe('Kontantytelse');
  });

  it('formats A07 period ranges clearly in Norwegian Bokmål', () => {
    expect(formatA07Period(2026, 1, 12)).toBe('Januar\u2013desember 2026');
    expect(formatA07Period(2026, 1, 6)).toBe('Januar\u2013juni 2026');
    expect(formatA07Period(2026, 3, 3)).toBe('Mars 2026');
    expect(formatA07Period(2026, null, null)).toBe('2026');
    expect(formatA07Period(null, null, null)).toBe('Ikke oppgitt i filen');
  });

  it('parses period hashes and sammenstilling year params safely', () => {
    expect(periodFromHash('#2026-11')).toEqual({ year: 2026, month: 11 });
    expect(periodFromHash('#2026-3')).toEqual({ year: 2026, month: 3 });
    expect(periodFromHash('#2026-13')).toBeNull();
    expect(periodFromHash('#sammenstilling')).toBeNull();
    expect(sammenstillingYearFromLocation('?aar=2026', '#sammenstilling')).toBe(2026);
    expect(sammenstillingYearFromLocation('?aar=2026', '')).toBeNull();
    expect(sammenstillingYearFromLocation('?aar=1999', '#sammenstilling')).toBeNull();
  });

  it('recognizes resolved A03 states and selects active-month pending submissions for polling', () => {
    const pending = {
      id: 1,
      year: 2026,
      month: 5,
      status: 'sendt' as const,
      forsendelses_id: 'abc-123',
      forskuddstrekk_kid: null,
      aga_kid: null,
    };
    expect(isAmeldingA03Resolved(pending)).toBe(false);
    expect(isAmeldingA03Resolved({ ...pending, status: 'godkjent' })).toBe(true);
    expect(isAmeldingA03Resolved({ ...pending, status: 'avvist' })).toBe(true);
    expect(isAmeldingA03Resolved({ ...pending, forskuddstrekk_kid: '123456789' })).toBe(true);
    expect(isAmeldingA03Resolved({ ...pending, aga_kid: '987654321' })).toBe(true);

    expect(ameldingA03ToAutoPoll([pending], 2026, 5, true, true)).toEqual(pending);
    expect(ameldingA03ToAutoPoll([pending], 2026, 4, true, true)).toBeNull();
    expect(ameldingA03ToAutoPoll([pending], 2026, 5, false, true)).toBeNull();
    expect(ameldingA03ToAutoPoll([pending], 2026, 5, true, false)).toBeNull();
    expect(
      ameldingA03ToAutoPoll([{ ...pending, forsendelses_id: null }], 2026, 5, true, true),
    ).toBeNull();
    expect(
      ameldingA03ToAutoPoll([{ ...pending, status: 'godkjent' }], 2026, 5, true, true),
    ).toBeNull();
  });
});

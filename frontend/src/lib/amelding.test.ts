import { describe, expect, it } from 'vitest';

import {
  ameldingStatusMeta,
  formatA07Period,
  hasDiscrepancy,
  incomeDescriptionLabel,
  incomeFordelLabel,
  reconciliationSourceLabel,
} from './amelding';

describe('A-melding helpers', () => {
  it('maps submission statuses to Norwegian labels and tones', () => {
    expect(ameldingStatusMeta('godkjent')).toEqual({ label: 'Godkjent (A03)', tone: 'positive' });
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
});

import { describe, expect, it } from 'vitest';

import {
  BANK_KID_WARNING,
  FORSKUDDSTREKK_2026_INFO,
  formatAccountNumber,
  formatAgaZone,
  formatPercent,
  formatPeriodLabel,
  formatSkattekort,
  navRefundKindLabel,
  navRefundStatusMeta,
  payrollRunStatusMeta,
  variableLineKindLabel,
} from './lonn';

describe('payroll display helpers', () => {
  it('formats 11-digit Norwegian bank accounts in 4-2-5 groups', () => {
    expect(formatAccountNumber('76940524802')).toBe('7694 05 24802');
    expect(formatAccountNumber(null)).toBe('Ikke registrert');
  });

  it('formats AGA zones and percentages', () => {
    expect(formatAgaZone('1')).toContain('14,1 %');
    expect(formatAgaZone('1a')).toContain('850 000');
    expect(formatAgaZone('5')).toContain('0,0 %');
    expect(formatPercent('0.1410')).toBe('14,1 %');
    expect(formatPercent('0.0200')).toBe('2,0 %');
  });

  it('describes every Norwegian skattekort type cleanly', () => {
    expect(
      formatSkattekort({
        skattekort_type: 'tabellkort',
        skattekort_tabell: '8000',
        skattekort_prosent: '34.00',
        skattekort_frikort_belop: null,
        skattekort_year: 2026,
      }),
    ).toBe('Tabell 8000 / 34.00 % (2026)');
    expect(
      formatSkattekort({
        skattekort_type: 'kildeskatt',
        skattekort_tabell: null,
        skattekort_prosent: '25.00',
        skattekort_frikort_belop: null,
        skattekort_year: 2026,
      }),
    ).toBe('Kildeskatt 25.00 % (2026)');
    expect(
      formatSkattekort({
        skattekort_type: 'mangler',
        skattekort_tabell: null,
        skattekort_prosent: null,
        skattekort_frikort_belop: null,
        skattekort_year: null,
      }),
    ).toContain('50 %');
  });

  it('maps payroll run status badges and period labels', () => {
    expect(payrollRunStatusMeta('utkast')).toEqual({ label: 'Utkast', tone: 'neutral' });
    expect(payrollRunStatusMeta('bokfort')).toEqual({ label: 'Bokført', tone: 'positive' });
    expect(payrollRunStatusMeta('reversert')).toEqual({ label: 'Reversert', tone: 'warning' });
    expect(formatPeriodLabel(2026, 6)).toBe('Juni 2026');
  });

  it('carries the 2026 reform and Skatteetaten KID warning verbatim', () => {
    expect(FORSKUDDSTREKK_2026_INFO).toContain('1950');
    expect(FORSKUDDSTREKK_2026_INFO).toContain('7694 05 24802');
    expect(BANK_KID_WARNING).toContain('Lønn');
    expect(BANK_KID_WARNING).toContain('SALARY');
  });

  it('labels variable wage line kinds and NAV refund statuses', () => {
    expect(variableLineKindLabel('timelonn')).toBe('Timelønn');
    expect(variableLineKindLabel('overtid')).toBe('Overtid');
    expect(variableLineKindLabel('provisjon')).toBe('Provisjon');
    expect(variableLineKindLabel('styrehonorar')).toContain('Styrehonorar');
    expect(variableLineKindLabel('frilanser')).toContain('Frilanser');
    expect(variableLineKindLabel('kaar')).toContain('Kår');
    expect(navRefundKindLabel('sykepenger')).toBe('Sykepenger');
    expect(navRefundKindLabel('foreldrepenger')).toBe('Foreldrepenger');
    expect(navRefundStatusMeta('bokfort')).toEqual({
      label: 'Bokført krav (1579)',
      tone: 'neutral',
    });
    expect(navRefundStatusMeta('utbetalt')).toEqual({
      label: 'Utbetalt fra NAV',
      tone: 'positive',
    });
    expect(navRefundStatusMeta('reversert')).toEqual({
      label: 'Reversert',
      tone: 'warning',
    });
  });
});

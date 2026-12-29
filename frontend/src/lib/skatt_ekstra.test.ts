import { describe, expect, it } from 'vitest';
import {
  CUSTOMS_CODE_OPTIONS,
  FISHING_DEDUCTION_LABELS,
  QUANTITY_UNIT_LABELS,
  clampProgressPercent,
  computeCreditorDeadlineIso,
  customsStatusLabel,
  describeCreditorCountdown,
  parseStandaloneYearInput,
  schemeLabel,
  standaloneStepLabel,
  validateDeductiblePercent,
  validateKommuneNumber,
} from './skatt_ekstra';

describe('skatt_ekstra pure helpers', () => {
  it('lists all five SAF-T customs import VAT codes 81-85 with rate first', () => {
    expect(CUSTOMS_CODE_OPTIONS.map((o) => o.code)).toEqual(['81', '82', '83', '84', '85']);
    expect(CUSTOMS_CODE_OPTIONS[0]?.label).toMatch(/^81: 25 %/);
    expect(CUSTOMS_CODE_OPTIONS[2]?.deductible).toBe(true);
    expect(CUSTOMS_CODE_OPTIONS[3]?.deductible).toBe(false);
    expect(CUSTOMS_CODE_OPTIONS[4]?.ratePercent).toBe('0');
  });

  it('formats customs statuses, OSS/VOEC schemes, fishing deductions and quantity units', () => {
    expect(customsStatusLabel('registrert')).toBe('Registrert');
    expect(customsStatusLabel('bokfort')).toBe('Bokført');
    expect(customsStatusLabel('reversert')).toBe('Reversert');
    expect(schemeLabel('VOEC')).toBe('VOEC (Norge B2C)');
    expect(schemeLabel('EU_OSS')).toBe('EU OSS');
    expect(FISHING_DEDUCTION_LABELS.lott).toBe('Mannskapslott');
    expect(QUANTITY_UNIT_LABELS.dekar).toBe('Dekar');
    expect(standaloneStepLabel('not_applicable')).toBe('Gjelder ikke');
  });

  it('computes 6-week (42-day) aksjeloven § 16-4 creditor deadline accurately and rejects impossible dates', () => {
    expect(computeCreditorDeadlineIso('2026-03-05')).toBe('2026-04-16');
    expect(computeCreditorDeadlineIso('2026-12-01')).toBe('2027-01-12');
    expect(computeCreditorDeadlineIso('invalid')).toBeNull();
    expect(computeCreditorDeadlineIso('2026-02-31')).toBeNull();
    expect(computeCreditorDeadlineIso('2026-13-01')).toBeNull();
    expect(computeCreditorDeadlineIso('2026-04-31')).toBeNull();
  });

  it('validates standalone SAF-T year-end year input strictly between 2000 and 2100', () => {
    expect(parseStandaloneYearInput('', 2025)).toEqual({ ok: true, year: 2025 });
    expect(parseStandaloneYearInput('2026', 2025)).toEqual({ ok: true, year: 2026 });
    expect(parseStandaloneYearInput('1999', 2025).ok).toBe(false);
    expect(parseStandaloneYearInput('2101', 2025).ok).toBe(false);
    expect(parseStandaloneYearInput('2025.5', 2025).ok).toBe(false);
    expect(parseStandaloneYearInput('abc', 2025).ok).toBe(false);
  });

  it('describes creditor countdown states (not started, waiting, expired)', () => {
    expect(describeCreditorCountdown(null, null).tone).toBe('neutral');
    const waiting = describeCreditorCountdown('2026-04-16', 14);
    expect(waiting.tone).toBe('waiting');
    expect(waiting.headline).toBe('14 dager igjen av kreditorvarselet');
    expect(describeCreditorCountdown('2026-04-16', 1).headline).toBe(
      '1 dag igjen av kreditorvarselet',
    );
    const ready = describeCreditorCountdown('2026-04-16', 0);
    expect(ready.tone).toBe('ready');
    expect(ready.headline).toMatch(/utløpt/i);
  });

  it('validates Norwegian 4-digit kommunenummer and proportional deductible percent', () => {
    expect(validateKommuneNumber('')).toBeNull();
    expect(validateKommuneNumber('0301')).toBeNull();
    expect(validateKommuneNumber('46')).toMatch(/4 sifre/);
    expect(validateKommuneNumber('ABCD')).toMatch(/4 sifre/);

    expect(validateDeductiblePercent('60,50')).toBeNull();
    expect(validateDeductiblePercent('0')).toBeNull();
    expect(validateDeductiblePercent('100')).toBeNull();
    expect(validateDeductiblePercent('105')).toMatch(/mellom 0 og 100/);
    expect(validateDeductiblePercent('33.333')).toMatch(/maks to desimaler/);

    expect(clampProgressPercent(-10)).toBe(0);
    expect(clampProgressPercent(42.6)).toBe(43);
    expect(clampProgressPercent(150)).toBe(100);
    expect(clampProgressPercent(Number.NaN)).toBe(0);
  });
});

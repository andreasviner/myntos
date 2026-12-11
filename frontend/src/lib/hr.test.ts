import { describe, expect, it } from 'vitest';
import {
  EKOM_ANNUAL_CAP_2026,
  EKOM_MONTHLY_CAP_2026,
  FIRMABIL_BRACKET_2025,
  FIRMABIL_BRACKET_2026,
  benefitKindLabel,
  certificateExpiryMeta,
  checklistProgress,
  contractStatusMeta,
  contractTypeLabel,
  deductionKindLabel,
  estimateFirmabilMonthly2026,
  payCodeCategoryLabel,
} from './hr';

describe('2026 Norwegian naturalytelser helpers', () => {
  it('matches 2026 statutory EKOM and firmabil constants', () => {
    expect(EKOM_ANNUAL_CAP_2026).toBe(4392);
    expect(EKOM_MONTHLY_CAP_2026).toBe(366);
    expect(FIRMABIL_BRACKET_2025).toBe(362300);
    expect(FIRMABIL_BRACKET_2026).toBe(370300);
  });

  it('computes firmabil monthly taxable value across brackets and 3-year age rule', () => {
    expect(estimateFirmabilMonthly2026(300000, 2025, 2026)).toBe('7500.00');
    // 2026 bracket 370 300: (370 300 * 0.30 + 129 700 * 0.20) / 12 = 137 030 / 12 = 11 419.17
    expect(estimateFirmabilMonthly2026(500000, 2025, 2026)).toBe('11419.17');
    // 2025 bracket 362 300: (362 300 * 0.30 + 137 700 * 0.20) / 12 = 136 230 / 12 = 11 352.50
    expect(estimateFirmabilMonthly2026(500000, 2024, 2025)).toBe('11352.50');
    // Older than 3 years per 1 Jan 2026 (2022 -> 75 % of 400 000 = 300 000 -> 7 500 kr/mo)
    expect(estimateFirmabilMonthly2026(400000, 2022, 2026)).toBe('7500.00');
    // Car registered 2024 drops to 75 % in 2028 (75 % of 500 000 = 375 000 -> 9 335.83 kr/mo)
    expect(estimateFirmabilMonthly2026(500000, 2024, 2028)).toBe('9335.83');
    expect(estimateFirmabilMonthly2026(0)).toBeNull();
    expect(estimateFirmabilMonthly2026(-100)).toBeNull();
  });
});

describe('HR expiry alerts, checklist progress, and Norwegian labels', () => {
  it('classifies certificate expiry dates accurately', () => {
    expect(certificateExpiryMeta(null, '2026-06-01')).toEqual({
      label: 'Ingen utløpsdato',
      tone: 'neutral',
      daysLeft: null,
    });
    expect(certificateExpiryMeta('2026-05-20', '2026-06-01')).toEqual({
      label: 'Utløpt for 12 dager siden',
      tone: 'danger',
      daysLeft: -12,
    });
    expect(certificateExpiryMeta('2026-06-01', '2026-06-01')).toEqual({
      label: 'Utløper i dag',
      tone: 'danger',
      daysLeft: 0,
    });
    expect(certificateExpiryMeta('2026-07-01', '2026-06-01')).toEqual({
      label: 'Utløper om 30 dager',
      tone: 'warning',
      daysLeft: 30,
    });
    expect(certificateExpiryMeta('2027-06-01', '2026-06-01')).toEqual({
      label: 'Gyldig (365 dager igjen)',
      tone: 'positive',
      daysLeft: 365,
    });
  });

  it('computes checklist progress percentages', () => {
    expect(checklistProgress([])).toEqual({ done: 0, total: 0, percent: 0 });
    expect(
      checklistProgress([{ completed: true }, { completed: false }, { completed: true }]),
    ).toEqual({ done: 2, total: 3, percent: 67 });
  });

  it('returns Norwegian bokmål labels and status badges', () => {
    expect(benefitKindLabel('ekom')).toContain('EKOM');
    expect(deductionKindLabel('utleggstrekk')).toContain('Utleggstrekk');
    expect(payCodeCategoryLabel('styrehonorar')).toContain('5330');
    expect(contractTypeLabel('fast')).toBe('Fast ansettelse');
    expect(contractStatusMeta('signert')).toEqual({ label: 'Signert', tone: 'positive' });
    expect(contractStatusMeta('sendt')).toEqual({ label: 'Sendt til signering', tone: 'warning' });
  });
});

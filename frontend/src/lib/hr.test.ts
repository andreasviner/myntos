import { describe, expect, it } from 'vitest';
import {
  CAR_FUEL_TYPE_OPTIONS,
  EKOM_ANNUAL_CAP_2026,
  EKOM_MONTHLY_CAP_2026,
  FIRMABIL_2027_DRIVETRAIN_SURCHARGES,
  FIRMABIL_2027_LIST_PRICE_RATE,
  FIRMABIL_BRACKET_2025,
  FIRMABIL_BRACKET_2026,
  benefitKindLabel,
  carFuelTypeLabel,
  certificateExpiryMeta,
  checklistProgress,
  contractStatusMeta,
  contractTypeLabel,
  deductionKindLabel,
  estimateFirmabilMonthly,
  estimateFirmabilMonthly2026,
  payCodeCategoryLabel,
} from './hr';

describe('Norwegian naturalytelser helpers (2025-2027)', () => {
  it('matches statutory EKOM and firmabil constants', () => {
    expect(EKOM_ANNUAL_CAP_2026).toBe(4392);
    expect(EKOM_MONTHLY_CAP_2026).toBe(366);
    expect(FIRMABIL_BRACKET_2025).toBe(362300);
    expect(FIRMABIL_BRACKET_2026).toBe(370300);
    expect(FIRMABIL_2027_LIST_PRICE_RATE).toBe(0.2);
    expect(FIRMABIL_2027_DRIVETRAIN_SURCHARGES).toEqual({
      elbil: 16200,
      ladbar_hybrid: 22400,
      diesel: 28100,
      bensin: 39700,
    });
    expect(CAR_FUEL_TYPE_OPTIONS.map((o) => o.code)).toEqual([
      'elbil',
      'ladbar_hybrid',
      'diesel',
      'bensin',
    ]);
  });

  it('computes 2025-2026 firmabil monthly taxable value across brackets and 3-year age rule', () => {
    expect(estimateFirmabilMonthly2026(300000, 2025, 2026)).toBe('7500.00');
    // 2026 bracket 370 300: (370 300 * 0.30 + 129 700 * 0.20) / 12 = 137 030 / 12 = 11 419.17
    expect(estimateFirmabilMonthly2026(500000, 2025, 2026)).toBe('11419.17');
    // 2025 bracket 362 300: (362 300 * 0.30 + 137 700 * 0.20) / 12 = 136 230 / 12 = 11 352.50
    expect(estimateFirmabilMonthly2026(500000, 2024, 2025)).toBe('11352.50');
    // Older than 3 years per 1 Jan 2026 (2022 -> 75 % of 400 000 = 300 000 -> 7 500 kr/mo)
    expect(estimateFirmabilMonthly2026(400000, 2022, 2026)).toBe('7500.00');
    expect(estimateFirmabilMonthly2026(0)).toBeNull();
    expect(estimateFirmabilMonthly2026(-100)).toBeNull();
  });

  it('computes 2027+ two-part firmabil model across drivetrains and >3-year rule without guessing', () => {
    // Missing drivetrain for 2027+ must return null (never guess a default drivetrain)
    expect(estimateFirmabilMonthly(500000, 2025, 2027)).toBeNull();
    expect(estimateFirmabilMonthly(500000, 2024, 2028, null)).toBeNull();

    // 2027 new/young car (list price 500 000 kr -> 20 % = 100 000 kr + fixed surcharge)
    expect(estimateFirmabilMonthly(500000, 2025, 2027, 'elbil')).toBe('9683.33');
    expect(estimateFirmabilMonthly(500000, 2025, 2027, 'ladbar_hybrid')).toBe('10200.00');
    expect(estimateFirmabilMonthly(500000, 2025, 2027, 'diesel')).toBe('10675.00');
    expect(estimateFirmabilMonthly(500000, 2025, 2027, 'bensin')).toBe('11641.67');

    // 2027 older car (> 3 years: 2027 - 2023 = 4 > 3): 75 % applies ONLY to 20 % component (75 000), NOT surcharge!
    expect(estimateFirmabilMonthly(500000, 2023, 2027, 'elbil')).toBe('7600.00');
    expect(estimateFirmabilMonthly(500000, 2023, 2027, 'ladbar_hybrid')).toBe('8116.67');
    expect(estimateFirmabilMonthly(500000, 2023, 2027, 'diesel')).toBe('8591.67');
    expect(estimateFirmabilMonthly(500000, 2023, 2027, 'bensin')).toBe('9558.33');
    // Registered 2024 is 3 years old in 2027 (100 % basis), drops to 75 % in 2028 (2028 - 2024 = 4 > 3)
    expect(estimateFirmabilMonthly(500000, 2024, 2027, 'elbil')).toBe('9683.33');
    expect(estimateFirmabilMonthly(500000, 2024, 2028, 'elbil')).toBe('7600.00');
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
    expect(carFuelTypeLabel('elbil')).toBe('Elbil / hydrogen');
    expect(carFuelTypeLabel('ladbar_hybrid')).toBe('Ladbar hybrid (PHEV)');
    expect(deductionKindLabel('utleggstrekk')).toContain('Utleggstrekk');
    expect(payCodeCategoryLabel('styrehonorar')).toContain('5330');
    expect(contractTypeLabel('fast')).toBe('Fast ansettelse');
    expect(contractStatusMeta('signert')).toEqual({ label: 'Signert', tone: 'positive' });
    expect(contractStatusMeta('sendt')).toEqual({ label: 'Sendt til signering', tone: 'warning' });
  });
});

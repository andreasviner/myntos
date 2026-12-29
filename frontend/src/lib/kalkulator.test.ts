import { describe, expect, it } from 'vitest';

import {
  TAX_PARAMS_2026,
  TAX_PARAMS_2027,
  calculateEmployerCost,
  calculateEnkTax,
  calculateEnkVsAs,
  calculateHourlyRate,
  calculateMileage,
  calculateMva,
  calculatePersonalSalaryTax,
  calculateSalaryVsDividend,
  defaultCalcYear,
  roundKr,
  roundOre,
} from './kalkulator';

describe('calculateMva', () => {
  it('adds 25% Norwegian VAT accurately', () => {
    expect(calculateMva(1000, 25, 'add')).toEqual({
      net: 1000,
      vat: 250,
      gross: 1250,
      ratePercent: 25,
    });
  });

  it('extracts 25% VAT from a gross amount without float drift', () => {
    expect(calculateMva(1250, 25, 'remove')).toEqual({
      net: 1000,
      vat: 250,
      gross: 1250,
      ratePercent: 25,
    });
  });

  it('handles 15% and 12% reduced rates cleanly', () => {
    expect(calculateMva(230, 15, 'remove')).toEqual({
      net: 200,
      vat: 30,
      gross: 230,
      ratePercent: 15,
    });
    expect(calculateMva(1000, 12, 'add')).toEqual({
      net: 1000,
      vat: 120,
      gross: 1120,
      ratePercent: 12,
    });
  });
});

describe('calculateEmployerCost', () => {
  it('computes 2026 zone 1 employer cost with 12% feriepenger and 2% OTP', () => {
    const res = calculateEmployerCost({
      grossAnnualSalary: 600_000,
      agaZone: '1',
      feriepengerRate: 0.12,
      otpRate: 0.02,
    });
    expect(res.feriepenger).toBe(72_000);
    expect(res.otp).toBe(12_000);
    expect(res.agaOnSalaryAndFeriepenger).toBe(94_752);
    expect(res.agaOnOtp).toBe(1_692);
    expect(res.totalAga).toBe(96_444);
    expect(res.totalAnnualCost).toBe(780_444);
    expect(res.overheadPercent).toBe(30.1);
  });

  it('computes 0 kr AGA in zone 5 (Finnmark / Nord-Troms)', () => {
    const res = calculateEmployerCost({
      grossAnnualSalary: 500_000,
      agaZone: '5',
      feriepengerRate: 0.102,
      otpRate: 0.02,
    });
    expect(res.totalAga).toBe(0);
    expect(res.totalAnnualCost).toBe(561_000);
  });
});

describe('calculateMileage', () => {
  it('calculates Skatteetaten 3.50 kr/km tax-free rate', () => {
    const res = calculateMileage({
      km: 200,
      scheme: 'skatteetaten',
      passengers: 0,
      trailer: false,
      offRoad: false,
    });
    expect(res.total).toBe(700);
    expect(res.taxFree).toBe(700);
    expect(res.taxable).toBe(0);
    expect(res.exceedsEnkCap).toBe(false);
  });

  it('splits Statens sats (5.30 kr/km) into 3.50 tax-free and 1.80 taxable plus supplements', () => {
    const res = calculateMileage({
      km: 100,
      scheme: 'statens',
      passengers: 1,
      trailer: true,
      offRoad: false,
    });
    expect(res.ratePerKm).toBe(7.3);
    expect(res.taxFreePerKm).toBe(5.5);
    expect(res.total).toBe(730);
    expect(res.taxFree).toBe(550);
    expect(res.taxable).toBe(180);
  });

  it('flags ENK annual 6 000 km statutory cap', () => {
    const res = calculateMileage({
      km: 6000,
      scheme: 'skatteetaten',
      passengers: 0,
      trailer: false,
      offRoad: false,
    });
    expect(res.exceedsEnkCap).toBe(true);
  });

  it('applies 2027 Statens sats (5.71 kr/km -> 3.50 tax-free + 2.21 taxable)', () => {
    expect(defaultCalcYear(new Date('2026-12-23T12:00:00Z'))).toBe(2026);
    expect(defaultCalcYear(new Date('2027-01-01T12:00:00Z'))).toBe(2027);

    const res = calculateMileage({
      km: 100,
      scheme: 'statens',
      passengers: 0,
      trailer: false,
      offRoad: false,
      year: 2027,
    });
    expect(res.ratePerKm).toBe(5.71);
    expect(res.taxFreePerKm).toBe(3.5);
    expect(res.total).toBe(571);
    expect(res.taxFree).toBe(350);
    expect(res.taxable).toBe(221);
  });
});

describe('calculateSalaryVsDividend', () => {
  it('computes 2026 personal salary tax and compares salary vs dividend accurately', () => {
    expect(calculatePersonalSalaryTax(0, 2026)).toBe(0);
    const tax700k = calculatePersonalSalaryTax(700_000, 2026);
    expect(tax700k).toBeGreaterThan(170_000);
    expect(tax700k).toBeLessThan(205_000);

    const res = calculateSalaryVsDividend({
      companyBudget: 1_000_000,
      chosenSalary: 725_000,
      agaZone: '1',
    });
    // Combined corporate (22%) + dividend (37.84%) leaves 48.4848% of budget
    expect(res.allDividendCorporateTax).toBe(220_000);
    expect(res.allDividendGross).toBe(780_000);
    expect(res.allDividendNet).toBe(484_848);
    expect(res.allDividendEffectiveTaxPercent).toBe(51.5);
    // At 1 MNOK in zone 1, salary up to ~725k + dividend outperforms 100% dividend
    expect(res.mixNet).toBeGreaterThan(res.allDividendNet);
  });

  it('computes lower nominal personal salary tax in 2027 due to 7.5% trygdeavgift and higher brackets', () => {
    expect(calculatePersonalSalaryTax(700_000, 2027)).toBeLessThan(
      calculatePersonalSalaryTax(700_000, 2026),
    );
  });
});

describe('calculateHourlyRate', () => {
  it('includes AS employer on-costs and excludes them for ENK', () => {
    const asRate = calculateHourlyRate({
      targetAnnualIncome: 650_000,
      annualOverhead: 100_000,
      billableHoursPerWeek: 30,
      workingWeeksPerYear: 44,
      companyType: 'as',
      agaZone: '1',
    });
    const enkRate = calculateHourlyRate({
      targetAnnualIncome: 650_000,
      annualOverhead: 100_000,
      billableHoursPerWeek: 30,
      workingWeeksPerYear: 44,
      companyType: 'enk',
      agaZone: '1',
    });
    expect(asRate.billableHoursPerYear).toBe(1320);
    expect(asRate.employerOnCosts).toBeGreaterThan(190_000);
    expect(enkRate.employerOnCosts).toBe(0);
    expect(asRate.hourlyRateExVat).toBeGreaterThan(enkRate.hourlyRateExVat);
    expect(enkRate.hourlyRateIncVat).toBe(Math.round(enkRate.hourlyRateExVat * 1.25));
  });
});

describe('calculateEnkVsAs', () => {
  it('computes 2026 ENK tax (10.8% trygdeavgift, no minstefradrag) and compares against AS', () => {
    expect(calculateEnkTax(0, 2026)).toBe(0);
    const res = calculateEnkVsAs({ annualProfit: 800_000, agaZone: '1' });
    expect(res.enkTax).toBeGreaterThan(250_000);
    expect(res.asRetainedTax).toBe(176_000);
    expect(res.asRetainedAfterTax).toBe(624_000);
    expect(res.asNet).toBeGreaterThan(450_000);
  });

  it('computes 2027 ENK tax with 10.7% trygdeavgift and higher personfradrag/brackets', () => {
    expect(calculateEnkTax(800_000, 2027)).toBeLessThan(calculateEnkTax(800_000, 2026));
    const res2026 = calculateEnkVsAs({ annualProfit: 800_000, agaZone: '1', year: 2026 });
    const res2027 = calculateEnkVsAs({ annualProfit: 800_000, agaZone: '1', year: 2027 });
    expect(res2027.enkNet).toBeGreaterThan(res2026.enkNet);
  });
});

describe('input hardening and rounding invariants', () => {
  it('stores exact 0.3784 dividend effective rate without float drift', () => {
    expect(TAX_PARAMS_2026.dividendEffectiveRate).toBe(0.3784);
    expect(TAX_PARAMS_2027.dividendEffectiveRate).toBe(0.3784);
  });

  it('normalizes -0, NaN, Infinity, and overflow inputs across all calculators', () => {
    expect(Object.is(roundOre(-0), -0)).toBe(false);
    expect(Object.is(roundKr(-0), -0)).toBe(false);
    expect(roundOre(1.005)).toBe(1.01);
    expect(roundOre(35.855)).toBe(35.86);
    expect(roundOre(1234.565)).toBe(1234.57);
    expect(roundOre(Number.MAX_VALUE)).toBe(0);
    expect(roundOre(Number.NaN)).toBe(0);

    const mvaNeg = calculateMva(-500, -25, 'add');
    expect(mvaNeg).toEqual({ net: 0, vat: 0, gross: 0, ratePercent: 0 });
    const mvaOverflow = calculateMva(1e308, 1e9, 'add');
    expect(Number.isFinite(mvaOverflow.gross)).toBe(true);
    expect(Number.isFinite(mvaOverflow.vat)).toBe(true);
    const mvaRemoveOverflow = calculateMva(1e308, 25, 'remove');
    expect(Number.isFinite(mvaRemoveOverflow.net)).toBe(true);
    expect(Number.isFinite(mvaRemoveOverflow.vat)).toBe(true);

    const empBad = calculateEmployerCost({
      grossAnnualSalary: Number.NaN,
      agaZone: '1',
      feriepengerRate: 5,
      otpRate: 500,
    });
    expect(empBad.totalAnnualCost).toBe(0);
    const empExtreme = calculateEmployerCost({
      grossAnnualSalary: 1e308,
      agaZone: '1',
      feriepengerRate: 5,
      otpRate: 500,
    });
    expect(Number.isFinite(empExtreme.totalAnnualCost)).toBe(true);
    expect(empExtreme.otp).toBe(empExtreme.grossSalary);

    const kmBad = calculateMileage({
      km: -100,
      scheme: 'statens',
      passengers: 99,
      trailer: true,
      offRoad: true,
      year: 9999 as 2026,
    });
    expect(kmBad.total).toBe(0);
    expect(kmBad.ratePerKm).toBe(5.3 + 8 + 1 + 1);

    const hrBad = calculateHourlyRate({
      targetAnnualIncome: Number.POSITIVE_INFINITY,
      annualOverhead: -100,
      billableHoursPerWeek: 0,
      workingWeeksPerYear: -5,
      companyType: 'as',
      agaZone: '1',
    });
    expect(hrBad.billableHoursPerYear).toBe(1);
    expect(hrBad.hourlyRateExVat).toBe(0);
  });

  it('keeps mixSalaryGross + mixAga <= budget when chosenSalary hits the cap', () => {
    const res = calculateSalaryVsDividend({
      companyBudget: 101,
      chosenSalary: 101,
      agaZone: '1',
      year: 2026,
    });
    expect(res.mixSalaryGross + res.mixAga).toBeLessThanOrEqual(res.budget);
    expect(res.mixSalaryGross).toBe(res.allSalaryGross);
    expect(res.mixAga).toBe(res.allSalaryAga);
    expect(res.mixDividendGross).toBe(0);
    expect(res.mixNet).toBe(res.allSalaryNet);
  });
});

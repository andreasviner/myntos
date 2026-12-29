/**
 * Pure 2026 and 2027 Norwegian accounting calculator formulas.
 *
 * Every rate here mirrors the verified 2026 and 2027 statutory tables in
 * `backend/src/myntos/domain/lonn/` and `backend/src/myntos/domain/reise/rates.py`
 * (Skatteetaten MVA, AGA zones, personal income tax brackets, dividend upward
 * adjustment factor 1.72, and mileage rates including PM-2026-11 for 2027).
 *
 * Monetary results are rounded to integer øre before returning kroner values so
 * the UI never displays floating-point artefacts like `249.99999999999997`.
 */

export type CalculatorRateYear = 2026 | 2027;

/** Default calculator rate year: 2027 from 1 Jan 2027 onward, 2026 during 2026. */
export function defaultCalcYear(now: Date = new Date()): CalculatorRateYear {
  return now.getFullYear() >= 2027 ? 2027 : 2026;
}

export type AgaZoneCode = '1' | '1a' | '2' | '3' | '4' | '4a' | '5';

export interface AgaZoneOption {
  code: AgaZoneCode;
  rate: number;
  labelNb: string;
  labelEn: string;
}

/** Official 2026 and 2027 Norwegian employer's national insurance (AGA) zone rates (unchanged in 2027). */
export const AGA_ZONES_2026: readonly AgaZoneOption[] = [
  { code: '1', rate: 0.141, labelNb: 'Sone 1 (14,1 % – størsteparten av landet)', labelEn: 'Zone 1 (14.1% – most of Norway)' },
  { code: '1a', rate: 0.106, labelNb: 'Sone 1a (10,6 % – inntil fribeløp)', labelEn: 'Zone 1a (10.6% – up to allowance)' },
  { code: '2', rate: 0.106, labelNb: 'Sone 2 (10,6 % – distriktskommuner)', labelEn: 'Zone 2 (10.6% – rural municipalities)' },
  { code: '3', rate: 0.064, labelNb: 'Sone 3 (6,4 % – kyst/fjellkommuner)', labelEn: 'Zone 3 (6.4% – coastal/mountain municipalities)' },
  { code: '4', rate: 0.051, labelNb: 'Sone 4 (5,1 % – Nordland / deler av Troms)', labelEn: 'Zone 4 (5.1% – Nordland / parts of Troms)' },
  { code: '4a', rate: 0.079, labelNb: 'Sone 4a (7,9 % – Tromsø og Bodø)', labelEn: 'Zone 4a (7.9% – Tromsø and Bodø)' },
  { code: '5', rate: 0.0, labelNb: 'Sone 5 (0,0 % – Finnmark og Nord-Troms)', labelEn: 'Zone 5 (0.0% – Finnmark and North Troms)' },
];

export interface MileageRateSet {
  readonly taxFreePerKm: number;
  readonly statensPerKm: number;
  readonly passengerSupplementPerKm: number;
  readonly trailerSupplementPerKm: number;
  readonly offRoadSupplementPerKm: number;
  readonly enkAnnualKmCap: number;
}

export const MILEAGE_RATES_2026: MileageRateSet = {
  taxFreePerKm: 3.5,
  statensPerKm: 5.3,
  passengerSupplementPerKm: 1.0,
  trailerSupplementPerKm: 1.0,
  offRoadSupplementPerKm: 1.0,
  enkAnnualKmCap: 6000,
} as const;

/** Official 2027 mileage rates (PM-2026-11: Statens reiseregulativ rises to 5.71 kr/km). */
export const MILEAGE_RATES_2027: MileageRateSet = {
  taxFreePerKm: 3.5,
  statensPerKm: 5.71,
  passengerSupplementPerKm: 1.0,
  trailerSupplementPerKm: 1.0,
  offRoadSupplementPerKm: 1.0,
  enkAnnualKmCap: 6000,
} as const;

export const MILEAGE_RATES_BY_YEAR: Readonly<Record<CalculatorRateYear, MileageRateSet>> = {
  2026: MILEAGE_RATES_2026,
  2027: MILEAGE_RATES_2027,
};

export interface TaxYearRateParams {
  readonly year: CalculatorRateYear;
  readonly corporateRate: number;
  readonly dividendAdjustmentFactor: number;
  readonly dividendEffectiveRate: number;
  readonly alminneligRate: number;
  readonly personfradrag: number;
  readonly minstefradragRate: number;
  readonly minstefradragMax: number;
  readonly trygdeavgiftRate: number;
  readonly trygdeavgiftEnkRate: number;
  readonly trygdeavgiftFribelop: number;
  readonly trygdeavgiftPhaseInRate: number;
  readonly trinnskatt: ReadonlyArray<{ readonly from: number; readonly to: number; readonly rate: number }>;
}

/** Official 2026 personal & corporate tax constants (matching `skattetrekk.py` PARAMS_2026). */
export const TAX_PARAMS_2026: TaxYearRateParams = {
  year: 2026,
  corporateRate: 0.22,
  dividendAdjustmentFactor: 1.72,
  dividendEffectiveRate: 0.3784, // exact 0.22 * 1.72 (37.84%), avoids IEEE-754 0.37840000000000007
  alminneligRate: 0.22,
  personfradrag: 114_540,
  minstefradragRate: 0.46,
  minstefradragMax: 95_700,
  trygdeavgiftRate: 0.076,
  trygdeavgiftEnkRate: 0.108,
  trygdeavgiftFribelop: 99_650,
  trygdeavgiftPhaseInRate: 0.25,
  trinnskatt: [
    { from: 226_100, to: 318_300, rate: 0.017 },
    { from: 318_300, to: 725_050, rate: 0.04 },
    { from: 725_050, to: 980_100, rate: 0.137 },
    { from: 980_100, to: 1_467_200, rate: 0.168 },
    { from: 1_467_200, to: Number.POSITIVE_INFINITY, rate: 0.178 },
  ],
} as const;

/** Official 2027 personal & corporate tax constants (matching `skattetrekk.py` PARAMS_2027 & regjeringen.no Skattesatser 2027). */
export const TAX_PARAMS_2027: TaxYearRateParams = {
  year: 2027,
  corporateRate: 0.22,
  dividendAdjustmentFactor: 1.72,
  dividendEffectiveRate: 0.3784, // exact 0.22 * 1.72 (37.84%), avoids IEEE-754 0.37840000000000007
  alminneligRate: 0.22,
  personfradrag: 121_155,
  minstefradragRate: 0.46,
  minstefradragMax: 99_550,
  trygdeavgiftRate: 0.075,
  trygdeavgiftEnkRate: 0.107,
  trygdeavgiftFribelop: 99_650,
  trygdeavgiftPhaseInRate: 0.25,
  trinnskatt: [
    { from: 235_150, to: 331_050, rate: 0.017 },
    { from: 331_050, to: 754_050, rate: 0.04 },
    { from: 754_050, to: 1_019_300, rate: 0.137 },
    { from: 1_019_300, to: 1_525_900, rate: 0.169 },
    { from: 1_525_900, to: Number.POSITIVE_INFINITY, rate: 0.179 },
  ],
} as const;

export const TAX_PARAMS_BY_YEAR: Readonly<Record<CalculatorRateYear, TaxYearRateParams>> = {
  2026: TAX_PARAMS_2026,
  2027: TAX_PARAMS_2027,
};

/** Safe upper bounds preventing IEEE-754 overflow (`Infinity`/`NaN`) on extreme user inputs. */
const MAX_CALC_AMOUNT = 1_000_000_000_000;
const MAX_CALC_KM = 10_000_000;
const MAX_VAT_RATE_PERCENT = 1000;
const MAX_RATE_FRACTION = 1;

function clampFinite(value: number, min: number, max: number, fallback: number): number {
  if (!Number.isFinite(value)) return fallback;
  const clamped = Math.max(min, Math.min(max, value));
  return clamped === 0 ? 0 : clamped;
}

export function roundOre(value: number): number {
  if (!Number.isFinite(value)) return 0;
  // Scale epsilon with magnitude so half-cent values above 16 (e.g. 35.855)
  // do not fall below ULP and round down due to IEEE-754 representation.
  const eps = Math.max(Number.EPSILON, Math.abs(value) * Number.EPSILON);
  const scaled = (value + (value >= 0 ? eps : -eps)) * 100;
  if (!Number.isFinite(scaled)) return 0;
  const rounded = Math.round(scaled) / 100;
  return rounded === 0 ? 0 : rounded;
}

export function roundKr(value: number): number {
  if (!Number.isFinite(value)) return 0;
  const rounded = Math.round(value);
  return rounded === 0 ? 0 : rounded;
}

export function agaRateForZone(code: AgaZoneCode): number {
  return AGA_ZONES_2026.find((z) => z.code === code)?.rate ?? 0.141;
}

// ---------------------------------------------------------------------------
// 1. MVA-kalkulator
// ---------------------------------------------------------------------------

export interface MvaResult {
  net: number;
  vat: number;
  gross: number;
  ratePercent: number;
}

export function calculateMva(
  amount: number,
  ratePercent: number,
  direction: 'add' | 'remove',
): MvaResult {
  const safeAmount = clampFinite(amount, 0, MAX_CALC_AMOUNT, 0);
  const safeRate = clampFinite(ratePercent, 0, MAX_VAT_RATE_PERCENT, 0);
  const factor = safeRate / 100;

  if (direction === 'add') {
    const net = roundOre(safeAmount);
    const vat = roundOre(net * factor);
    const gross = roundOre(net + vat);
    return { net, vat, gross, ratePercent: safeRate };
  }

  const gross = roundOre(safeAmount);
  const net = roundOre(gross / (1 + factor));
  const vat = roundOre(gross - net);
  return { net, vat, gross, ratePercent: safeRate };
}

// ---------------------------------------------------------------------------
// 2. Arbeidsgiveravgift- og lønnskostnadskalkulator
// ---------------------------------------------------------------------------

export interface EmployerCostInput {
  grossAnnualSalary: number;
  agaZone: AgaZoneCode;
  feriepengerRate: number; // e.g. 0.102, 0.12, 0.143
  otpRate: number; // e.g. 0.02
}

export interface EmployerCostResult {
  grossSalary: number;
  feriepenger: number;
  otp: number;
  agaOnSalaryAndFeriepenger: number;
  agaOnOtp: number;
  totalAga: number;
  totalAnnualCost: number;
  totalMonthlyCost: number;
  overheadPercent: number;
}

export function calculateEmployerCost(input: EmployerCostInput): EmployerCostResult {
  const grossSalary = roundOre(clampFinite(input.grossAnnualSalary, 0, MAX_CALC_AMOUNT, 0));
  const agaRate = agaRateForZone(input.agaZone);
  const ferieRate = clampFinite(input.feriepengerRate, 0, MAX_RATE_FRACTION, 0.12);
  const otpRate = clampFinite(input.otpRate, 0, MAX_RATE_FRACTION, 0.02);

  const feriepenger = roundOre(grossSalary * ferieRate);
  const otp = roundOre(grossSalary * otpRate);
  const agaOnSalaryAndFeriepenger = roundOre((grossSalary + feriepenger) * agaRate);
  const agaOnOtp = roundOre(otp * agaRate);
  const totalAga = roundOre(agaOnSalaryAndFeriepenger + agaOnOtp);
  const totalAnnualCost = roundOre(grossSalary + feriepenger + otp + totalAga);
  const totalMonthlyCost = roundOre(totalAnnualCost / 12);
  const overheadPercent =
    grossSalary > 0 ? Math.round(((totalAnnualCost - grossSalary) / grossSalary) * 1000) / 10 : 0;

  return {
    grossSalary,
    feriepenger,
    otp,
    agaOnSalaryAndFeriepenger,
    agaOnOtp,
    totalAga,
    totalAnnualCost,
    totalMonthlyCost,
    overheadPercent,
  };
}

// ---------------------------------------------------------------------------
// 3. Kjøregodtgjørelsekalkulator
// ---------------------------------------------------------------------------

export interface MileageInput {
  km: number;
  scheme: 'skatteetaten' | 'statens';
  passengers: number;
  trailer: boolean;
  offRoad: boolean;
  year?: CalculatorRateYear;
}

export interface MileageResult {
  km: number;
  ratePerKm: number;
  taxFreePerKm: number;
  total: number;
  taxFree: number;
  taxable: number;
  exceedsEnkCap: boolean;
}

export function calculateMileage(input: MileageInput): MileageResult {
  const rates = MILEAGE_RATES_BY_YEAR[input.year ?? 2026] ?? MILEAGE_RATES_2026;
  const km = clampFinite(input.km, 0, MAX_CALC_KM, 0);
  const passengers = Math.floor(clampFinite(input.passengers, 0, 8, 0));
  const supplements =
    passengers * rates.passengerSupplementPerKm +
    (input.trailer ? rates.trailerSupplementPerKm : 0) +
    (input.offRoad ? rates.offRoadSupplementPerKm : 0);

  const baseRate = input.scheme === 'statens' ? rates.statensPerKm : rates.taxFreePerKm;
  const ratePerKm = roundOre(baseRate + supplements);
  const taxFreePerKm = roundOre(rates.taxFreePerKm + supplements);
  const total = roundOre(km * ratePerKm);
  const taxFree = roundOre(km * taxFreePerKm);
  const taxable = roundOre(Math.max(0, total - taxFree));

  return {
    km,
    ratePerKm,
    taxFreePerKm,
    total,
    taxFree,
    taxable,
    exceedsEnkCap: km >= rates.enkAnnualKmCap,
  };
}

// ---------------------------------------------------------------------------
// 4. Lønn vs. utbytte-kalkulator (AS, 2026–2027)
// ---------------------------------------------------------------------------

/** Approximate Norwegian personal tax on gross employment income (single, no other deductions). */
export function calculatePersonalSalaryTax(
  grossSalary: number,
  year: CalculatorRateYear = 2026,
): number {
  const income = clampFinite(grossSalary, 0, MAX_CALC_AMOUNT, 0);
  if (income === 0) return 0;

  const p = TAX_PARAMS_BY_YEAR[year] ?? TAX_PARAMS_2026;
  const minstefradrag = Math.min(income * p.minstefradragRate, p.minstefradragMax);
  const alminneligInntekt = Math.max(0, income - minstefradrag - p.personfradrag);
  const alminneligSkatt = alminneligInntekt * p.alminneligRate;

  let trygdeavgift = 0;
  if (income > p.trygdeavgiftFribelop) {
    trygdeavgift = Math.min(
      income * p.trygdeavgiftRate,
      (income - p.trygdeavgiftFribelop) * p.trygdeavgiftPhaseInRate,
    );
  }

  let trinnskatt = 0;
  for (const bracket of p.trinnskatt) {
    if (income > bracket.from) {
      trinnskatt += (Math.min(income, bracket.to) - bracket.from) * bracket.rate;
    }
  }

  return roundKr(alminneligSkatt + trygdeavgift + trinnskatt);
}

export interface SalaryVsDividendInput {
  /** Company pre-tax profit available for owner payout (before salary/AGA or corporate tax). */
  companyBudget: number;
  /** Gross annual salary taken before distributing the remainder as dividend. */
  chosenSalary: number;
  agaZone: AgaZoneCode;
  year?: CalculatorRateYear;
}

export interface SalaryVsDividendResult {
  budget: number;
  allSalaryGross: number;
  allSalaryAga: number;
  allSalaryPersonalTax: number;
  allSalaryNet: number;
  allSalaryEffectiveTaxPercent: number;
  allDividendCorporateTax: number;
  allDividendGross: number;
  allDividendPersonalTax: number;
  allDividendNet: number;
  allDividendEffectiveTaxPercent: number;
  mixSalaryGross: number;
  mixAga: number;
  mixCorporateTax: number;
  mixDividendGross: number;
  mixTotalTax: number;
  mixNet: number;
  mixEffectiveTaxPercent: number;
}

export function calculateSalaryVsDividend(input: SalaryVsDividendInput): SalaryVsDividendResult {
  const year = input.year ?? 2026;
  const budget = roundKr(clampFinite(input.companyBudget, 0, MAX_CALC_AMOUNT, 0));
  const agaRate = agaRateForZone(input.agaZone);
  const p = TAX_PARAMS_BY_YEAR[year] ?? TAX_PARAMS_2026;

  // Scenario A: 100% salary (budget = gross * (1 + agaRate))
  const allSalaryGross = roundKr(budget / (1 + agaRate));
  const allSalaryAga = Math.max(0, budget - allSalaryGross);
  const allSalaryPersonalTax = calculatePersonalSalaryTax(allSalaryGross, year);
  const allSalaryNet = Math.max(0, allSalaryGross - allSalaryPersonalTax);
  const allSalaryEffectiveTaxPercent =
    budget > 0 ? Math.round(((budget - allSalaryNet) / budget) * 1000) / 10 : 0;

  // Scenario B: 100% dividend (22% corporate tax, then 37.84% personal dividend tax, ignoring skjermingsfradrag)
  const allDividendCorporateTax = roundKr(budget * p.corporateRate);
  const allDividendGross = Math.max(0, budget - allDividendCorporateTax);
  const allDividendPersonalTax = roundKr(allDividendGross * p.dividendEffectiveRate);
  const allDividendNet = Math.max(0, allDividendGross - allDividendPersonalTax);
  const allDividendEffectiveTaxPercent =
    budget > 0 ? Math.round(((budget - allDividendNet) / budget) * 1000) / 10 : 0;

  // Scenario C: Chosen salary + remainder as dividend
  const maxPossibleSalary = allSalaryGross;
  const mixSalaryGross = roundKr(
    Math.min(maxPossibleSalary, clampFinite(input.chosenSalary, 0, MAX_CALC_AMOUNT, 0)),
  );
  // Keep `mixSalaryGross + mixAga <= budget` even when independent rounding of
  // `budget / (1 + agaRate)` and `mixSalaryGross * agaRate` differs by 1 kr.
  const mixAga =
    mixSalaryGross >= maxPossibleSalary
      ? allSalaryAga
      : Math.min(roundKr(mixSalaryGross * agaRate), Math.max(0, budget - mixSalaryGross));
  const remainingProfit = Math.max(0, budget - mixSalaryGross - mixAga);
  const mixCorporateTax = roundKr(remainingProfit * p.corporateRate);
  const mixDividendGross = Math.max(0, remainingProfit - mixCorporateTax);
  const mixSalaryTax = calculatePersonalSalaryTax(mixSalaryGross, year);
  const mixDividendTax = roundKr(mixDividendGross * p.dividendEffectiveRate);
  const mixNet = Math.max(0, mixSalaryGross - mixSalaryTax + (mixDividendGross - mixDividendTax));
  const mixTotalTax = Math.max(0, budget - mixNet);
  const mixEffectiveTaxPercent =
    budget > 0 ? Math.round((mixTotalTax / budget) * 1000) / 10 : 0;

  return {
    budget,
    allSalaryGross,
    allSalaryAga,
    allSalaryPersonalTax,
    allSalaryNet,
    allSalaryEffectiveTaxPercent,
    allDividendCorporateTax,
    allDividendGross,
    allDividendPersonalTax,
    allDividendNet,
    allDividendEffectiveTaxPercent,
    mixSalaryGross,
    mixAga,
    mixCorporateTax,
    mixDividendGross,
    mixTotalTax,
    mixNet,
    mixEffectiveTaxPercent,
  };
}

// ---------------------------------------------------------------------------
// 5. Timepriskalkulator
// ---------------------------------------------------------------------------

export interface HourlyRateInput {
  targetAnnualIncome: number;
  annualOverhead: number;
  billableHoursPerWeek: number;
  workingWeeksPerYear: number;
  companyType: 'as' | 'enk';
  agaZone: AgaZoneCode;
}

export interface HourlyRateResult {
  billableHoursPerYear: number;
  requiredAnnualRevenueExVat: number;
  hourlyRateExVat: number;
  hourlyRateIncVat: number;
  dailyRateExVat: number;
  monthlyRevenueExVat: number;
  employerOnCosts: number;
}

export function calculateHourlyRate(input: HourlyRateInput): HourlyRateResult {
  const target = clampFinite(input.targetAnnualIncome, 0, MAX_CALC_AMOUNT, 0);
  const overhead = clampFinite(input.annualOverhead, 0, MAX_CALC_AMOUNT, 0);
  const hoursPerWeek = clampFinite(input.billableHoursPerWeek, 1, 80, 30);
  const weeksPerYear = clampFinite(input.workingWeeksPerYear, 1, 52, 44);
  const billableHoursPerYear = Math.round(hoursPerWeek * weeksPerYear);

  let employerOnCosts = 0;
  if (input.companyType === 'as') {
    const cost = calculateEmployerCost({
      grossAnnualSalary: target,
      agaZone: input.agaZone,
      feriepengerRate: 0.12,
      otpRate: 0.02,
    });
    employerOnCosts = roundKr(cost.totalAnnualCost - cost.grossSalary);
  }

  const requiredAnnualRevenueExVat = roundKr(target + employerOnCosts + overhead);
  const hourlyRateExVat = roundKr(requiredAnnualRevenueExVat / billableHoursPerYear);
  const hourlyRateIncVat = roundKr(hourlyRateExVat * 1.25);
  const dailyRateExVat = roundKr(hourlyRateExVat * 7.5);
  const monthlyRevenueExVat = roundKr(requiredAnnualRevenueExVat / 12);

  return {
    billableHoursPerYear,
    requiredAnnualRevenueExVat,
    hourlyRateExVat,
    hourlyRateIncVat,
    dailyRateExVat,
    monthlyRevenueExVat,
    employerOnCosts,
  };
}

// ---------------------------------------------------------------------------
// 6. ENK eller AS-kalkulator (2026–2027)
// ---------------------------------------------------------------------------

/** Approximate Norwegian personal tax on ENK business profit (no minstefradrag). */
export function calculateEnkTax(
  annualProfit: number,
  year: CalculatorRateYear = 2026,
): number {
  const profit = clampFinite(annualProfit, 0, MAX_CALC_AMOUNT, 0);
  if (profit === 0) return 0;

  const p = TAX_PARAMS_BY_YEAR[year] ?? TAX_PARAMS_2026;
  const alminneligInntekt = Math.max(0, profit - p.personfradrag);
  const alminneligSkatt = alminneligInntekt * p.alminneligRate;

  let trygdeavgift = 0;
  if (profit > p.trygdeavgiftFribelop) {
    trygdeavgift = Math.min(
      profit * p.trygdeavgiftEnkRate,
      (profit - p.trygdeavgiftFribelop) * p.trygdeavgiftPhaseInRate,
    );
  }

  let trinnskatt = 0;
  for (const bracket of p.trinnskatt) {
    if (profit > bracket.from) {
      trinnskatt += (Math.min(profit, bracket.to) - bracket.from) * bracket.rate;
    }
  }

  return roundKr(alminneligSkatt + trygdeavgift + trinnskatt);
}

export interface EnkVsAsInput {
  annualProfit: number;
  agaZone: AgaZoneCode;
  year?: CalculatorRateYear;
}

export interface EnkVsAsResult {
  profit: number;
  enkTax: number;
  enkNet: number;
  enkEffectiveTaxPercent: number;
  asSalaryGross: number;
  asAga: number;
  asPersonalTax: number;
  asNet: number;
  asEffectiveTaxPercent: number;
  asRetainedTax: number;
  asRetainedAfterTax: number;
  netDiffAsMinusEnk: number;
}

export function calculateEnkVsAs(input: EnkVsAsInput): EnkVsAsResult {
  const year = input.year ?? 2026;
  const profit = roundKr(clampFinite(input.annualProfit, 0, MAX_CALC_AMOUNT, 0));
  const agaRate = agaRateForZone(input.agaZone);
  const p = TAX_PARAMS_BY_YEAR[year] ?? TAX_PARAMS_2026;

  const enkTax = calculateEnkTax(profit, year);
  const enkNet = Math.max(0, profit - enkTax);
  const enkEffectiveTaxPercent = profit > 0 ? Math.round((enkTax / profit) * 1000) / 10 : 0;

  // Compare taking full profit out as AS salary (with AGA) vs ENK profit
  const asSalaryGross = roundKr(profit / (1 + agaRate));
  const asAga = Math.max(0, profit - asSalaryGross);
  const asPersonalTax = calculatePersonalSalaryTax(asSalaryGross, year);
  const asNet = Math.max(0, asSalaryGross - asPersonalTax);
  const asEffectiveTaxPercent =
    profit > 0 ? Math.round(((profit - asNet) / profit) * 1000) / 10 : 0;

  // Keeping the profit inside an AS pays only 22% corporate tax until distributed
  const asRetainedTax = roundKr(profit * p.corporateRate);
  const asRetainedAfterTax = Math.max(0, profit - asRetainedTax);

  return {
    profit,
    enkTax,
    enkNet,
    enkEffectiveTaxPercent,
    asSalaryGross,
    asAga,
    asPersonalTax,
    asNet,
    asEffectiveTaxPercent,
    asRetainedTax,
    asRetainedAfterTax,
    netDiffAsMinusEnk: asNet - enkNet,
  };
}

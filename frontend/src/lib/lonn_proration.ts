/**
 * Exact integer-øre (BigInt) payroll base-salary proration for partial months.
 *
 * Mirrors backend `resolve_default_base_salary_for_employments` in
 * `domain/lonn/service/_preview_rules.py` (calendar-day proration rounded
 * half-away-from-zero to øre) so `/lonn/` prefills the exact same amount the
 * server calculates when an employee starts or ends mid-month or has multiple
 * active employments in one month.
 */

export interface ProrationEmploymentLike {
  id?: number;
  start_date: string;
  end_date: string | null;
  monthly_salary: string;
  is_primary: boolean;
}

export interface DefaultBaseSalaryResult {
  /** Canonical `"12345.67"` string matching backend Decimal output. */
  amount: string;
  /** True when at least one active salaried employment covers only part of the month. */
  prorated: boolean;
  /** Sum of full unprorated monthly salaries across active salaried employments. */
  fullMonthlySalary: string;
  /** Active calendar days in the period (meaningful when a single salaried employment is prorated). */
  activeDays: number;
  /** Total calendar days in `(year, month)`. */
  daysInMonth: number;
  /** Number of active salaried employments combined. */
  salariedCount: number;
}

/** Parse a non-negative canonical decimal string like `"50000.00"` into exact øre (BigInt). */
function parseOre(raw: string): bigint {
  const cleaned = raw.trim();
  const match = /^(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (!match) return 0n;
  const whole = BigInt(match[1] ?? '0');
  const fracRaw = match[2] ?? '';
  const fracTwo = fracRaw.padEnd(2, '0').slice(0, 2);
  let ore = whole * 100n + BigInt(fracTwo);
  if (fracRaw.length > 2 && Number(fracRaw[2]) >= 5) {
    ore += 1n;
  }
  return ore;
}

function formatOre(ore: bigint): string {
  const sign = ore < 0n ? '-' : '';
  const abs = ore < 0n ? -ore : ore;
  const whole = abs / 100n;
  const cents = String(abs % 100n).padStart(2, '0');
  return `${sign}${whole}.${cents}`;
}

/** Exact half-away-from-zero division `(num / den)` for non-negative BigInts. */
function divRoundHalfUp(num: bigint, den: bigint): bigint {
  if (den <= 0n || num <= 0n) return 0n;
  return (num * 2n + den) / (den * 2n);
}

function daysBetweenInclusive(startIso: string, endIso: string): number {
  const s = Date.parse(`${startIso}T00:00:00Z`);
  const e = Date.parse(`${endIso}T00:00:00Z`);
  if (!Number.isFinite(s) || !Number.isFinite(e) || e < s) return 0;
  return Math.round((e - s) / 86_400_000) + 1;
}

/** Return ALL employments active during `(year, month)`, primary first then by start_date. */
export function activeEmploymentsForPeriod<T extends Pick<ProrationEmploymentLike, 'start_date' | 'end_date' | 'is_primary' | 'id'>>(
  employments: readonly T[],
  year: number,
  month: number,
): T[] {
  if (!Number.isInteger(year) || !Number.isInteger(month) || month < 1 || month > 12) {
    return [];
  }
  const periodStart = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-01`;
  const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const periodEnd = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`;
  return employments
    .filter((e) => e.start_date <= periodEnd && (e.end_date === null || e.end_date >= periodStart))
    .sort((a, b) => {
      if (a.is_primary !== b.is_primary) return a.is_primary ? -1 : 1;
      if (a.start_date !== b.start_date) return a.start_date < b.start_date ? -1 : 1;
      return (a.id ?? 0) - (b.id ?? 0);
    });
}

/**
 * Compute default monthly base salary across ALL active employments in `(year, month)`,
 * prorating partial months by calendar days with exact BigInt øre rounding.
 */
export function defaultBaseSalaryForPeriod(
  employments: readonly ProrationEmploymentLike[],
  year: number,
  month: number,
): DefaultBaseSalaryResult {
  const daysInMonth =
    Number.isInteger(year) && Number.isInteger(month) && month >= 1 && month <= 12
      ? new Date(Date.UTC(year, month, 0)).getUTCDate()
      : 30;
  const active = activeEmploymentsForPeriod(employments, year, month);
  const salaried = active.filter((e) => parseOre(e.monthly_salary) > 0n);
  if (salaried.length === 0) {
    return {
      amount: '0.00',
      prorated: false,
      fullMonthlySalary: '0.00',
      activeDays: 0,
      daysInMonth,
      salariedCount: 0,
    };
  }

  const periodStart = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-01`;
  const periodEnd = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(daysInMonth).padStart(2, '0')}`;

  let totalOre = 0n;
  let fullOre = 0n;
  let anyProrated = false;
  let totalActiveDays = 0;

  for (const employment of salaried) {
    const monthlyOre = parseOre(employment.monthly_salary);
    fullOre += monthlyOre;
    const effStart = employment.start_date > periodStart ? employment.start_date : periodStart;
    const effEnd =
      employment.end_date !== null && employment.end_date < periodEnd
        ? employment.end_date
        : periodEnd;
    if (effStart === periodStart && effEnd === periodEnd) {
      totalOre += monthlyOre;
      totalActiveDays = daysInMonth;
    } else {
      const activeDays = daysBetweenInclusive(effStart, effEnd);
      totalOre += divRoundHalfUp(monthlyOre * BigInt(activeDays), BigInt(daysInMonth));
      anyProrated = true;
      totalActiveDays = activeDays;
    }
  }

  return {
    amount: formatOre(totalOre),
    prorated: anyProrated,
    fullMonthlySalary: formatOre(fullOre),
    activeDays: totalActiveDays,
    daysInMonth,
    salariedCount: salaried.length,
  };
}

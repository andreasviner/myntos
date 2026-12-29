/**
 * Client-side controller for `/kalkulator/[slug]/`.
 *
 * Extracted from `src/pages/kalkulator/[slug].astro` to keep the page modular,
 * parse numeric inputs via `parseNorwegianNumber`, and support live switching
 * between 2026 and 2027 statutory Norwegian rates.
 */

import { isEnglish, LANG_EVENT, t } from './i18n';
import {
  calculateEmployerCost,
  calculateEnkVsAs,
  calculateHourlyRate,
  calculateMileage,
  calculateMva,
  calculateSalaryVsDividend,
  defaultCalcYear,
  MILEAGE_RATES_BY_YEAR,
  TAX_PARAMS_BY_YEAR,
  type AgaZoneCode,
  type CalculatorRateYear,
} from './kalkulator';
import { parseNorwegianNumber } from './number_parse';

export function mountCalculatorPage(): void {
  const shell = document.querySelector<HTMLElement>('[data-calculator]');
  if (shell === null) return;
  const kind = shell.dataset.calculator;

  const yearSelect = document.getElementById('calc-year') as HTMLSelectElement | null;
  if (yearSelect) {
    yearSelect.value = String(defaultCalcYear());
  }

  const activeYear = (): CalculatorRateYear =>
    yearSelect?.value === '2027' ? 2027 : yearSelect?.value === '2026' ? 2026 : defaultCalcYear();

  const fmtKr = (value: number, decimals = 0): string => {
    const locale = isEnglish() ? 'en-GB' : 'nb-NO';
    const formatted = value.toLocaleString(locale, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
    return isEnglish() ? `NOK ${formatted}` : `${formatted} kr`;
  };

  const fmtNum = (value: number, decimals = 0): string => {
    const locale = isEnglish() ? 'en-GB' : 'nb-NO';
    return value.toLocaleString(locale, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  };

  const fmtPct = (value: number): string =>
    isEnglish() ? `${fmtNum(value, 1)}%` : `${fmtNum(value, 1)} %`;

  const out = (name: string): HTMLElement | null => shell.querySelector(`[data-out="${name}"]`);
  const numVal = (id: string, fallback = 0, emptyAsZero = true): number => {
    const input = document.getElementById(id) as HTMLInputElement | null;
    if (!input) return fallback;
    if (input.value.trim() === '') return emptyAsZero ? 0 : fallback;
    const parsed = parseNorwegianNumber(input.value, { decimals: 4, allowThousandsDot: false });
    return parsed !== null ? parsed : fallback;
  };
  const strVal = (id: string, fallback = ''): string => {
    const input = document.getElementById(id) as HTMLInputElement | HTMLSelectElement | null;
    return input?.value ?? fallback;
  };
  const checkedVal = (id: string): boolean =>
    Boolean((document.getElementById(id) as HTMLInputElement | null)?.checked);

  const update = (): void => {
    const year = activeYear();

    if (kind === 'mva') {
      const amount = numVal('mva-amount', 1000);
      const rate = Number(strVal('mva-rate', '25'));
      const direction = strVal('mva-direction', 'add') === 'remove' ? 'remove' : 'add';
      const res = calculateMva(amount, rate, direction);
      const primaryEl = out('mva-gross');
      const capEl = out('mva-primary-caption');
      if (direction === 'add') {
        if (primaryEl) primaryEl.textContent = fmtKr(res.gross, 2);
        if (capEl) capEl.textContent = t(`Beløp inkl. ${res.ratePercent} % mva`, `Amount incl. ${res.ratePercent}% VAT`);
      } else {
        if (primaryEl) primaryEl.textContent = fmtKr(res.net, 2);
        if (capEl) capEl.textContent = t(`Beløp eks. ${res.ratePercent} % mva`, `Amount excl. ${res.ratePercent}% VAT`);
      }
      const netEl = out('mva-net');
      const vatEl = out('mva-vat');
      const grossRowEl = out('mva-gross-row');
      if (netEl) netEl.textContent = fmtKr(res.net, 2);
      if (vatEl) vatEl.textContent = fmtKr(res.vat, 2);
      if (grossRowEl) grossRowEl.textContent = fmtKr(res.gross, 2);
    } else if (kind === 'arbeidsgiveravgift') {
      const res = calculateEmployerCost({
        grossAnnualSalary: numVal('aga-salary', 650000),
        agaZone: strVal('aga-zone', '1') as AgaZoneCode,
        feriepengerRate: Number(strVal('aga-ferie', '0.12')),
        otpRate: numVal('aga-otp', 2) / 100,
      });
      const totalEl = out('aga-total');
      const subEl = out('aga-sub');
      const grossEl = out('aga-gross');
      const ferieEl = out('aga-ferie-out');
      const otpEl = out('aga-otp-out');
      const taxEl = out('aga-tax');
      if (totalEl) totalEl.textContent = fmtKr(Math.round(res.totalAnnualCost));
      if (subEl) {
        subEl.textContent = t(
          `${fmtKr(Math.round(res.totalMonthlyCost))}/mnd (+${fmtNum(res.overheadPercent, 1)} % over bruttolønn)`,
          `${fmtKr(Math.round(res.totalMonthlyCost))}/mo (+${fmtNum(res.overheadPercent, 1)}% above gross salary)`,
        );
      }
      if (grossEl) grossEl.textContent = fmtKr(Math.round(res.grossSalary));
      if (ferieEl) ferieEl.textContent = fmtKr(Math.round(res.feriepenger));
      if (otpEl) otpEl.textContent = fmtKr(Math.round(res.otp));
      if (taxEl) taxEl.textContent = fmtKr(Math.round(res.totalAga));
    } else if (kind === 'kjoregodtgjorelse') {
      const rates = MILEAGE_RATES_BY_YEAR[year];
      const statensOpt = document.querySelector<HTMLOptionElement>('#km-scheme option[value="statens"]');
      if (statensOpt) {
        statensOpt.textContent = t(
          `Statens reiseregulativ (${fmtNum(rates.statensPerKm, 2)} kr/km i ${year})`,
          `Government travel rate (NOK ${fmtNum(rates.statensPerKm, 2)}/km in ${year})`,
        );
      }
      const res = calculateMileage({
        km: numVal('km-distance', 250),
        scheme: strVal('km-scheme', 'skatteetaten') === 'statens' ? 'statens' : 'skatteetaten',
        passengers: numVal('km-passengers', 0),
        trailer: checkedVal('km-trailer'),
        offRoad: checkedVal('km-offroad'),
        year,
      });
      const totalEl = out('km-total');
      const rateEl = out('km-rate');
      const freeEl = out('km-taxfree');
      const taxEl = out('km-taxable');
      const warnEl = out('km-enk-warn');
      if (totalEl) totalEl.textContent = fmtKr(res.total, 2);
      if (rateEl) {
        rateEl.textContent =
          res.taxable > 0
            ? t(
                `${fmtKr(res.ratePerKm, 2)}/km (${fmtKr(res.taxFreePerKm, 2)} trekkfritt)`,
                `${fmtKr(res.ratePerKm, 2)}/km (${fmtKr(res.taxFreePerKm, 2)} tax-free)`,
              )
            : t(`${fmtKr(res.ratePerKm, 2)}/km (trekkfritt)`, `${fmtKr(res.ratePerKm, 2)}/km (tax-free)`);
      }
      if (freeEl) freeEl.textContent = fmtKr(res.taxFree, 2);
      if (taxEl) taxEl.textContent = fmtKr(res.taxable, 2);
      if (warnEl) warnEl.hidden = !res.exceedsEnkCap;
    } else if (kind === 'utbytte-vs-lonn') {
      const params = TAX_PARAMS_BY_YEAR[year];
      const footEl = out('div-footnote');
      if (footEl) {
        const trygd = fmtNum(params.trygdeavgiftRate * 100, 1);
        footEl.textContent = t(
          `Beregnet etter ${year}-satser uten skjermingsfradrag og andre private fradrag (22 % selskapsskatt, 37,84 % utbytteskatt, ${year} trinnskatt og trygdeavgift ${trygd} %).`,
          `Calculated with ${year} rates excluding shield deduction and other personal deductions (22% corporate tax, 37.84% dividend tax, ${year} bracket tax, and ${trygd}% national insurance).`,
        );
      }
      const res = calculateSalaryVsDividend({
        companyBudget: numVal('div-budget', 1000000),
        chosenSalary: numVal('div-salary', 725000),
        agaZone: strVal('div-zone', '1') as AgaZoneCode,
        year,
      });
      const mixNetEl = out('div-mix-net');
      const mixEffEl = out('div-mix-eff');
      const allSalEl = out('div-all-salary');
      const allDivEl = out('div-all-dividend');
      const mixSalCostEl = out('div-mix-salary-cost');
      const mixDivGrossEl = out('div-mix-div-gross');
      if (mixNetEl) mixNetEl.textContent = fmtKr(res.mixNet);
      if (mixEffEl) {
        mixEffEl.textContent = t(
          `Samlet effektiv skatt og AGA: ${fmtNum(res.mixEffectiveTaxPercent, 1)} %`,
          `Combined effective tax and AGA: ${fmtNum(res.mixEffectiveTaxPercent, 1)}%`,
        );
      }
      if (allSalEl) {
        allSalEl.textContent = `${fmtKr(res.allSalaryNet)} (${fmtPct(res.allSalaryEffectiveTaxPercent)})`;
      }
      if (allDivEl) {
        allDivEl.textContent = `${fmtKr(res.allDividendNet)} (${fmtPct(res.allDividendEffectiveTaxPercent)})`;
      }
      if (mixSalCostEl) mixSalCostEl.textContent = fmtKr(res.mixSalaryGross + res.mixAga);
      if (mixDivGrossEl) mixDivGrossEl.textContent = fmtKr(res.mixDividendGross);
    } else if (kind === 'enk-eller-as') {
      const params = TAX_PARAMS_BY_YEAR[year];
      const trygdWage = fmtNum(params.trygdeavgiftRate * 100, 1);
      const trygdEnk = fmtNum(params.trygdeavgiftEnkRate * 100, 1);
      const footEl = out('ea-footnote');
      if (footEl) {
        footEl.textContent = t(
          `Sammenligner ENK (${trygdEnk} % trygdeavgift i ${year}, uten minstefradrag) mot AS når hele overskuddet tas ut som lønn (${trygdWage} % trygdeavgift + AGA), samt sparing i AS etter 22 % selskapsskatt.`,
          `Compares ENK (${trygdEnk}% national insurance in ${year}, no minstefradrag) against AS taking 100% as salary (${trygdWage}% national insurance + AGA), plus retaining profit in an AS after 22% corporate tax.`,
        );
      }
      const outLabelEl = out('ea-output-label');
      if (outLabelEl) {
        outLabelEl.textContent = t(
          `Netto utbetalt ved 100 % uttak (${year})`,
          `Net take-home pay at 100% payout (${year})`,
        );
      }
      const enkLabelEl = out('ea-enk-label');
      if (enkLabelEl) {
        enkLabelEl.textContent = t(
          `ENK: netto etter skatt (${trygdEnk} % trygdeavgift)`,
          `ENK: net after tax (${trygdEnk}% national insurance)`,
        );
      }
      const res = calculateEnkVsAs({
        annualProfit: numVal('ea-profit', 800000),
        agaZone: strVal('ea-zone', '1') as AgaZoneCode,
        year,
      });
      const asPrimaryEl = out('ea-as-net');
      const diffEl = out('ea-diff');
      const enkNetEl = out('ea-enk-net');
      const asNetEl = out('ea-as-salary-net');
      const asGrossEl = out('ea-as-gross');
      const asRetEl = out('ea-as-retained');
      if (asPrimaryEl) asPrimaryEl.textContent = fmtKr(res.asNet);
      if (diffEl) {
        const absDiff = Math.abs(res.netDiffAsMinusEnk);
        diffEl.textContent =
          res.netDiffAsMinusEnk >= 0
            ? t(
                `AS gir ${fmtKr(absDiff)} mer utbetalt enn ENK i denne sonen`,
                `AS yields ${fmtKr(absDiff)} more take-home pay than ENK in this zone`,
              )
            : t(
                `ENK gir ${fmtKr(absDiff)} mer ved 100 % uttak; AS gir 22 % skatt på spart overskudd`,
                `ENK yields ${fmtKr(absDiff)} more at 100% payout; AS taxes retained profit at 22%`,
              );
      }
      if (enkNetEl) {
        enkNetEl.textContent = `${fmtKr(res.enkNet)} (${fmtPct(res.enkEffectiveTaxPercent)})`;
      }
      if (asNetEl) {
        asNetEl.textContent = `${fmtKr(res.asNet)} (${fmtPct(res.asEffectiveTaxPercent)})`;
      }
      if (asGrossEl) asGrossEl.textContent = `${fmtKr(res.asSalaryGross)} + ${fmtKr(res.asAga)}`;
      if (asRetEl) asRetEl.textContent = fmtKr(res.asRetainedAfterTax);
    } else if (kind === 'timepris') {
      const companyType = strVal('hr-company', 'as') === 'enk' ? 'enk' : 'as';
      const zoneWrap = shell.querySelector<HTMLElement>('[data-hr-zone-wrap]');
      if (zoneWrap) zoneWrap.hidden = companyType !== 'as';
      const res = calculateHourlyRate({
        targetAnnualIncome: numVal('hr-income', 700000),
        annualOverhead: numVal('hr-overhead', 80000),
        billableHoursPerWeek: numVal('hr-hours', 30, false),
        workingWeeksPerYear: numVal('hr-weeks', 44, false),
        companyType,
        agaZone: strVal('hr-zone', '1') as AgaZoneCode,
      });
      const exEl = out('hr-exvat');
      const incEl = out('hr-incvat');
      const dayEl = out('hr-day');
      const billEl = out('hr-billable');
      const annEl = out('hr-annual');
      const monEl = out('hr-monthly');
      if (exEl) exEl.textContent = t(`${fmtKr(res.hourlyRateExVat)}/t`, `${fmtKr(res.hourlyRateExVat)}/hr`);
      if (incEl) {
        incEl.textContent = t(
          `${fmtKr(res.hourlyRateIncVat)}/t inkl. 25 % mva`,
          `${fmtKr(res.hourlyRateIncVat)}/hr incl. 25% VAT`,
        );
      }
      if (dayEl) dayEl.textContent = fmtKr(res.dailyRateExVat);
      if (billEl) {
        billEl.textContent = t(
          `${fmtNum(res.billableHoursPerYear)} timer`,
          `${fmtNum(res.billableHoursPerYear)} hours`,
        );
      }
      if (annEl) annEl.textContent = fmtKr(res.requiredAnnualRevenueExVat);
      if (monEl) monEl.textContent = fmtKr(res.monthlyRevenueExVat);
    }
  };

  shell.addEventListener('input', update);
  shell.addEventListener('change', update);
  document.addEventListener(LANG_EVENT, update);
  update();
}

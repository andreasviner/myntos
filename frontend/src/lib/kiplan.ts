/**
 * What /planer/ says about a company's KI subscription, weekly quota (%),
 * invoices, and legacy Mollie checkout return.
 *
 * Kept out of the page so every sentence can be unit-tested: they carry dates,
 * weekly quota percentages, and billing terms that must match the backend.
 */

import { KI_PLANS, planPrice, type PrintedKiPlan } from '../data/kiplaner';
import type { KiBillingInterval, KiBillingInvoice, KiPeriod, KiStatus } from './api';
import { t } from './i18n';
import { formatLevelList } from './kibackend';
import { formatDay, formatPercent } from './kiinput';

/** What the page says when the browser comes back from Mollie. */
export interface PurchaseOutcome {
  text: string;
  tone: 'ok' | 'error';
  /** False while Mollie has not decided yet, so the page asks again. */
  settled: boolean;
}

/** Said when Mollie still had not decided after the page stopped asking. */
export const STILL_OPEN =
  'Mollie har ikke bekreftet betalingen ennå. Måneden kommer på plass av seg selv når de gjør ' +
  'det. Last siden på nytt om litt.';

const TEST_NOTE = ' Betalt i testmodus: ingen penger er trukket.';

function fromDay(iso: string | null, now: Date): string {
  const day = formatDay(iso);
  return day !== '' && day === formatDay(now.toISOString()) ? 'fra i dag' : `fra ${day}`;
}

export function purchaseOutcome(period: KiPeriod, now: Date = new Date()): PurchaseOutcome {
  switch (period.status) {
    case 'paid':
      return {
        text:
          `${period.plan_name} er betalt, og gjelder ${fromDay(period.starts_at, now)} til ` +
          `${formatDay(period.ends_at)}.${period.test ? TEST_NOTE : ''}`,
        tone: 'ok',
        settled: true,
      };
    case 'open':
      return {
        text: 'Venter på at Mollie bekrefter betalingen …',
        tone: 'ok',
        settled: false,
      };
    case 'canceled':
      return { text: 'Du avbrøt betalingen, og ingenting er trukket.', tone: 'error', settled: true };
    case 'expired':
      return {
        text: 'Betalingen ble ikke fullført i tide, og ingenting er trukket. Prøv igjen under.',
        tone: 'error',
        settled: true,
      };
    case 'failed':
      return {
        text: 'Betalingen gikk ikke gjennom, og ingenting er trukket. Prøv igjen under.',
        tone: 'error',
        settled: true,
      };
  }
}

export function returnedReference(search: string): string | null {
  const value = new URLSearchParams(search).get('betaling');
  return value !== null && /^[A-Za-z0-9_-]{8,64}$/.test(value) ? value : null;
}

/** Headline line for the company's current KI plan and weekly quota (%). */
export function monthLine(status: KiStatus): string {
  const sub = status.subscription;
  const weekly = status.weekly;
  if (sub !== null && weekly !== null) {
    const resetDay = formatDay(weekly.resets_at);
    const periodEnd = formatDay(sub.current_period_end);
    const subInterval: KiBillingInterval = sub.billing_interval === 'yearly' ? 'yearly' : 'monthly';
    const intervalTag =
      subInterval === 'yearly' ? t(' (årsplan)', ' (yearly plan)') : '';
    const renewal = sub.cancel_at_period_end
      ? ` Avsluttes ${periodEnd}.`
      : sub.current_period_interval === 'yearly' && subInterval === 'monthly'
        ? t(
            ` Årsperioden løper til ${periodEnd}, deretter månedlig fakturering.`,
            ` Yearly period runs until ${periodEnd}, then monthly billing.`,
          )
        : ` Neste fakturaperiode starter ${periodEnd}.`;
    if (weekly.remaining_percent <= 0) {
      return (
        `${sub.plan_name}${intervalTag}: ukekvoten er brukt opp (0 % igjen). ` +
        `«Lite» svarer til mandag ${resetDay}.${renewal}`
      );
    }
    return (
      `${sub.plan_name}${intervalTag}: ${formatPercent(weekly.remaining_percent)} igjen denne uken ` +
      `(nullstilles mandag ${resetDay}).${renewal}`
    );
  }

  const current = status.current;
  if (current === null) {
    const custom = status.custom_backend ?? null;
    if (custom !== null && custom.enabled && custom.levels.length > 0) {
      const covered = formatLevelList(custom.levels);
      const source = custom.provider === 'loynd' ? 'din egen Løynd-nøkkel' : 'egen KI-backend';
      return `Selskapet bruker ${source} for ${covered} (uten KI-plan i Myntos).`;
    }
    return 'Selskapet har ingen KI-plan nå. «Lite» er alltid med, uten grense.';
  }
  const until = formatDay(current.ends_at);
  const test = current.test ? TEST_NOTE : '';
  if (weekly !== null && weekly.remaining_percent <= 0 && current.remaining_percent > 0) {
    return (
      `${current.plan_name}: ukekvoten er brukt opp (0 % igjen). ` +
      `«Lite» svarer til mandag ${formatDay(weekly.resets_at)}.${test}`
    );
  }
  if (current.remaining_percent <= 0) {
    return (
      `${current.plan_name}: kvoten for måneden er brukt opp (0 % igjen). ` +
      `«Lite» svarer til måneden er over, ${until}.${test}`
    );
  }
  if (weekly !== null) {
    return (
      `${current.plan_name}: ${formatPercent(weekly.remaining_percent)} igjen denne uken ` +
      `(nullstilles mandag ${formatDay(weekly.resets_at)}), til ${until}.${test}`
    );
  }
  return `${current.plan_name}: ${formatPercent(current.remaining_percent)} igjen, til ${until}.${test}`;
}

/** Months already paid for (Mollie) that have not started, or null when none. */
export function nextLine(status: KiStatus): string | null {
  const [first, ...rest] = status.upcoming;
  if (first === undefined) return null;
  if (rest.length === 0) {
    return `Neste måned er betalt: ${first.plan_name}, fra ${formatDay(first.starts_at)}.`;
  }
  return `${rest.length + 1} måneder til er betalt. Den første starter ${formatDay(first.starts_at)}.`;
}

function lastPaidEnd(status: KiStatus): string | null {
  const months = [status.current, ...status.upcoming].filter(
    (period): period is KiPeriod => period !== null && period.ends_at !== null,
  );
  const last = months[months.length - 1];
  return last === undefined ? null : last.ends_at;
}

/** Whether the owner can activate or switch a monthly invoiced subscription. */
export function mayManageSubscription(status: KiStatus): boolean {
  return status.subscription_available && status.can_manage_subscription && status.ki_enabled;
}

/** Whether the plan action buttons are shown (monthly subscription or legacy Mollie). */
export function mayBuy(status: KiStatus): boolean {
  return status.plans_on_sale && status.can_buy && status.ki_enabled;
}

/** The line under the plans explaining billing, permissions, or KI-off state. */
export function buyNote(status: KiStatus, companyName: string): string {
  if (!status.plans_on_sale) return 'KI-planer tilbys ikke i denne installasjonen av Myntos.';
  if (!status.can_buy) return `Bare eieren av ${companyName} kan velge eller endre en KI-plan.`;
  if (!status.ki_enabled) {
    const end = status.subscription?.current_period_end ?? status.current?.ends_at ?? null;
    const running =
      end === null ? '' : ` Perioden som allerede løper, varer til ${formatDay(end)}.`;
    return `KI er slått av for ${companyName}. Slå på KI under Innstillinger for selskapet før du velger en plan.${running}`;
  }
  if (status.subscription_available) {
    if (status.is_billing_company === true) {
      return (
        `${companyName} er faktureringsselskapet i denne installasjonen. ` +
        'Du kan velge, bytte og teste planer fritt, uten at det utstedes faktura eller sendes EHF.'
      );
    }
    const sub = status.subscription;
    if (sub !== null && sub.cancel_at_period_end) {
      return (
        `Abonnementet for ${companyName} er sagt opp og avsluttes ${formatDay(sub.current_period_end)}. ` +
        'Velger du samme eller rimeligere plan nå, fortsetter abonnementet uten ny faktura før neste periode.'
      );
    }
    if (sub !== null) {
      return (
        `Du kan bytte plan når som helst for ${companyName}. Oppgraderer du midt i en måned, ` +
        'faktureres mellomlegget med en gang og den høyere ukekvoten gjelder umiddelbart. ' +
        `Bytter du til en rimeligere plan, koster det 0 kr nå og ny pris gjelder fra ${formatDay(sub.current_period_end)}.`
      );
    }
    return (
      `Velger du en plan for ${companyName}, åpnes en avtaleoversikt du bekrefter før noe aktiveres. ` +
      'Første månedsfaktura sendes som EHF (når selskapet mottar EHF) og som PDF på e-post.'
    );
  }
  const end = lastPaidEnd(status);
  if (end !== null) {
    return (
      `En måned du kjøper nå, gjelder ${companyName} og starter ${formatDay(end)}, ` +
      `når den dere har betalt for er over.`
    );
  }
  return `En måned du kjøper nå, gjelder ${companyName} og starter når betalingen er gjennomført.`;
}

/** Human-readable Norwegian delivery status for one KI invoice row. */
export function deliveryLabel(invoice: KiBillingInvoice): string {
  if (invoice.delivery_status === 'failed') return 'Sending feilet (PDF klar her)';
  if (invoice.delivery_method === 'ehf') {
    return invoice.delivery_status === 'delivered' ? 'Levert som EHF' : 'Sendt som EHF';
  }
  if (invoice.delivery_method === 'email') return 'Sendt på e-post';
  return 'Klar for nedlasting';
}

/** Parse a NOK decimal string ("149.00", "61.25") into exact integer øre (no floats). */
export function parseOre(amount: string): number {
  const cleaned = amount.trim().replace(',', '.');
  const match = /^(-)?(\d+)(?:\.(\d+))?$/.exec(cleaned);
  if (match === null) return 0;
  const sign = match[1] === '-' ? -1 : 1;
  const kroner = Number.parseInt(match[2] ?? '0', 10);
  const frac = (match[3] ?? '').padEnd(2, '0').slice(0, 2);
  const ore = Number.parseInt(frac, 10);
  return sign * (kroner * 100 + ore);
}

/** Add 25 % Norwegian VAT to an exact integer øre amount, rounded half-up to whole øre. */
export function addVatOre(exclVatOre: number): number {
  if (exclVatOre <= 0) return 0;
  return Math.floor((exclVatOre * 125 + 50) / 100);
}

const EN_PLAN_NAMES: Readonly<Record<string, string>> = {
  'KI Start': 'AI Start',
  'KI Pluss': 'AI Plus',
  'KI Pro': 'AI Pro',
  'KI Ekspert': 'AI Expert',
};

function enPlanName(name: string): string {
  return Object.hasOwn(EN_PLAN_NAMES, name) ? EN_PLAN_NAMES[name]! : name;
}

/** Format a decimal NOK string ("539.00", "673.75") for English copy ("NOK 539", "NOK 673.75"). */
function planPriceEn(amount: string): string {
  const [rawWhole = '0', frac] = amount.replace(/\.00$/, '').split('.');
  const whole = rawWhole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return frac === undefined ? `NOK ${whole}` : `NOK ${whole}.${frac}`;
}

/** Format non-negative integer øre as «100 kr» or «437,50 kr». */
export function formatOreKr(ore: number): string {
  const abs = Math.abs(ore);
  const kroner = Math.floor(abs / 100);
  const rest = abs % 100;
  const whole = kroner.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  return rest === 0 ? `${whole} kr` : `${whole},${String(rest).padStart(2, '0')} kr`;
}

/** Format non-negative integer øre for English copy as «NOK 100» or «NOK 437.50». */
function formatOreNok(ore: number): string {
  const abs = Math.abs(ore);
  const kroner = Math.floor(abs / 100);
  const rest = abs % 100;
  const whole = kroner.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return rest === 0 ? `NOK ${whole}` : `NOK ${whole}.${String(rest).padStart(2, '0')}`;
}

/** Format signed integer øre with «+» or Unicode minus «−». */
export function formatSignedOreKr(ore: number): string {
  if (ore > 0) return `+${formatOreKr(ore)}`;
  if (ore < 0) return `−${formatOreKr(ore)}`;
  return '0 kr';
}

/** Whole calendar day index in Europe/Oslo (exact, DST-safe). */
function osloDayNumber(input: string | Date): number {
  const date = typeof input === 'string' ? new Date(input) : input;
  if (Number.isNaN(date.getTime())) return 0;
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Europe/Oslo',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date);
  const year = Number(parts.find((p) => p.type === 'year')?.value ?? '1970');
  const month = Number(parts.find((p) => p.type === 'month')?.value ?? '1');
  const day = Number(parts.find((p) => p.type === 'day')?.value ?? '1');
  return Math.floor(Date.UTC(year, month - 1, day) / 86_400_000);
}

/** Exact integer half-up pro-rata calculation in øre (zero float drift). */
export function prorateOre(fullOre: number, remainingDays: number, totalDays: number): number {
  if (fullOre <= 0 || remainingDays <= 0 || totalDays <= 0) return 0;
  if (remainingDays >= totalDays) return fullOre;
  return Math.floor((fullOre * remainingDays * 2 + totalDays) / (2 * totalDays));
}

export type PlanChangeKind = 'new' | 'upgrade' | 'downgrade' | 'reactivate' | 'same' | 'interval';

/** Exact pricing delta and agreement copy for choosing ``plan`` given ``status``. */
export interface PlanChangeQuote {
  kind: PlanChangeKind;
  interval: KiBillingInterval;
  isBillingCompany: boolean;
  monthlyDeltaExclOre: number | null;
  dueNowExclOre: number;
  dueNowInclOre: number;
  /** Pill shown on non-active plan cards when another plan is active (e.g. «+100 kr / md»). */
  cardDeltaBadge: string | null;
  /** Clarifying line under the price on the plan card when another plan is active. */
  cardDeltaNote: string | null;
  /** Label on the plan card's action button. */
  buttonLabel: string;
  /** Heading inside the contract confirmation dialog. */
  dialogTitle: string;
  /** «Faktureres nå» row inside the confirmation dialog. */
  dueNowLine: string;
  /** «Videre» row inside the confirmation dialog. */
  monthlyLine: string;
  /** Primary submit button inside the confirmation dialog (explicit payment obligation). */
  confirmButtonLabel: string;
}

/**
 * Compute exact price differences (relative to any running subscription) and
 * Norwegian agreement summary text for a candidate plan and billing interval.
 */
export function planChangeQuote(
  plan: PrintedKiPlan,
  status: KiStatus,
  interval: KiBillingInterval = 'monthly',
  now: Date = new Date(),
): PlanChangeQuote {
  const sub = status.subscription;
  const isBillingCompany = status.is_billing_company === true;
  const isYearly = interval === 'yearly';
  const targetMonthlyExclOre = parseOre(plan.priceExclVat);
  const targetYearlyExclOre = parseOre(plan.yearlyPriceExclVat);
  const targetExclStr = isYearly ? plan.yearlyPriceExclVat : plan.priceExclVat;
  const targetInclStr = isYearly ? plan.yearlyPriceInclVat : plan.priceInclVat;
  const targetExclOre = isYearly ? targetYearlyExclOre : targetMonthlyExclOre;
  const targetInclOre = parseOre(targetInclStr);
  const unitShort = isYearly ? t('/ år', '/ yr') : t('/ md', '/ mo');
  const unitSuffix = isYearly ? t('/år', '/yr') : t('/md', '/mo');
  const enName = enPlanName(plan.name);

  if (sub === null) {
    return {
      kind: 'new',
      interval,
      isBillingCompany,
      monthlyDeltaExclOre: null,
      dueNowExclOre: isBillingCompany ? 0 : targetExclOre,
      dueNowInclOre: isBillingCompany ? 0 : targetInclOre,
      cardDeltaBadge: null,
      cardDeltaNote: null,
      buttonLabel: `Velg ${plan.name}`,
      dialogTitle: isYearly
        ? t(`Bekreft ${plan.name} (årlig)`, `Confirm ${enName} (yearly)`)
        : `Bekreft ${plan.name}`,
      dueNowLine: isBillingCompany
        ? '0 kr (ingen faktura)'
        : `${planPrice(targetExclStr)} eks. mva (${planPrice(targetInclStr)} inkl. mva)`,
      monthlyLine: isBillingCompany
        ? isYearly
          ? t('0 kr / år (ingen faktura)', 'NOK 0 / yr (no invoice)')
          : '0 kr / md (ingen faktura)'
        : isYearly
          ? t(
              `${planPrice(targetExclStr)} / år eks. mva (${planPrice(targetInclStr)} inkl. mva, 1 mnd gratis)`,
              `${planPriceEn(targetExclStr)} / yr excl. VAT (${planPriceEn(targetInclStr)} incl. VAT, 1 month free)`,
            )
          : `${planPrice(plan.priceExclVat)} / md eks. mva (${planPrice(plan.priceInclVat)} inkl. mva)`,
      confirmButtonLabel: isBillingCompany
        ? `Aktiver ${plan.name}`
        : isYearly
          ? t(
              `Bekreft årsbestilling (${planPrice(targetInclStr)}/år inkl. mva)`,
              `Confirm yearly order (${planPriceEn(targetInclStr)}/yr incl. VAT)`,
            )
          : `Bekreft bestilling (${planPrice(plan.priceInclVat)}/md inkl. mva)`,
    };
  }

  const nextPeriodDay = formatDay(sub.current_period_end);
  const subInterval: KiBillingInterval = sub.billing_interval === 'yearly' ? 'yearly' : 'monthly';
  const periodIsYearly =
    sub.current_period_interval === 'yearly' ||
    osloDayNumber(sub.current_period_end) - osloDayNumber(sub.current_period_start) >= 300;
  const currentPlan = KI_PLANS.find((p) => p.code === sub.plan);
  const currentMonthlyExclOre =
    currentPlan !== undefined ? parseOre(currentPlan.priceExclVat) : parseOre(sub.price_excl_vat);
  const currentYearlyExclOre =
    currentPlan !== undefined
      ? parseOre(currentPlan.yearlyPriceExclVat)
      : parseOre(sub.price_excl_vat);
  const monthlyDeltaExclOre = targetMonthlyExclOre - currentMonthlyExclOre;

  // Same plan AND same renewal interval.
  if (sub.plan === plan.code && subInterval === interval) {
    if (sub.cancel_at_period_end) {
      return {
        kind: 'reactivate',
        interval,
        isBillingCompany,
        monthlyDeltaExclOre: 0,
        dueNowExclOre: 0,
        dueNowInclOre: 0,
        cardDeltaBadge: null,
        cardDeltaNote: `0 kr nå, fortsetter etter ${nextPeriodDay}`,
        buttonLabel: 'Fortsett abonnementet',
        dialogTitle: `Fortsett ${plan.name}`,
        dueNowLine: isBillingCompany ? '0 kr (ingen faktura)' : '0 kr nå',
        monthlyLine: isBillingCompany
          ? `0 kr ${unitShort} (ingen faktura)`
          : `${planPrice(targetExclStr)} ${unitShort} eks. mva fra ${nextPeriodDay}`,
        confirmButtonLabel: isBillingCompany
          ? `Fortsett ${plan.name}`
          : `Fortsett abonnement (${planPrice(targetInclStr)}${unitSuffix} fra ${nextPeriodDay})`,
      };
    }
    return {
      kind: 'same',
      interval,
      isBillingCompany,
      monthlyDeltaExclOre: 0,
      dueNowExclOre: 0,
      dueNowInclOre: 0,
      cardDeltaBadge: null,
      cardDeltaNote: null,
      buttonLabel: plan.name,
      dialogTitle: plan.name,
      dueNowLine: '0 kr nå',
      monthlyLine: `${planPrice(targetExclStr)} ${unitShort} eks. mva (${planPrice(targetInclStr)} inkl. mva)`,
      confirmButtonLabel: `Bekreft ${plan.name}`,
    };
  }

  // Active monthly period switching to yearly: starts a fresh 12-month period today
  // with unused days of the running monthly invoice credited pro-rata.
  if (!periodIsYearly && isYearly) {
    const totalDays = Math.max(
      osloDayNumber(sub.current_period_end) - osloDayNumber(sub.current_period_start),
      1,
    );
    const remainingDays = Math.max(
      Math.min(osloDayNumber(sub.current_period_end) - osloDayNumber(now), totalDays),
      0,
    );
    const billedOre =
      sub.billed_excl_vat !== undefined ? parseOre(sub.billed_excl_vat) : parseOre(sub.price_excl_vat);
    const rawCredit = billedOre > 0 ? prorateOre(billedOre, remainingDays, totalDays) : 0;
    const creditOre = Math.min(rawCredit, Math.max(0, targetYearlyExclOre - 1));
    const dueNowExclOre = isBillingCompany ? 0 : Math.max(1, targetYearlyExclOre - creditOre);
    const dueNowInclOre = isBillingCompany ? 0 : addVatOre(dueNowExclOre);
    const isUpgrade = targetMonthlyExclOre > currentMonthlyExclOre;

    return {
      kind: isUpgrade ? 'upgrade' : 'interval',
      interval,
      isBillingCompany,
      monthlyDeltaExclOre,
      dueNowExclOre,
      dueNowInclOre,
      cardDeltaBadge: t('1 mnd gratis', '1 month free'),
      cardDeltaNote: isBillingCompany
        ? t('Årsplan (ingen faktura)', 'Yearly plan (no invoice)')
        : creditOre > 0
          ? t(
              `${formatOreKr(dueNowExclOre)} eks. mva nå (fratrukket ${formatOreKr(creditOre)} for ubrukt måned)`,
              `${formatOreNok(dueNowExclOre)} excl. VAT now (minus ${formatOreNok(creditOre)} unused month credit)`,
            )
          : t(
              `${formatOreKr(dueNowExclOre)} eks. mva (${formatOreKr(dueNowInclOre)} med mva) for 12 mnd`,
              `${formatOreNok(dueNowExclOre)} excl. VAT (${formatOreNok(dueNowInclOre)} incl. VAT) for 12 mo`,
            ),
      buttonLabel: isUpgrade
        ? t(`Oppgrader til ${plan.name} (årlig)`, `Upgrade to ${enName} (yearly)`)
        : t(`Bytt til ${plan.name} (årlig)`, `Switch to ${enName} (yearly)`),
      dialogTitle: isUpgrade
        ? t(`Oppgrader til ${plan.name} (årlig)`, `Upgrade to ${enName} (yearly)`)
        : t(`Bytt til årsbetaling (${plan.name})`, `Switch to yearly billing (${enName})`),
      dueNowLine: isBillingCompany
        ? '0 kr (ingen faktura)'
        : creditOre > 0
          ? t(
              `${formatOreKr(dueNowExclOre)} eks. mva (${formatOreKr(dueNowInclOre)} inkl. mva) etter ${formatOreKr(creditOre)} fradrag for ubrukt måned`,
              `${formatOreNok(dueNowExclOre)} excl. VAT (${formatOreNok(dueNowInclOre)} incl. VAT) after ${formatOreNok(creditOre)} unused-month credit`,
            )
          : `${formatOreKr(dueNowExclOre)} eks. mva (${formatOreKr(dueNowInclOre)} inkl. mva)`,
      monthlyLine: isBillingCompany
        ? t('0 kr / år (ingen faktura)', 'NOK 0 / yr (no invoice)')
        : t(
            `${planPrice(plan.yearlyPriceExclVat)} / år eks. mva (${planPrice(plan.yearlyPriceInclVat)} inkl. mva, 1 mnd gratis)`,
            `${planPriceEn(plan.yearlyPriceExclVat)} / yr excl. VAT (${planPriceEn(plan.yearlyPriceInclVat)} incl. VAT, 1 month free)`,
          ),
      confirmButtonLabel: isBillingCompany
        ? t(`Aktiver ${plan.name} (årlig)`, `Activate ${enName} (yearly)`)
        : t(
            `Bekreft årsabonnement (${formatOreKr(dueNowInclOre)} inkl. mva nå)`,
            `Confirm yearly plan (${formatOreNok(dueNowInclOre)} incl. VAT now)`,
          ),
    };
  }

  // Same plan inside a prepaid yearly period switching next renewal to monthly (or back to yearly).
  if (sub.plan === plan.code && periodIsYearly && subInterval !== interval) {
    return {
      kind: 'interval',
      interval,
      isBillingCompany,
      monthlyDeltaExclOre: 0,
      dueNowExclOre: 0,
      dueNowInclOre: 0,
      cardDeltaBadge: isYearly ? t('Årlig fornyelse', 'Yearly renewal') : t('Månedlig fra fornyelse', 'Monthly at renewal'),
      cardDeltaNote: isBillingCompany
        ? t('0 kr nå (ingen faktura)', 'NOK 0 now (no invoice)')
        : t(`0 kr nå, ${isYearly ? 'årlig' : 'månedlig'} fra ${nextPeriodDay}`, `NOK 0 now, ${isYearly ? 'yearly' : 'monthly'} from ${nextPeriodDay}`),
      buttonLabel: isYearly
        ? t(`Behold ${plan.name} årlig`, `Keep ${enName} yearly`)
        : t('Bytt til månedlig ved fornyelse', 'Switch to monthly at renewal'),
      dialogTitle: isYearly
        ? t(`Forny ${plan.name} årlig`, `Renew ${enName} yearly`)
        : t(`Bytt til månedlig (${plan.name})`, `Switch to monthly (${enName})`),
      dueNowLine: isBillingCompany ? '0 kr (ingen faktura)' : '0 kr nå',
      monthlyLine: isBillingCompany
        ? `0 kr ${unitShort} (ingen faktura)`
        : `${planPrice(targetExclStr)} ${unitShort} eks. mva (${planPrice(targetInclStr)} inkl. mva) fra ${nextPeriodDay}`,
      confirmButtonLabel: isBillingCompany
        ? t('Bekreft endring', 'Confirm change')
        : t(`Bekreft bytte (0 kr nå)`, `Confirm switch (NOK 0 now)`),
    };
  }

  // Tier upgrade inside running monthly OR yearly period.
  if (targetMonthlyExclOre > currentMonthlyExclOre) {
    let diffNowExclOre: number;
    if (periodIsYearly) {
      const fullDiffOre = Math.max(0, targetYearlyExclOre - currentYearlyExclOre);
      const totalDays = Math.max(
        osloDayNumber(sub.current_period_end) - osloDayNumber(sub.current_period_start),
        1,
      );
      const remainingDays = Math.max(
        Math.min(osloDayNumber(sub.current_period_end) - osloDayNumber(now), totalDays),
        1,
      );
      diffNowExclOre = prorateOre(fullDiffOre, remainingDays, totalDays);
    } else {
      const billedOre =
        sub.billed_excl_vat !== undefined ? parseOre(sub.billed_excl_vat) : currentMonthlyExclOre;
      const coveredOre = Math.max(billedOre, currentMonthlyExclOre);
      diffNowExclOre = Math.max(0, targetMonthlyExclOre - coveredOre);
    }
    const diffNowInclOre = addVatOre(diffNowExclOre);
    const dueNowExclOre = isBillingCompany ? 0 : diffNowExclOre;
    const dueNowInclOre = isBillingCompany ? 0 : diffNowInclOre;

    const deltaForBadge = isYearly ? targetYearlyExclOre - currentYearlyExclOre : monthlyDeltaExclOre;
    const cardDeltaBadge = `${formatSignedOreKr(deltaForBadge)} ${unitShort}`;
    const cardDeltaNote = isBillingCompany
      ? `${formatSignedOreKr(deltaForBadge)} ${unitShort} (ingen faktura)`
      : dueNowExclOre > 0
        ? `+${formatOreKr(dueNowExclOre)} eks. mva (+${formatOreKr(dueNowInclOre)} med mva) nå`
        : `0 kr ekstra nå, ny pris fra ${nextPeriodDay}`;

    const buttonLabel =
      !isBillingCompany && dueNowExclOre === 0
        ? `Bytt til ${plan.name}`
        : `Oppgrader til ${plan.name}`;

    const dueNowLine = isBillingCompany
      ? `0 kr (ingen faktura, prisforskjell ${formatSignedOreKr(deltaForBadge)}${unitSuffix})`
      : dueNowExclOre > 0
        ? periodIsYearly
          ? t(
              `+${formatOreKr(dueNowExclOre)} eks. mva (+${formatOreKr(dueNowInclOre)} inkl. mva) i forholdsmessig mellomlegg ut årsperioden`,
              `+${formatOreNok(dueNowExclOre)} excl. VAT (+${formatOreNok(dueNowInclOre)} incl. VAT) pro-rata for the rest of the year`,
            )
          : `+${formatOreKr(dueNowExclOre)} eks. mva (+${formatOreKr(dueNowInclOre)} inkl. mva) i mellomlegg`
        : '0 kr nå (allerede fakturert denne perioden)';

    const confirmButtonLabel = isBillingCompany
      ? `Oppgrader til ${plan.name}`
      : dueNowInclOre > 0
        ? `Bekreft oppgradering (+${formatOreKr(dueNowInclOre)} inkl. mva nå)`
        : `Bekreft bytte til ${plan.name} (0 kr nå)`;

    return {
      kind: 'upgrade',
      interval,
      isBillingCompany,
      monthlyDeltaExclOre,
      dueNowExclOre,
      dueNowInclOre,
      cardDeltaBadge,
      cardDeltaNote,
      buttonLabel,
      dialogTitle: `Oppgrader til ${plan.name}`,
      dueNowLine,
      monthlyLine: isBillingCompany
        ? `0 kr ${unitShort} (ingen faktura)`
        : `${planPrice(targetExclStr)} ${unitShort} eks. mva (${planPrice(targetInclStr)} inkl. mva) fra ${nextPeriodDay}`,
      confirmButtonLabel,
    };
  }

  // Downgrade (targetMonthlyExclOre < currentMonthlyExclOre)
  const deltaForBadge = isYearly ? targetYearlyExclOre - currentYearlyExclOre : monthlyDeltaExclOre;
  const cardDeltaBadge = `${formatSignedOreKr(deltaForBadge)} ${unitShort}`;
  const cardDeltaNote = isBillingCompany
    ? `${formatSignedOreKr(deltaForBadge)} ${unitShort} (ingen faktura)`
    : `0 kr nå, ny pris fra ${nextPeriodDay}`;

  return {
    kind: 'downgrade',
    interval,
    isBillingCompany,
    monthlyDeltaExclOre,
    dueNowExclOre: 0,
    dueNowInclOre: 0,
    cardDeltaBadge,
    cardDeltaNote,
    buttonLabel: `Bytt til ${plan.name}`,
    dialogTitle: `Bytt til ${plan.name}`,
    dueNowLine: isBillingCompany ? '0 kr (ingen faktura)' : '0 kr nå',
    monthlyLine: isBillingCompany
      ? `0 kr ${unitShort} (ingen faktura)`
      : `${planPrice(targetExclStr)} ${unitShort} eks. mva (${planPrice(targetInclStr)} inkl. mva) fra ${nextPeriodDay}`,
    confirmButtonLabel: isBillingCompany
      ? `Bytt til ${plan.name}`
      : `Bekreft bytte til ${plan.name} (0 kr nå)`,
  };
}

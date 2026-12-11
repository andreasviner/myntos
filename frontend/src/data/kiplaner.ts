/**
 * The KI plans as /planer/, /priser/ and /ki/about/ print them.
 *
 * Mirrors the KI plan catalog in the optional `myntos-ki` plugin, because those pages are
 * prerendered and a price belongs in the HTML a crawler, an answer engine and a
 * signed-out visitor read, not in a request made after the page has loaded.
 * The `myntos-ki` test suite reads this file and fails when the two
 * disagree, so a price changes in both places in the same commit or not at all.
 * What is charged is always the backend's: the checkout and invoice never read this.
 *
 * Amounts are decimal strings, as everywhere in Myntos, and are only formatted
 * here, never computed: the price including VAT is written out rather than
 * multiplied in JavaScript. Quotas are shown as relative tiers here and as
 * remaining percentage once active; internal NOK value budgets stay in the
 * backend.
 */

/** Monthly Peppol EHF fair-use cap (sent + received) without a paid KI plan. */
export const FREE_EHF_MONTHLY_LIMIT = 100;

export interface PrintedKiPlan {
  /** What the API calls it: `PUT …/ki/abonnement` takes `{ plan: code }`. */
  code: string;
  name: string;
  /** Kroner per month, excluding merverdiavgift. */
  priceExclVat: string;
  /** Kroner per month, including 25 % VAT. */
  priceInclVat: string;
  /** Relative weekly quota label printed on the plan card. */
  quotaLabel: string;
  summary: string;
  /** Whether this plan grants access to the top «Ultra» tier (Vertex AI EU). */
  includesUltra: boolean;
  /** Monthly Peppol EHF fair-use cap (sent + received) while this plan is active. */
  ehfMonthlyLimit: number;
}

export const KI_PLANS: readonly PrintedKiPlan[] = [
  {
    code: 'start',
    name: 'KI Start',
    priceExclVat: '49.00',
    priceInclVat: '61.25',
    quotaLabel: 'Standard ukekvote',
    summary: 'For enkel og moderat bruk av sterkere KI.',
    includesUltra: false,
    ehfMonthlyLimit: 500,
  },
  {
    code: 'pluss',
    name: 'KI Pluss',
    priceExclVat: '149.00',
    priceInclVat: '186.25',
    quotaLabel: '5× ukekvote',
    summary: 'For jevn bruk av KI i den daglige driften.',
    includesUltra: false,
    ehfMonthlyLimit: 1500,
  },
  {
    code: 'pro',
    name: 'KI Pro',
    priceExclVat: '399.00',
    priceInclVat: '498.75',
    quotaLabel: '15× ukekvote',
    summary: 'For selskaper som bruker KI aktivt og vil ha «Ultra».',
    includesUltra: true,
    ehfMonthlyLimit: 5000,
  },
  {
    code: 'ekspert',
    name: 'KI Ekspert',
    priceExclVat: '1999.00',
    priceInclVat: '2498.75',
    quotaLabel: '80× ukekvote',
    summary: 'For større, KI-drevne selskaper med høyt volum.',
    includesUltra: true,
    ehfMonthlyLimit: 20000,
  },
];

/** «1 500», «20 000»: Norwegian thousands spacing for whole numbers. */
export function formatPlanCount(count: number): string {
  return String(count).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
}

/** «49 kr», «61,25 kr», «1 999 kr»: Norwegian spacing and whole kroner without øre. */
export function planPrice(amount: string): string {
  const [rawWhole = '0', frac] = amount.replace(/\.00$/, '').split('.');
  const whole = rawWhole.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  return frac === undefined ? `${whole} kr` : `${whole},${frac} kr`;
}

/** The cheapest plan's price, for a sentence that says «fra 49 kr i måneden». */
export const KI_PLANS_FROM = planPrice(KI_PLANS[0]?.priceExclVat ?? '0');

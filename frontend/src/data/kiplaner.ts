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

export interface PrintedKiPlan {
  /** What the API calls it: `PUT …/ki/abonnement` takes `{ plan: code, billing_interval }`. */
  code: string;
  name: string;
  /** Kroner per month, excluding merverdiavgift. */
  priceExclVat: string;
  /** Kroner per month, including 25 % VAT. */
  priceInclVat: string;
  /** Kroner per year (12 months billed at 11 monthly prices = 1 month free), excluding VAT. */
  yearlyPriceExclVat: string;
  /** Kroner per year (12 months billed at 11 monthly prices = 1 month free), including 25 % VAT. */
  yearlyPriceInclVat: string;
  /** Savings per year compared to 12 monthly invoices, excluding VAT. */
  yearlySavingsExclVat: string;
  /** Relative weekly quota label printed on the plan card. */
  quotaLabel: string;
  summary: string;
  /** Whether this plan grants access to the top «Ultra» tier (Vertex AI EU). */
  includesUltra: boolean;
}

export const KI_PLANS: readonly PrintedKiPlan[] = [
  {
    code: 'start',
    name: 'KI Start',
    priceExclVat: '49.00',
    priceInclVat: '61.25',
    yearlyPriceExclVat: '539.00',
    yearlyPriceInclVat: '673.75',
    yearlySavingsExclVat: '49.00',
    quotaLabel: 'Standard ukekvote',
    summary: 'For enkel og moderat bruk av sterkere KI.',
    includesUltra: false,
  },
  {
    code: 'pluss',
    name: 'KI Pluss',
    priceExclVat: '149.00',
    priceInclVat: '186.25',
    yearlyPriceExclVat: '1639.00',
    yearlyPriceInclVat: '2048.75',
    yearlySavingsExclVat: '149.00',
    quotaLabel: '5× ukekvote',
    summary: 'For jevn bruk av KI i den daglige driften.',
    includesUltra: false,
  },
  {
    code: 'pro',
    name: 'KI Pro',
    priceExclVat: '399.00',
    priceInclVat: '498.75',
    yearlyPriceExclVat: '4389.00',
    yearlyPriceInclVat: '5486.25',
    yearlySavingsExclVat: '399.00',
    quotaLabel: '15× ukekvote',
    summary: 'For selskaper som bruker KI aktivt og vil ha «Ultra».',
    includesUltra: true,
  },
  {
    code: 'ekspert',
    name: 'KI Ekspert',
    priceExclVat: '1999.00',
    priceInclVat: '2498.75',
    yearlyPriceExclVat: '21989.00',
    yearlyPriceInclVat: '27486.25',
    yearlySavingsExclVat: '1999.00',
    quotaLabel: '80× ukekvote',
    summary: 'For større, KI-drevne selskaper med høyt volum.',
    includesUltra: true,
  },
];

/** «49 kr», «61,25 kr», «1 999 kr»: Norwegian spacing and whole kroner without øre. */
export function planPrice(amount: string): string {
  const [rawWhole = '0', frac] = amount.replace(/\.00$/, '').split('.');
  const whole = rawWhole.replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  return frac === undefined ? `${whole} kr` : `${whole},${frac} kr`;
}

/** The cheapest plan's price, for a sentence that says «fra 49 kr i måneden». */
export const KI_PLANS_FROM = planPrice(KI_PLANS[0]?.priceExclVat ?? '0');

/**
 * Pure formatting and exact-øre balance helpers for payment-service settlements
 * (Vipps, Stripe, Klarna) and daily cash Z-reports (dagsoppgjør).
 *
 * All live arithmetic runs in integer øre rather than IEEE-754 floats so
 * 0.10 + 0.20 equals 0.30 and the live balance badge matches the backend's
 * Decimal calculations down to the last øre.
 */

import { normaliseAmount } from './amount';
import type {
  Company,
  PaymentProvider,
  ProviderChoice,
  SettlementRowKind,
  ZReportPaymentMethod,
} from './api';
import type {
  ExtendedPaymentProvider,
  ExtendedProviderChoice,
} from './api_valuta_oppgjor';

export interface TaxCodeOption {
  code: string;
  label: string;
  defaultIncomeAccount: string;
  requiresVatRegistration: boolean;
}

export const SALES_TAX_CODE_OPTIONS: readonly TaxCodeOption[] = [
  {
    code: '3',
    label: 'Kode 3: Utgående mva 25 % (høy sats)',
    defaultIncomeAccount: '3000',
    requiresVatRegistration: true,
  },
  {
    code: '31',
    label: 'Kode 31: Utgående mva 15 % (næringsmidler)',
    defaultIncomeAccount: '3000',
    requiresVatRegistration: true,
  },
  {
    code: '33',
    label: 'Kode 33: Utgående mva 12 % (lav sats)',
    defaultIncomeAccount: '3000',
    requiresVatRegistration: true,
  },
  {
    code: '5',
    label: 'Kode 5: Fritatt for mva (0 %)',
    defaultIncomeAccount: '3100',
    requiresVatRegistration: true,
  },
  {
    code: '6',
    label: 'Kode 6: Unntatt fra mva-loven (0 %)',
    defaultIncomeAccount: '3100',
    requiresVatRegistration: true,
  },
  {
    code: '0',
    label: 'Kode 0: Ingen mva (ikke mva-registrert)',
    defaultIncomeAccount: '3100',
    requiresVatRegistration: false,
  },
];

export const PROVIDER_CHOICE_LABELS: Record<ProviderChoice, string> = {
  auto: 'Automatisk gjenkjenning (Vipps / Stripe / Klarna)',
  vipps: 'Vipps MobilePay',
  stripe: 'Stripe',
  klarna: 'Klarna',
};

export const PROVIDER_LABELS: Record<PaymentProvider, string> = {
  vipps: 'Vipps MobilePay',
  stripe: 'Stripe',
  klarna: 'Klarna',
};

export const ALL_PROVIDER_CHOICE_LABELS: Record<ExtendedProviderChoice, string> = {
  auto: 'Automatisk gjenkjenning (Vipps / Stripe / Klarna / Zettle / SumUp / Shopify)',
  vipps: 'Vipps MobilePay',
  stripe: 'Stripe',
  klarna: 'Klarna',
  zettle: 'Zettle (PayPal)',
  sumup: 'SumUp',
  shopify: 'Shopify Payments',
};

export const ALL_PROVIDER_LABELS: Record<ExtendedPaymentProvider, string> = {
  vipps: 'Vipps MobilePay',
  stripe: 'Stripe',
  klarna: 'Klarna',
  zettle: 'Zettle (PayPal)',
  sumup: 'SumUp',
  shopify: 'Shopify Payments',
};

export const ROW_KIND_LABELS: Record<SettlementRowKind, string> = {
  sale: 'Salg',
  refund: 'Refusjon',
  fee: 'Gebyr',
  payout: 'Utbetaling',
  adjustment: 'Justering',
};

export const PAYMENT_METHOD_LABELS: Record<ZReportPaymentMethod, string> = {
  kontant: 'Kontant',
  bankkort: 'Bankkort / terminal',
  vipps: 'Vipps',
  gavekort: 'Gavekort / tilgodelapp',
  annet: 'Annet betalingsmiddel',
};

export const DEFAULT_PAYMENT_ACCOUNT: Record<ZReportPaymentMethod, string> = {
  kontant: '1900',
  bankkort: '1580',
  vipps: '1580',
  gavekort: '2900',
  annet: '1580',
};

export interface PaymentAccountOption {
  number: string;
  label: string;
}

export const ZREPORT_PAYMENT_ACCOUNTS: readonly PaymentAccountOption[] = [
  { number: '1900', label: '1900 Kontanter' },
  { number: '1580', label: '1580 Fordringer på kortselskap og betalingsformidlere' },
  { number: '1920', label: '1920 Bankinnskudd' },
  { number: '2900', label: '2900 Forskudd fra kunder / gavekort' },
];

/**
 * Whether VAT codes above 0 may be used for `company` on `onDate` (ISO yyyy-mm-dd).
 *
 * Mirrors `myntos.domain.ledger.vatstatus.registered_on`: a company with
 * `vat_registered_until` retains full VAT codes for entries dated on or before
 * the deregistration date (and on or after `vat_registered_from` when set),
 * even after `vat_registered` is turned off.
 */
export function isVatActiveOn(
  company: Pick<Company, 'vat_registered' | 'vat_registered_from'> & {
    vat_registered_until?: string | null;
  },
  onDate?: string,
): boolean {
  const until = company.vat_registered_until ?? null;
  if (!onDate) return company.vat_registered;
  if (!company.vat_registered && until === null) return false;
  if (company.vat_registered_from && onDate < company.vat_registered_from) {
    return false;
  }
  if (until !== null && onDate > until) {
    return false;
  }
  return true;
}

/**
 * Sales VAT code options allowed for the company on a given settlement date.
 */
export function availableSalesTaxCodes(vatActive: boolean): readonly TaxCodeOption[] {
  if (!vatActive) {
    return SALES_TAX_CODE_OPTIONS.filter((opt) => !opt.requiresVatRegistration);
  }
  return SALES_TAX_CODE_OPTIONS;
}

/** Default Norwegian revenue account for a given SAF-T sales VAT code. */
export function defaultIncomeAccountForTaxCode(taxCode: string): string {
  const match = SALES_TAX_CODE_OPTIONS.find((opt) => opt.code === taxCode);
  return match ? match.defaultIncomeAccount : '3000';
}

/**
 * Parse a user-entered NOK decimal string (Norwegian or English format) into
 * integer øre without using floating-point arithmetic.
 *
 * Returns `null` for malformed inputs and `0` for empty strings.
 */
export function decimalToOre(raw: string): number | null {
  const normalised = normaliseAmount(raw, 2);
  if (normalised === null) return null;
  const negative = normalised.startsWith('-');
  const unsigned = negative ? normalised.slice(1) : normalised;
  const [wholePart = '0', fracPart = ''] = unsigned.split('.');
  const fracPadded = (fracPart + '00').slice(0, 2);
  const whole = Number.parseInt(wholePart, 10);
  const frac = Number.parseInt(fracPadded, 10);
  if (!Number.isSafeInteger(whole) || !Number.isSafeInteger(frac)) return null;
  const total = whole * 100 + frac;
  if (!Number.isSafeInteger(total)) return null;
  if (total === 0) return 0;
  return negative ? -total : total;
}

/** Format integer øre back to a canonical 2-decimal API string (`1234.50`). */
export function oreToDecimal(ore: number): string {
  const rounded = Math.trunc(ore);
  const negative = rounded < 0;
  const abs = Math.abs(rounded);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${frac}`;
}

export type ZReportBalanceStatus = 'empty' | 'balanced' | 'shortage' | 'overage' | 'invalid';

export interface ZReportBalanceSummary {
  status: ZReportBalanceStatus;
  totalSalesOre: number;
  totalPaymentsOre: number;
  /** `totalPaymentsOre - totalSalesOre`: negative means shortage (manko), positive overage. */
  varianceOre: number;
  totalSalesDecimal: string;
  totalPaymentsDecimal: string;
  varianceDecimal: string;
  absVarianceDecimal: string;
  /** `7790` for cash shortage, `3900` for cash overage, null when balanced or invalid. */
  varianceAccount: '7790' | '3900' | null;
}

/**
 * Compute live Z-report totals and cash variance (`kassedifferanse`) from the
 * raw amount inputs currently typed in the form.
 */
export function computeZReportBalance(
  salesAmounts: readonly string[],
  paymentAmounts: readonly string[],
): ZReportBalanceSummary {
  let totalSalesOre = 0;
  let totalPaymentsOre = 0;

  for (const raw of salesAmounts) {
    const trimmed = raw.trim();
    if (trimmed === '') continue;
    const ore = decimalToOre(trimmed);
    if (ore === null || ore < 0) {
      return invalidSummary();
    }
    totalSalesOre += ore;
  }

  for (const raw of paymentAmounts) {
    const trimmed = raw.trim();
    if (trimmed === '') continue;
    const ore = decimalToOre(trimmed);
    if (ore === null || ore < 0) {
      return invalidSummary();
    }
    totalPaymentsOre += ore;
  }

  const varianceOre = totalPaymentsOre - totalSalesOre;
  let status: ZReportBalanceStatus;
  let varianceAccount: '7790' | '3900' | null = null;
  if (totalSalesOre === 0 && totalPaymentsOre === 0) {
    status = 'empty';
  } else if (varianceOre === 0) {
    status = 'balanced';
  } else if (varianceOre < 0) {
    status = 'shortage';
    varianceAccount = '7790';
  } else {
    status = 'overage';
    varianceAccount = '3900';
  }

  return {
    status,
    totalSalesOre,
    totalPaymentsOre,
    varianceOre,
    totalSalesDecimal: oreToDecimal(totalSalesOre),
    totalPaymentsDecimal: oreToDecimal(totalPaymentsOre),
    varianceDecimal: oreToDecimal(varianceOre),
    absVarianceDecimal: oreToDecimal(Math.abs(varianceOre)),
    varianceAccount,
  };
}

function invalidSummary(): ZReportBalanceSummary {
  return {
    status: 'invalid',
    totalSalesOre: 0,
    totalPaymentsOre: 0,
    varianceOre: 0,
    totalSalesDecimal: '0.00',
    totalPaymentsDecimal: '0.00',
    varianceDecimal: '0.00',
    absVarianceDecimal: '0.00',
    varianceAccount: null,
  };
}

/** Voucher link on `/bilag/` filtered by voucher number so the user can inspect or reverse it. */
export function bilagUrl(voucherNo?: string): string {
  if (!voucherNo) return '/bilag/';
  return `/bilag/?q=${encodeURIComponent(voucherNo)}`;
}

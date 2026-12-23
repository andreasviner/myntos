/**
 * Prepaid amount & remaining payable amount presentation helpers for incoming
 * EHF e-invoices (`/innkommende/`) and supplier invoices (`/leverandorfaktura/`).
 *
 * Ensures users always see both the full invoice gross amount (for cost/VAT
 * booking) and the already-prepaid vs. remaining payable amount so partially or
 * fully prepaid e-invoices are never paid twice.
 */

import { el, show } from './dom';
import { t } from './i18n';
import { formatCurrencyAmount } from './leverandorfaktura';
import { parseNorwegianNumber } from './number_parse';

/** ISO currencies supported for direct multi-currency supplier invoice booking from EHF. */
export const SUPPORTED_EHF_FX_CURRENCIES = new Set([
  'EUR', 'USD', 'GBP', 'SEK', 'DKK', 'CHF', 'CAD', 'AUD', 'JPY', 'PLN',
  'ISK', 'CZK', 'HUF', 'NZD', 'SGD', 'HKD', 'CNY', 'INR', 'KRW', 'MXN',
  'BRL', 'ZAR', 'TRY', 'RON', 'BGN', 'THB', 'MYR', 'IDR', 'PHP', 'TWD',
  'ILS', 'AED', 'SAR',
]);

export interface PrepaidSummary {
  hasPrepaid: boolean;
  isFullyPrepaid: boolean;
  prepaidAmount: string;
  payableAmount: string;
  grossAmount: string;
  currency: string;
  noticeText: string;
  primaryLabel: string;
  primaryAmountFormatted: string;
  prepaidFormatted: string;
  grossFormatted: string;
}

function toCents(raw: string | null | undefined): number {
  const num = parseNorwegianNumber(raw, { decimals: 4, allowThousandsDot: false });
  if (num === null) return 0;
  return Math.round(num * 100);
}

function centsToDecimal(cents: number): string {
  const neg = cents < 0;
  const abs = Math.abs(Math.round(cents));
  const whole = Math.floor(abs / 100);
  const frac = abs % 100;
  return `${neg ? '-' : ''}${whole}.${String(frac).padStart(2, '0')}`;
}

/**
 * Compute prepaid vs. remaining payable display metadata for an incoming EHF
 * or supplier invoice. Uses integer cents to avoid float rounding drift.
 */
export function describePrepaidInvoice(input: {
  gross_amount: string;
  prepaid_amount?: string | null;
  payable_amount?: string | null;
  currency: string;
  isCreditNote?: boolean;
}): PrepaidSummary {
  const currency = (input.currency || 'NOK').toUpperCase();
  const grossCents = toCents(input.gross_amount);
  const prepaidCents = toCents(input.prepaid_amount);
  const hasPrepaid = !input.isCreditNote && prepaidCents > 0;

  const computedPayableCents =
    input.payable_amount !== undefined && input.payable_amount !== null && input.payable_amount !== ''
      ? toCents(input.payable_amount)
      : Math.max(0, grossCents - prepaidCents);
  const payableAmount = hasPrepaid ? centsToDecimal(computedPayableCents) : input.gross_amount;
  const prepaidAmount = centsToDecimal(prepaidCents);
  const isFullyPrepaid = hasPrepaid && computedPayableCents <= 0;

  const grossFormatted = formatCurrencyAmount(input.gross_amount, currency);
  const prepaidFormatted = formatCurrencyAmount(prepaidAmount, currency);
  const payableFormatted = formatCurrencyAmount(payableAmount, currency);

  let primaryLabel: string;
  if (input.isCreditNote) {
    primaryLabel = t('Til gode', 'Credit');
  } else if (hasPrepaid) {
    primaryLabel = t('Gjenstår å betale', 'Remaining to pay');
  } else {
    primaryLabel = t('Å betale', 'Amount due');
  }

  let noticeText = '';
  if (isFullyPrepaid) {
    noticeText = t(
      `Allerede fullt forhåndsbetalt (${prepaidFormatted} av ${grossFormatted}). Gjenstår å betale: ${payableFormatted}. Ikke betal denne fakturaen på nytt.`,
      `Already fully prepaid (${prepaidFormatted} of ${grossFormatted}). Remaining to pay: ${payableFormatted}. Do not pay this invoice again.`,
    );
  } else if (hasPrepaid) {
    noticeText = t(
      `Forhåndsbetalt: ${prepaidFormatted} av fakturabeløp ${grossFormatted}. Gjenstår å betale: ${payableFormatted}.`,
      `Prepaid: ${prepaidFormatted} of invoice total ${grossFormatted}. Remaining to pay: ${payableFormatted}.`,
    );
  }

  return {
    hasPrepaid,
    isFullyPrepaid,
    prepaidAmount,
    payableAmount,
    grossAmount: input.gross_amount,
    currency,
    noticeText,
    primaryLabel,
    primaryAmountFormatted: hasPrepaid ? payableFormatted : grossFormatted,
    prepaidFormatted,
    grossFormatted,
  };
}

/** Paint the EHF amount strip and prepaid notice banner on `/innkommende/`. */
export function renderEhfAmountStrip(doc: {
  gross_amount: string;
  net_amount: string;
  vat_amount: string;
  prepaid_amount?: string | null;
  payable_amount?: string | null;
  currency: string;
  document_type: 'faktura' | 'kreditnota';
}): PrepaidSummary {
  const info = describePrepaidInvoice({
    gross_amount: doc.gross_amount,
    prepaid_amount: doc.prepaid_amount,
    payable_amount: doc.payable_amount,
    currency: doc.currency,
    isCreditNote: doc.document_type === 'kreditnota',
  });
  el('#detail-gross-label').textContent = info.primaryLabel;
  el('#detail-gross').textContent = info.primaryAmountFormatted;
  el('#detail-net').textContent = formatCurrencyAmount(doc.net_amount, doc.currency);
  el('#detail-vat').textContent = formatCurrencyAmount(doc.vat_amount, doc.currency);

  const prepaidWrap = el('#detail-prepaid-wrap');
  show(prepaidWrap, info.hasPrepaid);
  if (info.hasPrepaid) {
    el('#detail-prepaid').textContent = info.prepaidFormatted;
    el('#detail-total-gross').textContent = info.grossFormatted;
  }

  const notice = el('#detail-prepaid-notice');
  notice.textContent = info.noticeText;
  show(notice, info.hasPrepaid);
  return info;
}

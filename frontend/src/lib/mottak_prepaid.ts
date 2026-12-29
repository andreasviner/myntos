/**
 * Prepaid amount & remaining payable amount presentation helpers for incoming
 * EHF e-invoices (`/innkommende/`) and supplier invoices (`/leverandorfaktura/`).
 *
 * Ensures users always see both the full invoice gross amount (for cost/VAT
 * booking) and the already-prepaid vs. remaining payable amount so partially or
 * fully prepaid e-invoices are never paid twice.
 */

import { formatOreBigInt } from './amount';
import { el, show } from './dom';
import { t } from './i18n';
import { formatCurrencyAmount } from './leverandorfaktura';
import { parseNorwegianAmount } from './number_parse';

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

function toOreBigInt(raw: string | null | undefined): bigint {
  const parsed = parseNorwegianAmount(raw, { decimals: 4, allowThousandsDot: false });
  if (parsed === null) return 0n;
  const negative = parsed.startsWith('-');
  const unsigned = negative ? parsed.slice(1) : parsed;
  const [whole, frac = ''] = unsigned.split('.');
  const padded = (frac + '0000').slice(0, 4);
  const scaled4 = BigInt(`${whole}${padded}`);
  const roundedOre = (scaled4 + 50n) / 100n;
  return negative ? -roundedOre : roundedOre;
}

/**
 * Compute prepaid vs. remaining payable display metadata for an incoming EHF
 * or supplier invoice. Uses exact BigInt øre arithmetic (never float).
 */
export function describePrepaidInvoice(input: {
  gross_amount: string;
  prepaid_amount?: string | null;
  payable_amount?: string | null;
  currency: string;
  isCreditNote?: boolean;
}): PrepaidSummary {
  const currency = (input.currency || 'NOK').toUpperCase();
  const grossOre = toOreBigInt(input.gross_amount);
  const prepaidOre = toOreBigInt(input.prepaid_amount);
  const hasPrepaid = !input.isCreditNote && prepaidOre > 0n;

  const computedPayableOre =
    input.payable_amount !== undefined && input.payable_amount !== null && input.payable_amount !== ''
      ? toOreBigInt(input.payable_amount)
      : grossOre > prepaidOre
        ? grossOre - prepaidOre
        : 0n;
  const payableAmount = hasPrepaid ? formatOreBigInt(computedPayableOre) : input.gross_amount;
  const prepaidAmount = formatOreBigInt(prepaidOre);
  const isFullyPrepaid = hasPrepaid && computedPayableOre <= 0n;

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

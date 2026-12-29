/**
 * Amount-column presentation helper extracted from `/leverandorfaktura/`.
 *
 * Surfaces `prepaid_amount` («Forhåndsbetalt») and remaining `payable_amount` /
 * `outstanding` («Gjenstår å betale») explicitly when an incoming e-invoice or
 * supplier invoice was partially or fully prepaid so users never double-pay.
 */

import { isZeroDecimal } from '../amount';
import type { SupplierInvoice } from '../api';
import { kroner } from '../format';
import { t } from '../i18n';
import { formatCurrencyAmount } from '../leverandorfaktura';
import { describePrepaidInvoice } from '../mottak_prepaid';

export function buildSupplierInvoiceAmountSummary(
  invoice: SupplierInvoice & { nok_gross_total?: string; outstanding_nok?: string },
): { mainLabel: string; subText: string } {
  const isForeign = (invoice.currency || 'NOK').trim().toUpperCase() !== 'NOK';
  const signPrefix = invoice.is_credit_note ? '−' : '';
  const prepaid = describePrepaidInvoice({
    gross_amount: invoice.gross_amount,
    prepaid_amount: invoice.prepaid_amount,
    payable_amount: invoice.payable_amount,
    currency: invoice.currency,
    isCreditNote: invoice.is_credit_note,
  });

  const mainAmount =
    invoice.payment_state === 'reversert'
      ? formatCurrencyAmount('0.00', invoice.currency)
      : `${signPrefix}${formatCurrencyAmount(invoice.outstanding, invoice.currency)}`;

  let mainLabel: string;
  if (invoice.payment_state === 'betalt') {
    mainLabel = prepaid.isFullyPrepaid
      ? t(
          `Forhåndsbetalt ${signPrefix}${formatCurrencyAmount(invoice.gross_amount, invoice.currency)}`,
          `Prepaid ${signPrefix}${formatCurrencyAmount(invoice.gross_amount, invoice.currency)}`,
        )
      : t(
          `Betalt ${signPrefix}${formatCurrencyAmount(invoice.gross_amount, invoice.currency)}`,
          `Paid ${signPrefix}${formatCurrencyAmount(invoice.gross_amount, invoice.currency)}`,
        );
  } else if (invoice.payment_state === 'reversert') {
    mainLabel = t('Reversert', 'Reversed');
  } else if (prepaid.hasPrepaid) {
    mainLabel = t(`Gjenstår å betale ${mainAmount}`, `Remaining to pay ${mainAmount}`);
  } else {
    mainLabel = t(`Gjenstår ${mainAmount}`, `Remaining ${mainAmount}`);
  }

  const subParts = [
    t(
      `Fakturabeløp ${signPrefix}${formatCurrencyAmount(invoice.gross_amount, invoice.currency)}`,
      `Invoice amount ${signPrefix}${formatCurrencyAmount(invoice.gross_amount, invoice.currency)}`,
    ),
  ];
  if (prepaid.hasPrepaid) {
    subParts.push(
      t(`Forhåndsbetalt ${prepaid.prepaidFormatted}`, `Prepaid ${prepaid.prepaidFormatted}`),
    );
  }
  if (isForeign && invoice.nok_gross_total) {
    subParts.push(
      t(
        `Bokført ${signPrefix}${kroner(invoice.nok_gross_total)}`,
        `Booked ${signPrefix}${kroner(invoice.nok_gross_total)}`,
      ),
    );
    if (
      invoice.payment_state !== 'betalt' &&
      invoice.payment_state !== 'reversert' &&
      invoice.outstanding_nok
    ) {
      subParts.push(
        t(
          `Åpent i NOK ${kroner(invoice.outstanding_nok)}`,
          `Open in NOK ${kroner(invoice.outstanding_nok)}`,
        ),
      );
    }
  }
  if (!isZeroDecimal(invoice.paid_amount)) {
    subParts.push(
      t(
        `Betalt ${formatCurrencyAmount(invoice.paid_amount, invoice.currency)}`,
        `Paid ${formatCurrencyAmount(invoice.paid_amount, invoice.currency)}`,
      ),
    );
  }

  return { mainLabel, subText: subParts.join(' · ') };
}

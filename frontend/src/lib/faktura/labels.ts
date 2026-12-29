/**
 * Constants, localized labels, and pure formatting helpers for /faktura/.
 */
import type {
  EhfSending,
  Faktura,
  InvoiceAttachmentSummary,
  InvoiceLanguage,
  InvoicePayment,
  PaymentState,
  RecurringInterval,
  RegisteredUnit,
  ReminderKind,
  ReminderPreviewResponse,
} from '../api';
import { detailHeading, detailStatusTone, paymentAccountLabel } from '../faktura-detail';
import type { FakturaSortColumn } from '../faktura-filter';
import { formatDecimalInput, formatExchangeRateValue, isoDate, kroner } from '../format';
import { isEnglish, t } from '../i18n';
import {
  ACTIVATE_BOTH_LABEL,
  ACTIVATE_SEND_ONLY_LABEL,
  CONFIRM_AND_ACTIVATE_LABEL,
  deliverySentence,
  externalReceivingConflictHint,
  ISSUE_AND_SEND_LABEL,
  ISSUE_ONLY_LABEL,
  SEND_AGAIN_LABEL,
  SEND_LABEL,
  sendingLabel,
  sendingSentence,
  setupOutcomeSentence,
  type Delivery,
} from '../peppol';
import { INTERVAL_LABELS, LANGUAGE_LABELS } from '../produkter';
import {
  formatRatePercent,
  reminderKindHint,
  reminderKindLabel,
  reminderRowActionLabel,
  reminderSubmitLabel,
  summarizeReminderPosting,
} from '../purring';
import { standing } from '../register';

export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;

export const MAX_EHF_TOTAL_BYTES = 15 * 1024 * 1024;

export const MAX_ATTACHMENTS = 10;

export const localizedOrgnrHint = (): string =>
  t(
    'Skriv nummeret, så henter vi navn og adresse fra Enhetsregisteret.',
    'Enter the number and we will look up the name and address from Enhetsregisteret.',
  );

/** The review's main button when nothing is sent with it, as the markup has it. */
export const localizedIssueLabel = (): string => t('Utsted fakturaen', 'Issue invoice');

export const localizedSendLabel = (): string => t(SEND_LABEL, 'Send as EHF');

export const localizedSendAgainLabel = (): string => t(SEND_AGAIN_LABEL, 'Resend EHF');

export const localizedIssueAndSendLabel = (): string =>
  t(ISSUE_AND_SEND_LABEL, 'Issue and send as EHF');

export const localizedIssueOnlyLabel = (): string => t(ISSUE_ONLY_LABEL, 'Issue without sending');

export const localizedActivateBothLabel = (): string =>
  t(ACTIVATE_BOTH_LABEL, 'Activate sending and receiving of e-invoices');

export const localizedActivateSendOnlyLabel = (): string =>
  t(ACTIVATE_SEND_ONLY_LABEL, 'Activate sending of e-invoices only');

export const localizedConfirmAndActivateLabel = (): string =>
  t(CONFIRM_AND_ACTIVATE_LABEL, 'Confirm with ID-porten and activate e-invoicing');

export function localizedExternalReceivingConflictHint(): string {
  if (!isEnglish()) return externalReceivingConflictHint();
  return (
    'This organisation number is already registered to receive e-invoices in another ' +
    'accounting system. Disable receiving there first to move supplier invoices to Myntos. ' +
    'Sending can be activated right away.'
  );
}

export function localizedSetupOutcomeSentence(outcome: {
  canReceive: boolean;
  receivingConflictFallback: boolean;
  confirmedNow?: boolean;
}): string {
  if (!isEnglish()) return setupOutcomeSentence(outcome);
  const prefix = outcome.confirmedNow === true ? 'Ownership has been confirmed in Altinn, and ' : '';
  if (outcome.canReceive) {
    return (
      `${prefix}${prefix ? 'e' : 'E'}-invoicing (EHF) is activated for both sending and receiving. ` +
      'Supplier invoices will now arrive automatically under Received.'
    );
  }
  if (outcome.receivingConflictFallback) {
    return (
      `${prefix}${prefix ? 's' : 'S'}ending of e-invoices (EHF) is activated. ` +
      'Receiving could not be turned on yet because this organisation number already receives ' +
      'e-invoices in another accounting program. Disable receiving there first, then enable it ' +
      'under Company settings → E-invoicing.'
    );
  }
  return (
    `${prefix}${prefix ? 's' : 'S'}ending of e-invoices (EHF) is activated. ` +
    'Invoices to businesses that can receive e-invoices will now be sent automatically as EHF when issued.'
  );
}

export function localizedSendingLabel(sending: EhfSending | null): string | null {
  if (!isEnglish()) return sendingLabel(sending);
  if (sending === null) return null;
  if (sending.status === 'delivered') return 'Delivered as EHF';
  if (sending.status === 'failed') return 'EHF delivery failed';
  return 'Sent as EHF';
}

export function localizedSendingSentence(sending: EhfSending): string {
  if (!isEnglish()) return sendingSentence(sending);
  if (sending.status === 'delivered') {
    return "The EHF has been delivered to the customer's system.";
  }
  if (sending.status === 'failed') {
    const why = sending.failure_message
      ? ` The access point responded: "${sending.failure_message}".`
      : '';
    return `The EHF could not be delivered to the customer.${why} You can resend it, or send the PDF yourself.`;
  }
  return "The EHF has been sent. Waiting for confirmation from the customer's system.";
}

export function localizedDeliverySentence(
  how: Delivery,
  draft: { buyer_name: string; buyer_orgnr: string | null },
  mandatoryFrom: string,
): string | null {
  if (!isEnglish()) return deliverySentence(how, draft, mandatoryFrom);
  if (how === 'ehf') {
    return (
      `Once issued, it will be sent as an e-invoice (EHF) to ${draft.buyer_name} ` +
      `(${draft.buyer_orgnr ?? ''}), straight into the customer's accounting system. ` +
      'An invoice that has been sent cannot be recalled.'
    );
  }
  if (how === 'not-on-peppol') {
    return (
      `${draft.buyer_name} cannot receive e-invoices (EHF), so the invoice will not be sent from here. ` +
      'Download the PDF once it is issued and send it yourself.'
    );
  }
  if (how === 'not-registered') {
    return (
      `From ${isoDate(mandatoryFrom)}, invoices to other businesses with bookkeeping obligations must be sent as ` +
      'e-invoices (EHF), and e-invoicing is the default in Myntos. Set up e-invoicing before issuing ' +
      'an invoice to a business.'
    );
  }
  return null;
}

export function localizedReminderKindLabel(kind: ReminderKind): string {
  if (!isEnglish()) return reminderKindLabel(kind);
  switch (kind) {
    case 'betalingspaminnelse':
      return 'Payment reminder';
    case 'purring':
      return 'Formal reminder';
    case 'inkassovarsel':
      return 'Debt collection notice';
  }
}

export function localizedReminderKindHint(kind: ReminderKind): string {
  if (!isEnglish()) return reminderKindHint(kind);
  switch (kind) {
    case 'betalingspaminnelse':
      return 'Can be sent at any time after the due date. No reminder fee, optional late-payment interest.';
    case 'purring':
      return 'A reminder fee requires at least 14 days past the due date and at least 14 days for the new due date (Debt Collection Regulations § 1-2).';
    case 'inkassovarsel':
      return 'Can be sent at earliest 14 days past the due date, with at least 14 days to pay and mandatory statutory notice text (Debt Collection Act § 9).';
  }
}

export function localizedReminderSubmitLabel(kind: ReminderKind): string {
  if (!isEnglish()) return reminderSubmitLabel(kind);
  switch (kind) {
    case 'betalingspaminnelse':
      return 'Create payment reminder and generate PDF';
    case 'purring':
      return 'Create formal reminder and generate PDF';
    case 'inkassovarsel':
      return 'Create debt collection notice and generate PDF';
  }
}

export function localizedReminderRowActionLabel(item: Faktura): string | null {
  const base = reminderRowActionLabel(item);
  if (base === null || !isEnglish()) return base;
  if (base === 'Purring / inkassovarsel') return 'Reminder / collection notice';
  if (base === 'Purringer') return 'Reminders';
  return base;
}

export function localizedSummarizeReminderPosting(preview: ReminderPreviewResponse): string {
  if (!isEnglish()) return summarizeReminderPosting(preview);
  if (!preview.will_post_voucher) {
    return 'Archives the PDF without posting a new ledger voucher (fee and interest are NOK 0.00).';
  }
  const hasFee = /[1-9]/.test(preview.fee_amount);
  const hasInterest = /[1-9]/.test(preview.interest_amount);
  if (hasFee && hasInterest) {
    return 'Posts a voucher (Dr 1500 Accounts receivable, Cr 3900 reminder fee and Cr 8050 late-payment interest, VAT-free) and attaches the PDF to the voucher.';
  }
  if (hasFee) {
    return 'Posts a voucher (Dr 1500 Accounts receivable, Cr 3900 reminder fee, VAT-free) and attaches the PDF to the voucher.';
  }
  return 'Posts a voucher (Dr 1500 Accounts receivable, Cr 8050 late-payment interest, VAT-free) and attaches the PDF to the voucher.';
}

export function localizedDetailHeading(doc: Faktura): string {
  if (!isEnglish()) return detailHeading(doc);
  if (doc.status === 'utkast' || doc.document_number === null) return 'Invoice draft';
  return doc.document_type === 'kreditnota'
    ? `Credit note ${doc.document_number}`
    : `Invoice ${doc.document_number}`;
}

export function localizedPaymentAccountLabel(paymentAccount: string): string {
  if (!isEnglish()) return paymentAccountLabel(paymentAccount);
  if (paymentAccount === '1900') return 'cash';
  if (paymentAccount === '1500') return 'transferred from previous invoice';
  return 'to bank';
}

export function localizedLanguageLabel(lang: InvoiceLanguage | undefined): string {
  const code = lang ?? 'nb';
  if (!isEnglish()) return LANGUAGE_LABELS[code] ?? 'Norsk (bokmål)';
  return code === 'en' ? 'English' : 'Norwegian (Bokmål)';
}

export function localizedIntervalLabel(interval: RecurringInterval): string {
  if (!isEnglish()) return INTERVAL_LABELS[interval] ?? interval;
  const map: Record<RecurringInterval, string> = {
    maanedlig: 'Monthly',
    kvartalsvis: 'Quarterly',
    halvaarlig: 'Semi-annually',
    aarlig: 'Annually',
  };
  return map[interval] ?? interval;
}

/** Exact string sign of a canonical decimal string without routing through floats. */
export function decimalSign(raw: string | null | undefined): -1 | 0 | 1 {
  if (!raw) return 0;
  const trimmed = raw.trim();
  if (!/[1-9]/.test(trimmed)) return 0;
  return trimmed.startsWith('-') ? -1 : 1;
}

/** Strip an optional leading sign from a canonical decimal string. */
export function absDecimalString(raw: string): string {
  return raw.trim().replace(/^[-+]/, '');
}

/** Format a local preview number to 2 decimal places while never emitting "-0.00". */
export function toFixedMoney(value: number): string {
  if (!Number.isFinite(value)) return '0.00';
  const rounded = Math.round(value * 100) / 100;
  return (Object.is(rounded, -0) || rounded === 0 ? 0 : rounded).toFixed(2);
}

export function localizedDocumentDiscount(
  percentStr: string | undefined,
  amountStr: string | undefined,
  currency = 'NOK',
): string | null {
  if (decimalSign(percentStr) > 0 && percentStr !== undefined) {
    const clean = formatDecimalInput(percentStr);
    return t(`${clean} % fakturarabatt`, `${clean}% invoice discount`);
  }
  if (decimalSign(amountStr) > 0 && amountStr !== undefined) {
    const formatted = formatMoney(amountStr, currency);
    return t(
      `${formatted} fakturarabatt (eks. mva)`,
      `${formatted} invoice discount (excl. VAT)`,
    );
  }
  return null;
}

export function localizedRatePercent(rateFraction: string): string {
  const formatted = formatRatePercent(rateFraction);
  return isEnglish() ? formatted.replace(',', '.') : formatted;
}

export function formatDecimal(raw: string): string {
  return formatExchangeRateValue(raw);
}

/**
 * The catalogue's code for "ikke mva-registrert". See
 * backend/src/myntos/domain/faktura/catalogue.py. Unregistered businesses post
 * taxable/zero-rated sales with code ``0`` on account ``3100`` (counting toward
 * the 50 000 kr threshold) and VAT-exempt kap. 3 sales with code ``0`` on
 * account ``3200`` (excluded from the threshold).
 */
export const NO_VAT_CODE = '0';

/** NS 4102 sales account for turnover outside the VAT Act (kap. 3 unntatt). */
export const EXEMPT_SALES_ACCOUNT = '3200';

/**
 * UI-only ``<select name="tax_code">`` value representing a VAT-exempt (kap. 3)
 * line on an unregistered business invoice. Serializes to ``tax_code: "0"`` and
 * ``income_account_number: "3200"`` so it stays compliant with mval § 15-14,
 * avoids code-6 conflicts on quarterly reverse-charge returns, and is excluded
 * from the 50 000 kr rolling threshold.
 */
export const UNREGISTERED_EXEMPT_VALUE = '0:3200';

export function isExemptSalesAccount(accountNumber: string | null | undefined): boolean {
  if (!accountNumber) return false;
  return /^32\d{2}$/.test(accountNumber.trim());
}

export function selectValueForLine(
  vatActive: boolean,
  isBusiness: boolean,
  preset?: { tax_code?: string; income_account_number?: string | null },
  fallback = NO_VAT_CODE,
): string {
  if (!vatActive) {
    if (
      isBusiness &&
      (preset?.tax_code === '6' || isExemptSalesAccount(preset?.income_account_number))
    ) {
      return UNREGISTERED_EXEMPT_VALUE;
    }
    if (preset?.tax_code && preset.tax_code !== '6') return preset.tax_code;
    return NO_VAT_CODE;
  }
  return preset?.tax_code ?? fallback;
}

export function parseTaxSelectValue(
  rawSelectValue: string,
  existingIncomeAccount?: string | null,
): { tax_code: string; income_account_number: string | null } {
  const existing = existingIncomeAccount?.trim() || null;
  if (rawSelectValue === UNREGISTERED_EXEMPT_VALUE) {
    return {
      tax_code: NO_VAT_CODE,
      income_account_number: isExemptSalesAccount(existing) ? existing : EXEMPT_SALES_ACCOUNT,
    };
  }
  if (rawSelectValue === NO_VAT_CODE && isExemptSalesAccount(existing)) {
    return { tax_code: NO_VAT_CODE, income_account_number: null };
  }
  return { tax_code: rawSelectValue, income_account_number: existing };
}

export function formatMoney(amount: string, currency = 'NOK'): string {
  const code = (currency || 'NOK').toUpperCase();
  if (code === 'NOK') return kroner(amount);
  const digits = kroner(amount)
    .replace(/^NOK\s*/i, '')
    .replace(/\s*kr$/, '');
  return `${code} ${digits}`;
}

export function formatIbanDisplay(iban: string): string {
  const compact = iban.replace(/[\s.-]/g, '').toUpperCase();
  return compact.replace(/(.{4})(?=.)/g, '$1 ');
}

/**
 * The values that are the same on almost every invoice.
 *
 * Delivery place is one of them, and it is a *blocking* § 5-1-1 nr. 4
 * requirement, and an empty field that refuses the issue is a worse default than
 * the company's own town, which is where a small business delivers from.
 */
export function addIsoDays(iso: string, days: number): string {
  const [y, m, d] = iso.split('-').map(Number);
  if (!y || !m || !d) return iso;
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return dt.toISOString().slice(0, 10);
}

export function diffIsoDays(startIso: string, endIso: string): number | null {
  const [sy, sm, sd] = startIso.split('-').map(Number);
  const [ey, em, ed] = endIso.split('-').map(Number);
  if (!sy || !sm || !sd || !ey || !em || !ed) return null;
  const ms = Date.UTC(ey, em - 1, ed) - Date.UTC(sy, sm - 1, sd);
  return Math.round(ms / 86_400_000);
}

// --- Filling the buyer in for the user -------------------------------------------
//
// Two sources, neither of them a guess: a customer already in the party
// register, or Enhetsregisteret answering for an organisasjonsnummer. Both are
// advisory, since every field stays editable, and a register that is slow or
// unreachable costs a moment and a typed-in name, never the invoice.

export const digitsOf = (text: string): string => text.replace(/\D+/g, '');

/** What the register says about a buyer, in one line under the number. */
export function describe(unit: RegisteredUnit): string {
  const parts = [unit.name, unit.organisation_form_description].filter(
    (part): part is string => typeof part === 'string' && part !== '',
  );
  // Not a refusal, since invoicing a bankrupt estate is legitimate and often
  // necessary, but not something to discover after the document is issued.
  // A deleted buyer comes first: there is nobody left to pay.
  parts.push(...standing(unit));
  return parts.join(' · ');
}

// --- The PDF in the page -------------------------------------------------------
//
// The review is where the invoice is read before it becomes final, and the
// PDF is the invoice exactly as the customer gets it. As a download it was one
// more file to find and open, so it went unread beside the button that makes
// it final. Framed here, it is the thing being looked over.

/**
 * Whether this browser draws a PDF inside a page at all.
 *
 * Most phones do not: Chrome on Android leaves the frame blank. They get the
 * download link alone rather than a box that never fills.
 */
export const pdfInline = typeof navigator !== 'undefined' && navigator.pdfViewerEnabled !== false;

// --- The list ---------------------------------------------------------------------

export const LIST_PAGE_LIMIT = 500;

export function localizedSortColumnLabel(column: FakturaSortColumn): string {
  switch (column) {
    case 'number':
      return t('Nr.', 'No.');
    case 'date':
      return t('Dato', 'Date');
    case 'buyer':
      return t('Kjøper', 'Buyer');
    case 'amount':
      return t('Beløp', 'Amount');
    case 'status':
      return t('Status', 'Status');
  }
}

export function rowOpenAriaLabel(item: Faktura, isOpen: boolean): string {
  const verb = isOpen ? t('Lukk', 'Close') : t('Åpne', 'Open');
  if (item.status === 'utkast' || item.document_number === null) {
    return t(`${verb} utkast`, `${verb} draft`);
  }
  const kind =
    item.document_type === 'kreditnota'
      ? t('kreditnota', 'credit note')
      : t('faktura', 'invoice');
  return `${verb} ${kind} ${item.document_number}`;
}

export function documentLabel(item: Faktura): string {
  if (item.document_type === 'kreditnota') {
    const hasRefunded = decimalSign(item.refunded_amount) > 0;
    const hasRemaining = decimalSign(item.remaining_refundable ?? item.gross_total) > 0;
    if (hasRefunded && !hasRemaining) {
      return t('Kreditnota (utbetalt)', 'Credit note (refunded)');
    }
    if (hasRefunded) {
      return t('Kreditnota (delvis utbetalt)', 'Credit note (partially refunded)');
    }
    return t('Kreditnota', 'Credit note');
  }
  if (item.status === 'utkast') return t('Utkast', 'Draft');
  const partialCredit =
    decimalSign(item.credited_amount) > 0 && item.payment_state !== 'kreditert';
  if (item.payment_state === null) {
    return item.credited_by_document_id === null
      ? t('Utstedt', 'Issued')
      : t('Kreditert', 'Credited');
  }
  const base = paymentLabel(item.payment_state, item.overdue);
  return partialCredit ? `${base} ${t('(delvis kreditert)', '(partially credited)')}` : base;
}

/**
 * Om kunden har betalt, slik serveren leste det av regnskapet.
 *
 * «Forfalt» bare fra serverens `overdue`, aldri ved å sammenligne
 * forfallsdatoen her: nettleserens klokke er ikke Norges, og hva som står
 * igjen, er det regnskapet som sier.
 */
export function paymentLabel(state: PaymentState, overdue: boolean): string {
  const labels: Record<PaymentState, string> = {
    ubetalt: t('Ubetalt', 'Unpaid'),
    delvis_betalt: t('Delvis betalt', 'Partially paid'),
    betalt: t('Betalt', 'Paid'),
    kreditert: t('Kreditert', 'Credited'),
    tapsfort: t('Tapsført', 'Written off'),
  };
  if (!overdue) return labels[state];
  return state === 'ubetalt'
    ? t('Forfalt', 'Overdue')
    : t(`${labels[state]}, forfalt`, `${labels[state]}, overdue`);
}

export function statusCell(item: Faktura): HTMLTableCellElement {
  const td = document.createElement('td');
  td.className = 'col-status';
  const stack = document.createElement('div');
  stack.className = 'status-cell-stack';

  const pill = document.createElement('span');
  pill.className = 'invoice-status-pill';
  pill.dataset.tone = detailStatusTone(item);
  pill.textContent = documentLabel(item);
  stack.append(pill);

  const sending = localizedSendingLabel(item.ehf_sending);
  if (sending !== null) {
    const ehfMeta = document.createElement('span');
    ehfMeta.className = 'invoice-ehf-meta';
    if (item.ehf_sending !== null) ehfMeta.dataset.ehfState = item.ehf_sending.status;
    ehfMeta.textContent = sending;
    stack.append(ehfMeta);
  }

  td.append(stack);
  return td;
}

/** En utstedt faktura kunden fortsatt skylder noe på. */
export function owing(item: Faktura): boolean {
  return item.payment_state === 'ubetalt' || item.payment_state === 'delvis_betalt';
}

export function paymentEntrySummary(item: Faktura, payment: InvoicePayment): string {
  const isForeign = item.currency_code !== 'NOK';
  const where = localizedPaymentAccountLabel(payment.payment_account);
  const extras: string[] = [];
  if (isForeign && payment.paid_nok) {
    extras.push(t(`betalt ${kroner(payment.paid_nok)}`, `paid ${kroner(payment.paid_nok)}`));
  }
  const fxRaw = payment.fx_gain_loss;
  const fxSign = decimalSign(fxRaw);
  if (fxSign > 0 && fxRaw !== undefined && fxRaw !== null) {
    const formatted = kroner(fxRaw);
    extras.push(t(`agio 8060: ${formatted}`, `FX gain 8060: ${formatted}`));
  } else if (fxSign < 0 && fxRaw !== undefined && fxRaw !== null) {
    const formatted = kroner(absDecimalString(fxRaw));
    extras.push(t(`disagio 8160: ${formatted}`, `FX loss 8160: ${formatted}`));
  }
  const overpayRaw = payment.overpayment_amount;
  if (decimalSign(overpayRaw) > 0 && overpayRaw !== undefined && overpayRaw !== null) {
    const formatted = kroner(overpayRaw);
    extras.push(
      t(`forskudd kunde 2900: ${formatted}`, `customer advance 2900: ${formatted}`),
    );
  }
  const extraText = extras.length > 0 ? ` (${extras.join(', ')})` : '';
  return t(
    `${isoDate(payment.paid_on)}, ${where}, bilag ${payment.voucher_no}${extraText}`,
    `${isoDate(payment.paid_on)}, ${where}, voucher ${payment.voucher_no}${extraText}`,
  );
}

// --- Vedlegg på faktura (EHF, kundeportal og e-post) -------------------------------

export function attachmentBadge(
  item: InvoiceAttachmentSummary,
  isDraft: boolean,
): { text: string; tone?: 'warn' | 'muted' } {
  if (item.included_in_ehf) return { text: t('Inkludert i EHF', 'Included in EHF') };
  if (isDraft) {
    return item.ehf_compatible
      ? { text: t('Inkluderes i EHF', 'Included in EHF on issue') }
      : {
          text: t(
            'Ikke støttet i EHF (kun portal/e-post)',
            'Not supported in EHF (portal/email only)',
          ),
          tone: 'warn',
        };
  }
  return { text: t('Kun portal og e-post', 'Portal and email only'), tone: 'muted' };
}

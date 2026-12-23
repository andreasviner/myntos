/**
 * Pure compact-view presentation helpers for the /faktura/ Send faktura review card.
 */
import type { Faktura, FakturaDraft } from '../api';
import { compactDate } from '../compact_card';
import { formatDecimalInput, kontonummer, todayIso } from '../format';
import { t } from '../i18n';
import { parseNorwegianNumber } from '../number_parse';
import type { Delivery } from '../peppol';
import { formatDecimal, formatMoney, localizedDocumentDiscount } from './labels';

/** Format a compact row figure without redundant "kr" on NOK lines (header shows currency). */
export function formatCompactRowAmount(amount: string, currencyCode: string): string {
  const formatted = formatMoney(amount, currencyCode);
  return (currencyCode || 'NOK').toUpperCase() === 'NOK'
    ? formatted.replace(/\s*kr$/, '')
    : formatted;
}

/** Round and trim trailing decimal zeros on VAT percentages ("25.000000" -> "25", "11.1100" -> "11,11"). */
export function formatCompactPercent(raw: string): string {
  const num = parseNorwegianNumber(raw, { decimals: 6, allowThousandsDot: false });
  if (num === null) return raw.trim() === '' ? '' : formatDecimalInput(raw);
  const rounded = Math.round(num * 100) / 100;
  return formatDecimalInput(String(rounded));
}

/** Trim trailing decimal zeros on line quantities ("1.0000" -> "1", "2.5000" -> "2,5"). */
export function formatCompactQuantity(raw: string): string {
  if (raw.trim() === '') return '1';
  const num = parseNorwegianNumber(raw, { decimals: 6 });
  if (num === null) return formatDecimalInput(raw);
  const rounded = Math.round(num * 10000) / 10000;
  return formatDecimalInput(String(rounded));
}

export interface CompactInvoiceLineItem {
  description: string;
  meta: string;
  amount: string;
}

/**
 * Compact header subtitle matching "Faktura 1042 · forfall 10. des." or
 * "Utkast · forfall 10. des." when the next number is not known yet.
 */
export function compactInvoiceSubtitle(
  saved: Pick<Faktura, 'document_number' | 'due_date' | 'document_type'>,
  options: { nextDocNumber?: string; isTest?: boolean } = {},
): string {
  const num = saved.document_number ?? (options.nextDocNumber?.trim() || null);
  const docLabel = options.isTest
    ? t('Testfaktura', 'Test invoice')
    : saved.document_type === 'kreditnota'
      ? num !== null
        ? t(`Kreditnota ${num}`, `Credit note ${num}`)
        : t('Utkast (kreditnota)', 'Draft (credit note)')
      : num !== null
        ? t(`Faktura ${num}`, `Invoice ${num}`)
        : t('Utkast', 'Draft');
  if (saved.due_date === null) return docLabel;
  const due = compactDate(saved.due_date, { omitYear: true });
  return `${docLabel} · ${t(`forfall ${due}`, `due ${due}`)}`;
}

/**
 * Format every invoice line cleanly for the compact card with description,
 * concise quantity × unit price metadata (plus discount when applied), and
 * right-aligned net amount.
 */
export function compactInvoiceLines(
  lines: readonly Faktura['lines'][number][],
  currencyCode: string,
  unitLabelOf: (code: string) => string = (code) => code,
): CompactInvoiceLineItem[] {
  return lines.map((line) => {
    const qty = formatCompactQuantity(line.quantity);
    const unit = unitLabelOf(line.unit_code).trim();
    const price = formatCompactRowAmount(line.unit_price, currencyCode);
    const discountPct = parseNorwegianNumber(line.discount_percent, {
      decimals: 6,
      allowThousandsDot: false,
    });
    const discountPart =
      discountPct !== null && discountPct > 0
        ? ` · -${formatCompactPercent(line.discount_percent)} %`
        : '';
    const qtyUnit = unit !== '' ? `${qty} ${unit}` : qty;
    return {
      description: line.description.trim() || t('Varelinje', 'Line item'),
      meta: `${qtyUnit} × ${price}${discountPart}`,
      amount: formatCompactRowAmount(line.net_amount, currencyCode),
    };
  });
}

/**
 * Format the VAT summary row cleanly ("Mva 25 %" when uniform, "Merverdiavgift"
 * when mixed, "Omvendt avgiftsplikt" when reverse charge applies).
 */
export function compactInvoiceVatRow(saved: Pick<Faktura, 'lines' | 'vat_total' | 'currency_code' | 'reverse_charge'>): {
  label: string;
  amount: string;
} {
  const amount = formatCompactRowAmount(saved.vat_total, saved.currency_code);
  if (saved.reverse_charge) {
    return {
      label: t('Omvendt avgiftsplikt', 'Reverse charge VAT'),
      amount,
    };
  }
  const rates = new Set(
    saved.lines
      .map((line) => formatCompactPercent(line.tax_rate_percent))
      .filter((r) => r !== ''),
  );
  if (rates.size === 1) {
    const [only] = [...rates];
    return {
      label: t(`Mva ${only} %`, `VAT ${only}%`),
      amount,
    };
  }
  return {
    label: t('Merverdiavgift', 'VAT'),
    amount,
  };
}

/** Short delivery value for the "Sendes med" row on the compact card. */
export function compactDeliveryLabel(
  how: Delivery,
  options: { waiting?: boolean; isTest?: boolean } = {},
): string {
  if (options.isTest) {
    return t('Test-PDF (sendes ikke)', 'Test PDF (not sent)');
  }
  if (options.waiting) {
    return t('Kontrollerer EHF …', 'Checking EHF …');
  }
  switch (how) {
    case 'ehf':
      return 'EHF';
    case 'not-registered':
      return t('EHF (må aktiveres)', 'EHF (activation required)');
    case 'not-on-peppol':
      return t('PDF (ikke på Peppol)', 'PDF (not on Peppol)');
    case 'pdf':
      return 'PDF';
  }
}

export interface CompactInvoiceRow {
  label: string;
  value: string;
  numeric?: boolean;
  stacked?: boolean;
  valueId?: string;
}

export interface CompactInvoiceSummaryRowsOptions {
  delivery: Delivery;
  waiting?: boolean;
  isTest?: boolean;
  companyCity?: string | null;
  today?: string;
}

/**
 * Build the compact summary rows below the itemized lines: always shows VAT and
 * delivery method, and surfaces every other explicitly set or non-default value
 * (discount, foreign exchange rate, non-default dates/delivery place/language,
 * references, attachments, and free text) while keeping plain everyday invoices
 * completely uncluttered.
 */
export function compactInvoiceSummaryRows(
  saved: Pick<
    Faktura,
    | 'lines'
    | 'vat_total'
    | 'currency_code'
    | 'reverse_charge'
    | 'document_discount_percent'
    | 'document_discount_amount'
    | 'allowance_total'
    | 'exchange_rate'
    | 'issue_date'
    | 'delivery_date'
    | 'delivery_place'
    | 'language'
    | 'buyer_reference'
    | 'order_reference'
    | 'sales_order_reference'
    | 'project_reference'
    | 'attachments'
    | 'note'
  >,
  options: CompactInvoiceSummaryRowsOptions,
): CompactInvoiceRow[] {
  const rows: CompactInvoiceRow[] = [];

  const docDiscountNote = localizedDocumentDiscount(
    saved.document_discount_percent,
    saved.document_discount_amount,
    saved.currency_code,
  );
  if (docDiscountNote !== null) {
    const pctNum = parseNorwegianNumber(saved.document_discount_percent ?? '', {
      decimals: 6,
      allowThousandsDot: false,
    });
    const discountLabel =
      pctNum !== null && pctNum > 0
        ? t(
            `Fakturarabatt ${formatCompactPercent(saved.document_discount_percent ?? '')} %`,
            `Invoice discount ${formatCompactPercent(saved.document_discount_percent ?? '')}%`,
          )
        : t('Fakturarabatt', 'Invoice discount');
    rows.push({
      label: discountLabel,
      value: `-${formatCompactRowAmount(saved.allowance_total ?? '0', saved.currency_code)}`,
      numeric: true,
    });
  }

  const vatRow = compactInvoiceVatRow(saved);
  rows.push({ label: vatRow.label, value: vatRow.amount, numeric: true });

  const currency = (saved.currency_code || 'NOK').toUpperCase();
  if (currency !== 'NOK') {
    const rateValue =
      saved.exchange_rate !== null &&
      saved.exchange_rate !== undefined &&
      saved.exchange_rate.trim() !== ''
        ? `1 ${currency} = ${formatDecimal(saved.exchange_rate)} NOK`
        : t('Hentes ved utstedelse', 'Fetched on issue');
    rows.push({
      label: t('Valutakurs', 'Exchange rate'),
      value: rateValue,
    });
  }

  rows.push({
    label: t('Sendes med', 'Sent via'),
    value: compactDeliveryLabel(options.delivery, {
      waiting: options.waiting,
      isTest: options.isTest,
    }),
    valueId: 'review-compact-delivery',
  });

  const today = options.today ?? todayIso();
  const currentYear = today.slice(0, 4);
  const effectiveIssueDate = saved.issue_date ?? today;

  if (saved.issue_date !== null && saved.issue_date !== today) {
    rows.push({
      label: t('Fakturadato', 'Invoice date'),
      value: compactDate(saved.issue_date, {
        omitYear: saved.issue_date.slice(0, 4) === currentYear,
      }),
      numeric: true,
    });
  }

  if (saved.delivery_date !== null && saved.delivery_date !== effectiveIssueDate) {
    rows.push({
      label: t('Levert', 'Delivered'),
      value: compactDate(saved.delivery_date, {
        omitYear: saved.delivery_date.slice(0, 4) === currentYear,
      }),
      numeric: true,
    });
  }

  const deliveryPlace = saved.delivery_place?.trim() ?? '';
  const defaultCity = options.companyCity?.trim() ?? '';
  if (
    deliveryPlace !== '' &&
    (defaultCity === '' || deliveryPlace.toLocaleLowerCase('nb') !== defaultCity.toLocaleLowerCase('nb'))
  ) {
    rows.push({
      label: t('Leveringssted', 'Delivery place'),
      value: deliveryPlace,
    });
  }

  if (saved.language === 'en') {
    rows.push({
      label: t('PDF-språk', 'PDF language'),
      value: t('Engelsk', 'English'),
    });
  }

  const buyerRef = saved.buyer_reference?.trim() ?? '';
  if (buyerRef !== '') {
    rows.push({
      label: t('Deres referanse', 'Your reference'),
      value: buyerRef,
    });
  }

  const orderRef = saved.order_reference?.trim() ?? '';
  if (orderRef !== '') {
    rows.push({
      label: t('Bestillingsnr.', 'Purchase order'),
      value: orderRef,
    });
  }

  const salesOrderRef = saved.sales_order_reference?.trim() ?? '';
  if (salesOrderRef !== '') {
    rows.push({
      label: t('Tilbud / ordre', 'Quote / order'),
      value: salesOrderRef,
    });
  }

  const projectRef = saved.project_reference?.trim() ?? '';
  if (projectRef !== '') {
    rows.push({
      label: t('Prosjekt', 'Project'),
      value: projectRef,
    });
  }

  const savedAtts = saved.attachments ?? [];
  if (savedAtts.length > 0) {
    const attText =
      savedAtts.length === 1
        ? savedAtts[0]!.filename
        : t(`${savedAtts.length} vedlegg`, `${savedAtts.length} attachments`);
    rows.push({
      label: t('Vedlegg', 'Attachments'),
      value: attText,
    });
  }

  const note = saved.note?.trim() ?? '';
  if (note !== '') {
    rows.push({
      label: t('Fritekst', 'Note'),
      value: note,
      stacked: true,
    });
  }

  return rows;
}

/** Calm single-line payment & account summary inside the compact card callout. */
export function compactPaymentMeta(
  saved: Pick<Faktura, 'seller_bank_account' | 'payment_reference' | 'payment_reference_auto'>,
  options: { nextKid?: string; isTest?: boolean; accountName?: string | null } = {},
): string | null {
  if (options.isTest) {
    return t(
      'Testfaktura: bokføres bare i testregnskapet og sendes ikke.',
      'Test invoice: posted to the test ledger only and not sent.',
    );
  }
  const parts: string[] = [];
  if (saved.seller_bank_account !== null) {
    const accountRef = kontonummer(saved.seller_bank_account);
    const name = options.accountName?.trim();
    parts.push(
      name
        ? t(`Konto ${accountRef} (${name})`, `Account ${accountRef} (${name})`)
        : t(`Konto ${accountRef}`, `Account ${accountRef}`),
    );
  }
  if (saved.payment_reference !== null) {
    parts.push(`KID ${saved.payment_reference}`);
  } else if (saved.payment_reference_auto) {
    const kidPreview = options.nextKid?.trim();
    parts.push(
      kidPreview
        ? `KID ${kidPreview}`
        : t('KID lages ved utstedelse', 'KID generated on issue'),
    );
  }
  return parts.length > 0 ? parts.join(' · ') : null;
}

/**
 * Decide whether a finished KI invoice proposal is complete enough to save and
 * land directly on the compact Send faktura card rather than expanding the
 * full 20-field editor.
 */
export function shouldAutoOpenCompactReview(options: {
  formWasCollapsed: boolean;
  hasBuyerName: boolean;
  proposal: Pick<FakturaDraft, 'lines'>;
  payloadOk: boolean;
}): boolean {
  return (
    options.formWasCollapsed &&
    options.hasBuyerName &&
    options.proposal.lines.length > 0 &&
    options.payloadOk
  );
}

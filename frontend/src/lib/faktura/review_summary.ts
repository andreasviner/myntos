/**
 * Structured «Alle detaljer» summary builder and renderer for the /faktura/
 * compact review card.
 *
 * Groups all § 5-1 legal fields into four scannable ledger sections (Buyer,
 * Dates & delivery, Amounts & lines, Payment & document) so opening «Alle
 * detaljer» feels as crisp and aligned as the compact summary above it.
 */
import type { BankAccount, Faktura } from '../api';
import { bankAccountDisplayName, resolveInvoiceBankAccount } from '../bank_account_kinds';
import { countryDisplayName } from '../countries';
import { el } from '../dom';
import { formatIban as formatIbanDisplay, isoDate, kontonummer, kroner, orgnummer, todayIso } from '../format';
import { t } from '../i18n';
import { logoLayoutLabel, normalizeLogoLayout } from '../logolayout';
import { normalizePdfStyle, pdfStyleLabel } from '../pdfstyle';
import { formatCompactPercent, formatCompactQuantity } from './compact_review';
import {
  decimalSign,
  formatDecimal,
  formatMoney,
  localizedDocumentDiscount,
  localizedLanguageLabel,
} from './labels';
import type { FakturaContext } from './state';

export type DetailRowKind = 'default' | 'num' | 'grand' | 'stack' | 'warn';

export interface ReviewDetailRow {
  label: string;
  value: string;
  kind?: DetailRowKind;
  noTranslate?: boolean;
}

export interface ReviewDetailLine {
  description: string;
  meta: string;
  amount: string;
}

export interface ReviewDetailSection {
  id: 'buyer' | 'dates' | 'amounts' | 'payment';
  title: string;
  lines?: ReviewDetailLine[];
  rows: ReviewDetailRow[];
}

export interface ReviewSummaryInput {
  units: readonly { code: string; label: string }[];
  hasLogo: boolean;
  logoLayout: string | null | undefined;
  nextKid: string;
  bankAccounts?: readonly BankAccount[];
  today?: string;
}

/** Build structured invoice line rows with trimmed decimals, VAT, and net total. */
export function buildReviewDetailLines(
  saved: Faktura,
  units: readonly { code: string; label: string }[],
): ReviewDetailLine[] {
  const unitName = (code: string): string =>
    units.find((entry) => entry.code === code)?.label ?? code;
  return saved.lines.map((line) => {
    const description = line.description.trim() || t('(uten beskrivelse)', '(no description)');
    const qty = formatCompactQuantity(line.quantity);
    const price = formatMoney(line.unit_price, saved.currency_code);
    const discountPart =
      decimalSign(line.discount_percent) > 0
        ? ` · -${formatCompactPercent(line.discount_percent)} %`
        : '';
    const vatPart = saved.reverse_charge
      ? t('omvendt avgiftsplikt', 'reverse charge')
      : t(
          `${formatCompactPercent(line.tax_rate_percent)} % mva`,
          `${formatCompactPercent(line.tax_rate_percent)}% VAT`,
        );
    return {
      description,
      meta: `${qty} ${unitName(line.unit_code)} × ${price}${discountPart} · ${vatPart}`,
      amount: formatMoney(line.net_amount, saved.currency_code),
    };
  });
}

/** Pure data builder for the four «Alle detaljer» sections on `/faktura/`. */
export function buildReviewSummarySections(
  saved: Faktura,
  input: ReviewSummaryInput,
): ReviewDetailSection[] {
  const buyerAddress = [
    saved.buyer_address_line,
    [saved.buyer_postal_code, saved.buyer_city]
      .filter((part) => part !== null && part !== '')
      .join(' '),
    saved.buyer_country && saved.buyer_country.toUpperCase() !== 'NO'
      ? countryDisplayName(saved.buyer_country)
      : null,
  ]
    .filter((part) => part !== null && part !== '')
    .join(', ');

  const buyerRows: ReviewDetailRow[] = [
    { label: t('Navn', 'Name'), value: saved.buyer_name || '–', noTranslate: Boolean(saved.buyer_name) },
    {
      label: t('Type', 'Type'),
      value: saved.buyer_is_business
        ? t('Næringsdrivende (bokføringspliktig)', 'Business (bookkeeping obligation)')
        : t('Privatperson (forbruker)', 'Private individual (consumer)'),
    },
  ];
  if (saved.buyer_orgnr !== null) {
    buyerRows.push({
      label: t('Org.nr.', 'Org. no.'),
      value: orgnummer(saved.buyer_orgnr),
      kind: 'num',
    });
    if (buyerAddress !== '') {
      buyerRows.push({ label: t('Adresse', 'Address'), value: buyerAddress, noTranslate: true });
    }
  } else {
    const missingId =
      saved.buyer_address_line === null && saved.buyer_postal_code === null;
    buyerRows.push({
      label: t('Identifisert med', 'Identified by'),
      value:
        buyerAddress ||
        t(
          'ingenting, og § 5-1-2 krever adresse eller organisasjonsnummer',
          'nothing, and § 5-1-2 requires an address or organisation number',
        ),
      kind: missingId ? 'warn' : 'default',
      noTranslate: buyerAddress !== '',
    });
  }
  if (saved.buyer_reference) {
    buyerRows.push({
      label: t('Deres referanse', 'Your reference'),
      value: saved.buyer_reference,
      noTranslate: true,
    });
  }
  if (saved.order_reference) {
    buyerRows.push({
      label: t('Bestillingsnummer (PO)', 'Purchase order (PO)'),
      value: saved.order_reference,
      noTranslate: true,
    });
  }
  if (saved.sales_order_reference) {
    buyerRows.push({
      label: t('Vårt tilbud/ordre', 'Our quote/order'),
      value: saved.sales_order_reference,
      noTranslate: true,
    });
  }
  if (saved.project_reference) {
    buyerRows.push({
      label: t('Prosjekt', 'Project'),
      value: saved.project_reference,
      noTranslate: true,
    });
  }

  const today = input.today ?? todayIso();
  const dateRows: ReviewDetailRow[] = [
    {
      label: t('Fakturadato', 'Invoice date'),
      value:
        saved.issue_date !== null
          ? isoDate(saved.issue_date)
          : t(
              `settes ved utstedelse (${isoDate(today)})`,
              `set at issue (${isoDate(today)})`,
            ),
      kind: saved.issue_date !== null ? 'num' : 'default',
    },
    {
      label: t('Levert', 'Delivered'),
      value: saved.delivery_date === null ? '–' : isoDate(saved.delivery_date),
      kind: 'num',
    },
    {
      label: t('Leveringssted', 'Delivery place'),
      value: saved.delivery_place ?? '–',
      noTranslate: Boolean(saved.delivery_place),
    },
    {
      label: t('Forfall', 'Due date'),
      value: saved.due_date === null ? '–' : isoDate(saved.due_date),
      kind: 'num',
    },
  ];

  const amountRows: ReviewDetailRow[] = [];
  const docDiscountNote = localizedDocumentDiscount(
    saved.document_discount_percent,
    saved.document_discount_amount,
    saved.currency_code,
  );
  if (docDiscountNote !== null) {
    amountRows.push({
      label: t('Fakturarabatt', 'Invoice discount'),
      value: `${docDiscountNote} (-${formatMoney(saved.allowance_total ?? '0', saved.currency_code)})`,
      kind: 'num',
    });
  }
  amountRows.push(
    {
      label: t('Sum eks. mva', 'Subtotal excl. VAT'),
      value: formatMoney(saved.net_total, saved.currency_code),
      kind: 'num',
    },
    {
      label: t('Merverdiavgift', 'VAT'),
      value: formatMoney(saved.vat_total, saved.currency_code),
      kind: 'num',
    },
    {
      label: t('Å betale', 'Total due'),
      value: formatMoney(saved.gross_total, saved.currency_code),
      kind: 'grand',
    },
  );
  if (saved.currency_code !== 'NOK') {
    const rateInfo =
      saved.exchange_rate !== null && saved.exchange_rate !== undefined
        ? `1 ${saved.currency_code} = ${formatDecimal(saved.exchange_rate)} NOK` +
          (saved.exchange_rate_date ? ` (${isoDate(saved.exchange_rate_date)})` : '')
        : t(
            'hentes automatisk fra Norges Bank ved utstedelse',
            'fetched automatically from Norges Bank on issue',
          );
    amountRows.push({
      label: t('Valuta og kurs', 'Currency and rate'),
      value: `${saved.currency_code} (${rateInfo})`,
    });
    if (saved.vat_total_nok !== null && saved.vat_total_nok !== undefined) {
      amountRows.push({
        label: t('Mva i NOK (§ 5-1-1 nr. 6)', 'VAT in NOK (§ 5-1-1 no. 6)'),
        value: kroner(saved.vat_total_nok),
        kind: 'num',
      });
    }
    if (saved.gross_total_nok !== null && saved.gross_total_nok !== undefined) {
      amountRows.push({
        label: t('Totalt i NOK', 'Total in NOK'),
        value: kroner(saved.gross_total_nok),
        kind: 'num',
      });
    }
  }

  const matchedAccount = resolveInvoiceBankAccount(saved, input.bankAccounts ?? []);
  const bankAccountName = bankAccountDisplayName(matchedAccount);
  const payToValue =
    saved.seller_bank_account === null
      ? t(
          'ingen konto lagt inn, legg den inn under Innstillinger for selskapet → Selskapet',
          'no account added, add one under Company settings → Company',
        )
      : bankAccountName
        ? `${kontonummer(saved.seller_bank_account)} · ${bankAccountName}`
        : kontonummer(saved.seller_bank_account);

  const paymentRows: ReviewDetailRow[] = [
    {
      label: t('Betales til', 'Pay to'),
      value: payToValue,
      kind: saved.seller_bank_account === null ? 'warn' : 'num',
    },
    {
      label: 'KID',
      value:
        saved.payment_reference !== null
          ? saved.payment_reference
          : saved.payment_reference_auto
            ? t(
                `settes ved utstedelse${input.nextKid === '' ? '' : `, trolig ${input.nextKid}`}`,
                `set at issue${input.nextKid === '' ? '' : `, likely ${input.nextKid}`}`,
              )
            : t('ingen', 'none'),
      kind: saved.payment_reference !== null ? 'num' : 'default',
    },
  ];
  if (saved.seller_iban) {
    const bicPart = saved.seller_bic ? ` · BIC/SWIFT ${saved.seller_bic}` : '';
    paymentRows.push({
      label: 'IBAN / BIC',
      value: `${formatIbanDisplay(saved.seller_iban)}${bicPart}`,
      kind: 'num',
    });
  }
  paymentRows.push(
    { label: t('Språk på PDF', 'PDF language'), value: localizedLanguageLabel(saved.language) },
    {
      label: t('Utseende på PDF', 'PDF style'),
      value: pdfStyleLabel(normalizePdfStyle(saved.pdf_style)),
    },
  );
  if (input.hasLogo) {
    paymentRows.push({
      label: t('Firmalogo på PDF', 'Company logo on PDF'),
      value: logoLayoutLabel(normalizeLogoLayout(input.logoLayout)),
    });
  }
  if (saved.markings.length > 0) {
    paymentRows.push({ label: t('Merking', 'Markings'), value: saved.markings.join(' · ') });
  }
  const savedAtts = saved.attachments ?? [];
  if (savedAtts.length > 0) {
    const ehfAtts = savedAtts.filter((a) => a.ehf_compatible);
    const nonEhfAtts = savedAtts.filter((a) => !a.ehf_compatible);
    const parts: string[] = [];
    if (ehfAtts.length > 0) {
      parts.push(
        t(
          `${ehfAtts.length} vedlegg i EHF: `,
          ehfAtts.length === 1
            ? '1 attachment in EHF: '
            : `${ehfAtts.length} attachments in EHF: `,
        ) + ehfAtts.map((a) => a.filename).join(', '),
      );
    }
    if (nonEhfAtts.length > 0) {
      parts.push(
        t(
          `${nonEhfAtts.length} kun på portal/e-post: `,
          `${nonEhfAtts.length} portal/email only: `,
        ) + nonEhfAtts.map((a) => a.filename).join(', '),
      );
    }
    paymentRows.push({
      label: t('Vedlegg', 'Attachments'),
      value: parts.join(' · '),
      kind: 'stack',
    });
  }
  if (saved.note !== null && saved.note !== '') {
    paymentRows.push({
      label: t('Fritekst', 'Note'),
      value: saved.note,
      kind: 'stack',
      noTranslate: true,
    });
  }

  return [
    { id: 'buyer', title: t('Kjøper', 'Buyer'), rows: buyerRows },
    { id: 'dates', title: t('Dato og levering', 'Dates and delivery'), rows: dateRows },
    {
      id: 'amounts',
      title: t('Beløp', 'Amounts'),
      lines: buildReviewDetailLines(saved, input.units),
      rows: amountRows,
    },
    { id: 'payment', title: t('Betaling og dokument', 'Payment and document'), rows: paymentRows },
  ];
}

/** Render the grouped «Alle detaljer» sections into `#review-summary`. */
export function renderSummary(ctx: FakturaContext, saved: Faktura): void {
  const sections = buildReviewSummarySections(saved, {
    units: ctx.state.catalogue.units,
    hasLogo: ctx.state.currentLogoDataUrl !== null,
    logoLayout: ctx.state.company.logo_layout,
    nextKid: ctx.state.nextKid,
    bankAccounts: ctx.state.company.bank_accounts,
  });

  const host = el<HTMLElement>('#review-summary');
  host.replaceChildren();

  for (const section of sections) {
    const group = document.createElement('section');
    group.className = 'compact-detail-group';

    const title = document.createElement('h4');
    title.className = 'compact-detail-group__title';
    title.textContent = section.title;
    group.append(title);

    if (section.lines && section.lines.length > 0) {
      const ul = document.createElement('ul');
      ul.className = 'compact-detail-lines';
      for (const line of section.lines) {
        const li = document.createElement('li');
        li.className = 'compact-detail-line';
        const main = document.createElement('div');
        main.className = 'compact-detail-line__main';
        const desc = document.createElement('span');
        desc.className = 'compact-detail-line__desc';
        desc.textContent = line.description;
        desc.setAttribute('data-no-translate', '');
        const meta = document.createElement('span');
        meta.className = 'compact-detail-line__meta';
        meta.textContent = line.meta;
        main.append(desc, meta);
        const amt = document.createElement('span');
        amt.className = 'compact-detail-line__amount';
        amt.textContent = line.amount;
        li.append(main, amt);
        ul.append(li);
      }
      group.append(ul);
    }

    const dl = document.createElement('dl');
    dl.className = 'compact-detail-list';
    for (const row of section.rows) {
      const wrap = document.createElement('div');
      wrap.className = 'compact-detail-row';
      if (row.kind === 'num') wrap.classList.add('compact-detail-row--num');
      if (row.kind === 'grand') wrap.classList.add('compact-detail-row--grand');
      if (row.kind === 'stack') wrap.classList.add('compact-detail-row--stack');
      const dt = document.createElement('dt');
      dt.textContent = row.label;
      const dd = document.createElement('dd');
      dd.textContent = row.value;
      if (row.kind === 'warn') dd.dataset.tone = 'warn';
      if (row.noTranslate) dd.setAttribute('data-no-translate', '');
      wrap.append(dt, dd);
      dl.append(wrap);
    }
    group.append(dl);
    host.append(group);
  }
}

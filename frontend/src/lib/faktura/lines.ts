/**
 * Invoice line editor, VAT availability, FX currency conversion, document discount, totals, and payload builder.
 */
import { normaliseAmount } from '../amount';
import {
  ApiError,
  getExchangeRate,
  type InvoiceLanguage,
  type LinePayload,
  type SalesTaxOption,
} from '../api';
import { createRequestSequence, type RequestSequence } from '../async_guards';
import { el, show } from '../dom';
import {
  formatDecimalInput,
  formatExchangeRateValue,
  formatPriceInput,
  isoDate,
  kroner,
  todayIso,
} from '../format';
import { t } from '../i18n';
import { parseNorwegianAmount } from '../number_parse';
import { isVatActiveOn } from '../oppgjor';
import { parseInvoiceLines, productToInvoiceLine, type RawInvoiceLine } from '../produkter';
import { DOCUMENT_TEXT_ATTR, documentLanguage } from '../spellcheck';
import { buildFakturaBookingContext } from './booking_context';
import { blankBuyerField, getBuyerField } from './buyer_fields';
import { computeInvoiceTotalsExact } from './decimal_math';
import { blank, focusLineField, setField, value } from './dom';
import {
  EXEMPT_SALES_ACCOUNT,
  NO_VAT_CODE,
  UNREGISTERED_EXEMPT_VALUE,
  formatMoney,
  isExemptSalesAccount,
  parseTaxSelectValue,
  selectValueForLine,
} from './labels';
import type { FakturaContext } from './state';

// --- The line editor ---------------------------------------------------------
//
// Lines are DOM rows read back on submit rather than a mirrored array. The form
// is the state; a second copy would only be a way for the two to disagree.

export function addLine(ctx: FakturaContext, preset?: LinePayload, source?: 'ki'): void {
  const index = ctx.dom.linesBox.children.length + 1;
  const row = document.createElement('div');
  row.className = 'line';
  row.dataset.line = String(index);
  if (source !== undefined) row.dataset.source = source;
  if (preset?.income_account_number) {
    row.dataset.incomeAccount = preset.income_account_number;
  }

  // The number is what the review's findings name («linje 2 mangler …»), so
  // it stays on screen. «Linje» is spelled out on a phone, where each line is
  // a box of its own; on a wide screen the number heads its row.
  const head = document.createElement('div');
  head.className = 'line-head';
  const label = document.createElement('span');
  label.className = 'line-no';
  const word = document.createElement('span');
  word.className = 'line-word';
  word.textContent = t('Linje ', 'Line ');
  const number = document.createElement('span');
  number.className = 'line-number';
  label.append(word, number);
  head.append(label);
  if (source === 'ki') {
    // Said out loud, as /ki promises: a proposed line and a typed one must not
    // look the same to the person about to issue the document. On a wide
    // screen the row has room for «KI» only; the rest is still there for a
    // screen reader, and on hover.
    const badge = document.createElement('span');
    badge.className = 'line-source';
    badge.title = t('Foreslått av KI', 'Suggested by AI');
    const long = document.createElement('span');
    long.className = 'source-long';
    long.textContent = t('Foreslått av ', 'Suggested by ');
    badge.append(long, t('KI', 'AI'));
    head.append(badge);
  }

  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'btn-link line-remove';
  remove.textContent = t('Fjern', 'Remove');
  remove.addEventListener('click', () => {
    row.remove();
    renumber(ctx);
    recalculate(ctx);
  });

  const description = document.createElement('input');
  description.type = 'text';
  description.name = 'description';
  description.maxLength = 500;
  description.placeholder = t('Hva er solgt?', 'What was sold?');
  description.required = true;
  description.setAttribute(DOCUMENT_TEXT_ATTR, '');
  description.spellcheck = true;
  description.lang = documentLanguage(value(ctx.dom.form, 'language'));
  description.value = preset?.description ?? '';

  const quantity = numberInput(
    ctx,
    'quantity',
    formatDecimalInput(preset?.quantity ?? '1'),
    t('Antall', 'Quantity'),
  );
  const unit = document.createElement('select');
  unit.name = 'unit_code';
  for (const entry of ctx.state.catalogue.units) {
    const option = document.createElement('option');
    option.value = entry.code;
    option.textContent = entry.label;
    unit.append(option);
  }
  unit.value = preset?.unit_code ?? ctx.state.catalogue.default_unit;

  const price = numberInput(
    ctx,
    'unit_price',
    formatPriceInput(preset?.unit_price ?? ''),
    t('Pris', 'Price'),
  );

  // Only the codes this company may actually sell under. Making the wrong
  // answer unavailable beats catching it afterwards, which is the same call
  // the backend makes when it lets a model propose lines. A company outside
  // Merverdiavgiftsregisteret may not charge output VAT at all
  // (merverdiavgiftsloven § 15-14), so it only gets 0 % options: ordinary
  // pre-registration turnover (3100, counts toward 50 000 kr) and exempt
  // kap. 3 turnover (3200, excluded from 50 000 kr).
  const tax = document.createElement('select');
  tax.name = 'tax_code';
  const vatActive = invoiceVatActive(ctx);
  const isBusiness = ctx.state.company.orgnr !== null;
  const initialTaxValue = selectValueForLine(vatActive, isBusiness, preset, defaultTaxCode(ctx));
  for (const option of sellableTaxOptions(ctx, initialTaxValue)) {
    const node = document.createElement('option');
    node.value = option.tax_code;
    node.textContent = option.label;
    node.title = option.note;
    tax.append(node);
  }
  tax.value = initialTaxValue;
  if (initialTaxValue === UNREGISTERED_EXEMPT_VALUE && !isExemptSalesAccount(row.dataset.incomeAccount)) {
    row.dataset.incomeAccount = EXEMPT_SALES_ACCOUNT;
  }

  const discount = numberInput(
    ctx,
    'discount_percent',
    formatDecimalInput(preset?.discount_percent ?? '0'),
    t('Rabatt %', 'Discount %'),
  );

  const amount = document.createElement('span');
  amount.dataset.lineAmount = '';
  const amountCell = document.createElement('div');
  amountCell.className = 'cell cell-amount';
  amountCell.append(caption(ctx, t('Beløp', 'Amount')), amount);

  // In the order of the column headings: on a wide screen the grid places
  // the cells by order alone, so this list *is* the column order.
  row.append(
    head,
    lineCell(ctx, t('Beskrivelse', 'Description'), description, 'cell-desc'),
    lineCell(ctx, t('Antall', 'Quantity'), quantity),
    lineCell(ctx, t('Enhet', 'Unit'), unit),
    lineCell(ctx, t('Pris', 'Price'), price),
    lineCell(ctx, t('Mva', 'VAT'), tax, 'cell-tax'),
    lineCell(ctx, t('Rabatt %', 'Discount %'), discount),
    amountCell,
    remove,
  );
  for (const input of [quantity, price, discount]) {
    input.addEventListener('input', () => recalculate(ctx));
  }
  tax.addEventListener('change', () => {
    const resolved = parseTaxSelectValue(tax.value, row.dataset.incomeAccount);
    if (resolved.income_account_number) {
      row.dataset.incomeAccount = resolved.income_account_number;
    } else {
      delete row.dataset.incomeAccount;
    }
    recalculate(ctx);
  });
  ctx.dom.linesBox.append(row);
  renumber(ctx);
  recalculate(ctx);
}

/** One field of a line, wrapped in its own label so it is named on every screen. */
export function lineCell(ctx: FakturaContext, 
  text: string,
  control: HTMLInputElement | HTMLSelectElement,
  className?: string,
): HTMLLabelElement {
  const label = document.createElement('label');
  label.className = className === undefined ? 'cell' : `cell ${className}`;
  label.append(caption(ctx, text), control);
  return label;
}

export function caption(_ctx: FakturaContext, text: string): HTMLSpanElement {
  const span = document.createElement('span');
  span.className = 'cell-label';
  span.textContent = text;
  return span;
}

/** Whether VAT registration applies on the invoice's delivery date, issue date, or today. */
export function invoiceVatActive(ctx: FakturaContext): boolean {
  const onDate = blank(ctx.dom, 'delivery_date') ?? blank(ctx.dom, 'issue_date') ?? todayIso();
  return isVatActiveOn(ctx.state.company, onDate);
}

/** The code a new line starts on. */
export function defaultTaxCode(ctx: FakturaContext): string {
  if (!invoiceVatActive(ctx)) return NO_VAT_CODE;
  return ctx.state.catalogue.tax_options[0]?.tax_code ?? '3';
}

/**
 * Which VAT codes this company's lines may carry.
 *
 * `keep` is a code already on the line being drawn: a stored draft, or one a
 * previous state of the company allowed. It is added back if the filter would
 * drop it, because a `<select>` whose value is not among its options shows the
 * wrong code without saying it changed, and that is exactly the mistake this
 * function exists to prevent.
 */
export function sellableTaxOptions(
  ctx: FakturaContext,
  keep?: string,
  vatActiveOverride?: boolean,
): SalesTaxOption[] {
  const active = vatActiveOverride ?? invoiceVatActive(ctx);
  if (active) return ctx.state.catalogue.tax_options;
  const baseNoVat = ctx.state.catalogue.tax_options.find((option) => option.tax_code === NO_VAT_CODE);
  const options: SalesTaxOption[] = baseNoVat ? [baseNoVat] : [];
  if (ctx.state.company.orgnr !== null) {
    options.push({
      tax_code: UNREGISTERED_EXEMPT_VALUE,
      label: t('Unntatt mva (utenfor mva-loven)', 'VAT-exempt (outside VAT Act)'),
      income_account: EXEMPT_SALES_ACCOUNT,
      rate_percent: '0',
      note: t(
        'Utenfor merverdiavgiftsloven (kap. 3), f.eks. helse, undervisning eller kultur. Føres på konto 3200 og teller ikke mot 50 000 kr-grensen.',
        'Outside the VAT Act (Ch. 3), e.g. healthcare, education, or culture. Posted to account 3200 and excluded from the 50 000 kr threshold.',
      ),
    });
  }
  if (keep && !options.some((option) => option.tax_code === keep)) {
    const kept = ctx.state.catalogue.tax_options.find((option) => option.tax_code === keep);
    if (kept) options.push(kept);
  }
  return options.length > 0 ? options : ctx.state.catalogue.tax_options;
}

/** Re-sync VAT banner and line tax selects when delivery_date moves across a VAT boundary. */
export function syncInvoiceVatState(ctx: FakturaContext): void {
  const active = invoiceVatActive(ctx);
  const isBusiness = ctx.state.company.orgnr !== null;
  show(el('#vat-note'), ctx.state.mayWrite && !active);
  const options = sellableTaxOptions(ctx);
  const allowedCodes = new Set(options.map((option) => option.tax_code));
  for (const row of ctx.dom.linesBox.querySelectorAll<HTMLDivElement>('.line')) {
    const select = row.querySelector<HTMLSelectElement>('select[name="tax_code"]');
    if (select === null) continue;
    const prev = select.value;
    select.replaceChildren(
      ...options.map((option) => {
        const node = document.createElement('option');
        node.value = option.tax_code;
        node.textContent = option.label;
        node.title = option.note;
        return node;
      }),
    );
    let next = allowedCodes.has(prev) ? prev : defaultTaxCode(ctx);
    if (active && prev === UNREGISTERED_EXEMPT_VALUE && allowedCodes.has('6')) {
      next = '6';
    } else if (!active && isBusiness && prev === '6' && allowedCodes.has(UNREGISTERED_EXEMPT_VALUE)) {
      next = UNREGISTERED_EXEMPT_VALUE;
    }
    select.value = next;
    const resolved = parseTaxSelectValue(next, row.dataset.incomeAccount);
    if (resolved.income_account_number) {
      row.dataset.incomeAccount = resolved.income_account_number;
    } else {
      delete row.dataset.incomeAccount;
    }
  }
  recalculate(ctx);
}

export function numberInput(_ctx: FakturaContext, name: string, value: string, placeholder: string): HTMLInputElement {
  const input = document.createElement('input');
  input.type = 'text';
  input.inputMode = 'decimal';
  input.name = name;
  input.value = value;
  input.placeholder = placeholder;
  return input;
}

export function renumber(ctx: FakturaContext): void {
  [...ctx.dom.linesBox.children].forEach((row, index) => {
    const number = row.querySelector('.line-number');
    if (number !== null) number.textContent = String(index + 1);
    // «Fjern» five times over is five buttons with one name to a screen reader.
    row
      .querySelector('.line-remove')
      ?.setAttribute('aria-label', t(`Fjern linje ${index + 1}`, `Remove line ${index + 1}`));
  });
}

export function rawLinesFromDom(ctx: FakturaContext): RawInvoiceLine[] {
  return [...ctx.dom.linesBox.querySelectorAll<HTMLDivElement>('.line')].map((row) => {
    const resolved = parseTaxSelectValue(value(row, 'tax_code'), row.dataset.incomeAccount);
    return {
      description: value(row, 'description'),
      quantity: value(row, 'quantity'),
      unit_price: value(row, 'unit_price'),
      tax_code: resolved.tax_code,
      unit_code: value(row, 'unit_code'),
      discount_percent: value(row, 'discount_percent'),
      income_account_number: resolved.income_account_number,
    };
  });
}

export function selectedCurrency(ctx: FakturaContext): string {
  return (value(ctx.dom.form, 'currency_code') || 'NOK').toUpperCase();
}

export function parsedExchangeRate(ctx: FakturaContext): number {
  const raw = value(ctx.dom.form, 'exchange_rate');
  if (raw === '') return 0;
  const normalised = parseNorwegianAmount(raw, { decimals: 8, allowThousandsDot: false });
  if (normalised === null) return 0;
  const num = Number(normalised);
  return Number.isFinite(num) && num > 0 ? num : 0;
}

const fxRateSequences = new WeakMap<FakturaContext, RequestSequence>();

function fxRateSequence(ctx: FakturaContext): RequestSequence {
  let seq = fxRateSequences.get(ctx);
  if (seq === undefined) {
    seq = createRequestSequence();
    fxRateSequences.set(ctx, seq);
  }
  return seq;
}

export function syncFxUI(ctx: FakturaContext): void {
  fxRateSequence(ctx).invalidate();
  el<HTMLButtonElement>('#fx-fetch-rate').disabled = false;
  const currency = selectedCurrency(ctx);
  const isForeign = currency !== 'NOK';
  show(el('#fx-rate-box'), isForeign);
  el('#fx-currency-unit').textContent = currency;
  if (!isForeign) {
    setField(ctx.dom, 'exchange_rate', '');
    setField(ctx.dom, 'exchange_rate_date', '');
    el('#fx-rate-hint').textContent = t(
      'La feltet stå tomt for å hente Norges Banks midkurs automatisk ved utstedelse, ' +
        'eller hent kurs nå for forhåndsvisning av mva i NOK (§ 5-1-1 nr. 6).',
      "Leave empty to fetch Norges Bank's mid-rate automatically on issue, " +
        'or fetch the rate now to preview VAT in NOK (§ 5-1-1 no. 6).',
    );
  }
  syncDocumentDiscountUI(ctx);
}

export function fxPayload(ctx: FakturaContext):
  | {
      ok: true;
      value: {
        currency_code: string;
        exchange_rate?: string | null;
        exchange_rate_date?: string | null;
      };
    }
  | { ok: false; message: string; focusName: string } {
  const currency = selectedCurrency(ctx);
  if (currency === 'NOK') {
    return { ok: true, value: { currency_code: 'NOK' } };
  }
  const rawRate = value(ctx.dom.form, 'exchange_rate');
  const rateDate = blank(ctx.dom, 'exchange_rate_date');
  if (rawRate === '') {
    if (ctx.state.editing !== null) {
      return {
        ok: true,
        value: { currency_code: currency, exchange_rate: null, exchange_rate_date: null },
      };
    }
    return { ok: true, value: { currency_code: currency } };
  }
  const normalised = parseNorwegianAmount(rawRate, { decimals: 8, allowThousandsDot: false });
  if (normalised === null) {
    return {
      ok: false,
      message: t('Valutakurs må være et gyldig tall.', 'Exchange rate must be a valid number.'),
      focusName: 'exchange_rate',
    };
  }
  return {
    ok: true,
    value: {
      currency_code: currency,
      exchange_rate: normalised,
      exchange_rate_date: rateDate,
    },
  };
}

export async function fetchNorgesBankRate(ctx: FakturaContext): Promise<void> {
  const currency = selectedCurrency(ctx);
  if (currency === 'NOK') return;
  const seq = fxRateSequence(ctx);
  const ticket = seq.next();
  const btn = el<HTMLButtonElement>('#fx-fetch-rate');
  const hint = el('#fx-rate-hint');
  const lookupDate = blank(ctx.dom, 'issue_date') ?? blank(ctx.dom, 'delivery_date') ?? todayIso();
  btn.disabled = true;
  hint.textContent = t(
    `Henter kurs for ${currency} fra Norges Bank …`,
    `Fetching ${currency} rate from Norges Bank …`,
  );
  try {
    const rate = await getExchangeRate(ctx.state.company.id, currency, lookupDate);
    if (!seq.isCurrent(ticket) || selectedCurrency(ctx) !== currency) return;
    const formattedRate = formatExchangeRateValue(rate.exchange_rate);
    setField(ctx.dom, 'exchange_rate', formattedRate);
    setField(ctx.dom, 'exchange_rate_date', rate.quoted_on);
    hint.textContent = t(
      `Norges Bank midkurs per ${isoDate(rate.quoted_on)}: 1 ${rate.currency_code} = ${formattedRate} NOK.`,
      `Norges Bank mid-rate on ${isoDate(rate.quoted_on)}: 1 ${rate.currency_code} = ${formattedRate} NOK.`,
    );
    recalculate(ctx);
  } catch (error: unknown) {
    if (!seq.isCurrent(ticket) || selectedCurrency(ctx) !== currency) return;
    hint.textContent =
      error instanceof ApiError
        ? error.message
        : t(
            `Fant ikke kurs for ${currency} fra Norges Bank. Oppgi kurs manuelt.`,
            `Could not find ${currency} rate from Norges Bank. Enter the rate manually.`,
          );
  } finally {
    if (seq.isCurrent(ticket)) btn.disabled = false;
  }
}

export function syncDocumentDiscountUI(ctx: FakturaContext): void {
  const mode = value(ctx.dom.form, 'document_discount_mode') || 'none';
  const wrap = el('#doc-discount-value-wrap');
  const label = el('#doc-discount-value-label');
  const currency = selectedCurrency(ctx);
  show(wrap, mode !== 'none');
  label.textContent =
    mode === 'percent'
      ? t('Prosentrabatt (%)', 'Percentage discount (%)')
      : t(
          `Rabatt eks. mva (${currency === 'NOK' ? 'kr' : currency})`,
          `Discount excl. VAT (${currency})`,
        );
  recalculate(ctx);
}

export function documentDiscountPayload(ctx: FakturaContext):
  | {
      ok: true;
      value: {
        document_discount_percent: string;
        document_discount_amount: string;
      };
    }
  | { ok: false; message: string; focusName: string } {
  const mode = value(ctx.dom.form, 'document_discount_mode') || 'none';
  const raw = value(ctx.dom.form, 'document_discount_value');
  if (mode === 'percent' && raw !== '') {
    const normalised = normaliseAmount(raw, 4);
    if (normalised === null) {
      return {
        ok: false,
        message: t(
          'Fakturarabatt må være et gyldig tall.',
          'Invoice discount must be a valid number.',
        ),
        focusName: 'document_discount_value',
      };
    }
    return {
      ok: true,
      value: { document_discount_percent: normalised, document_discount_amount: '0.00' },
    };
  }
  if (mode === 'amount' && raw !== '') {
    const normalised = normaliseAmount(raw, 2);
    if (normalised === null) {
      return {
        ok: false,
        message: t(
          'Fakturarabatt må være et gyldig tall.',
          'Invoice discount must be a valid number.',
        ),
        focusName: 'document_discount_value',
      };
    }
    return {
      ok: true,
      value: { document_discount_percent: '0', document_discount_amount: normalised },
    };
  }
  return {
    ok: true,
    value: { document_discount_percent: '0', document_discount_amount: '0.00' },
  };
}

/**
 * A local preview of the line and document totals.
 *
 * Deliberately a *preview*: the backend computes the real figures, VAT per
 * § 5-1-5 group rather than per line, and those are what get posted and
 * printed. This is only so the person typing can see roughly where they are
 * before saving, which is why nothing here is ever sent anywhere.
 */
export function recalculate(ctx: FakturaContext): void {
  const currency = selectedCurrency(ctx);
  const rows = [...ctx.dom.linesBox.querySelectorAll<HTMLDivElement>('.line')];
  const reverseCharge =
    ctx.dom.form.querySelector<HTMLInputElement>('[name="reverse_charge"]')?.checked === true;
  const modeRaw = value(ctx.dom.form, 'document_discount_mode') || 'none';
  const discountMode: 'none' | 'percent' | 'amount' =
    modeRaw === 'percent' || modeRaw === 'amount' ? modeRaw : 'none';

  const totals = computeInvoiceTotalsExact({
    lines: rows.map((row) => ({
      quantity: value(row, 'quantity'),
      unitPrice: value(row, 'unit_price'),
      discountPercent: value(row, 'discount_percent'),
      ratePercent: catalogueRatePercentString(ctx, value(row, 'tax_code')),
    })),
    discountMode,
    discountValueRaw: value(ctx.dom.form, 'document_discount_value'),
    reverseCharge,
    exchangeRateRaw: currency === 'NOK' ? undefined : value(ctx.dom.form, 'exchange_rate'),
  });

  rows.forEach((row, index) => {
    const amount = row.querySelector<HTMLElement>('[data-line-amount]');
    if (amount !== null) {
      amount.textContent = formatMoney(totals.lineNets[index] ?? '0.00', currency);
    }
  });

  show(el('#total-allowance-row'), totals.allowanceOre > 0n);
  el('#total-allowance').textContent = `-${formatMoney(totals.allowance, currency)}`;
  el('#total-net').textContent = formatMoney(totals.net, currency);
  el('#total-vat').textContent = formatMoney(totals.vat, currency);
  el('#total-gross').textContent = formatMoney(totals.gross, currency);

  const showNok = currency !== 'NOK' && totals.vatNok !== null && totals.grossNok !== null;
  show(el('#total-nok-vat-row'), showNok);
  show(el('#total-nok-gross-row'), showNok);
  if (showNok) {
    el('#total-nok-vat').textContent = kroner(totals.vatNok!);
    el('#total-nok-gross').textContent = kroner(totals.grossNok!);
  }
  show(el('#form-totals'), ctx.dom.linesBox.children.length > 0);
}

/** Raw VAT rate percentage string from the catalogue (e.g. "25"), ignoring reverse_charge. */
export function catalogueRatePercentString(ctx: FakturaContext, taxCode: string): string {
  const resolved = parseTaxSelectValue(taxCode).tax_code;
  const option = ctx.state.catalogue.tax_options.find((entry) => entry.tax_code === resolved);
  return option === undefined ? '0' : option.rate_percent;
}

/** Raw VAT rate percentage from the catalogue (e.g. 25 for 25%), ignoring any form's reverse_charge checkbox. */
export function catalogueRatePercent(ctx: FakturaContext, taxCode: string): number {
  const option = ctx.state.catalogue.tax_options.find((entry) => entry.tax_code === taxCode);
  return option === undefined ? 0 : Number(option.rate_percent) || 0;
}

export function rateFor(ctx: FakturaContext, taxCode: string): number {
  if (ctx.dom.form.querySelector<HTMLInputElement>('[name="reverse_charge"]')?.checked === true) return 0;
  return catalogueRatePercent(ctx, taxCode) / 100;
}

export function buildPayload(ctx: FakturaContext) {
  const parsedLines = parseInvoiceLines(rawLinesFromDom(ctx));
  if (!parsedLines.ok) {
    return {
      ok: false as const,
      message: parsedLines.error.message,
      focus: () =>
        focusLineField(ctx.dom.linesBox, '.line', parsedLines.error.index, parsedLines.error.field),
    };
  }
  const fx = fxPayload(ctx);
  if (!fx.ok) {
    return {
      ok: false as const,
      message: fx.message,
      focus: () => {
        ctx.dom.advancedDetails.open = true;
        ctx.dom.form.querySelector<HTMLInputElement>(`[name="${fx.focusName}"]`)?.focus();
      },
    };
  }
  const discount = documentDiscountPayload(ctx);
  if (!discount.ok) {
    return {
      ok: false as const,
      message: discount.message,
      focus: () => {
        ctx.dom.advancedDetails.open = true;
        ctx.dom.form.querySelector<HTMLInputElement>(`[name="${discount.focusName}"]`)?.focus();
      },
    };
  }
  const partyId = ctx.dom.partySelect.value === '' ? null : Number(ctx.dom.partySelect.value);
  const language = (value(ctx.dom.form, 'language') === 'en' ? 'en' : 'nb') as InvoiceLanguage;
  const pdfStyle = ctx.actions.selectedFormPdfStyle();
  const internalNoteVal =
    ctx.state.editing !== null
      ? value(ctx.dom.form, 'internal_note')
      : blank(ctx.dom, 'internal_note');
  const baseBody = {
    party_id: partyId,
    // Only sent when no registered customer was chosen: the backend takes the
    // party's own details in that case, and sending both would invite them to
    // disagree. On an existing draft, send empty string when cleared so the
    // backend updates all manual buyer fields rather than ignoring them.
    buyer_name:
      partyId === null
        ? ctx.state.editing !== null
          ? getBuyerField(ctx, 'buyer_name')
          : blankBuyerField(ctx, 'buyer_name')
        : null,
    buyer_orgnr: partyId === null ? blankBuyerField(ctx, 'buyer_orgnr') : null,
    buyer_address_line: partyId === null ? blankBuyerField(ctx, 'buyer_address_line') : null,
    buyer_postal_code: partyId === null ? blankBuyerField(ctx, 'buyer_postal_code') : null,
    buyer_city: partyId === null ? blankBuyerField(ctx, 'buyer_city') : null,
    buyer_country: partyId === null ? (blankBuyerField(ctx, 'buyer_country') ?? 'NO') : null,
    buyer_is_business:
      ctx.dom.form.querySelector<HTMLInputElement>('[name="buyer_is_business"]')?.checked ?? true,
    issue_date: blank(ctx.dom, 'issue_date'),
    delivery_date: blank(ctx.dom, 'delivery_date'),
    delivery_place:
      ctx.state.editing !== null
        ? value(ctx.dom.form, 'delivery_place')
        : blank(ctx.dom, 'delivery_place'),
    due_date: blank(ctx.dom, 'due_date'),
    // Som fritekst: en tom streng fjerner referansen på et lagret utkast,
    // der null betyr «la stå».
    buyer_reference:
      ctx.state.editing !== null
        ? value(ctx.dom.form, 'buyer_reference')
        : blank(ctx.dom, 'buyer_reference'),
    order_reference:
      ctx.state.editing !== null
        ? value(ctx.dom.form, 'order_reference')
        : blank(ctx.dom, 'order_reference'),
    ...(() => {
      const rawProj = value(ctx.dom.form, 'project_id').trim();
      if (rawProj !== '') {
        const parsed = Number(rawProj);
        if (Number.isSafeInteger(parsed) && parsed > 0) return { project_id: parsed };
      }
      return ctx.state.editing !== null ? { project_id: null } : {};
    })(),
    ...ctx.actions.kontoPayload(),
    ...ctx.actions.kidPayload(),
    ...fx.value,
    ...discount.value,
    language,
    pdf_style: pdfStyle,
    note: ctx.state.editing !== null ? value(ctx.dom.form, 'note') : blank(ctx.dom, 'note'),
    internal_note: internalNoteVal,
    reverse_charge:
      ctx.dom.form.querySelector<HTMLInputElement>('[name="reverse_charge"]')?.checked ?? false,
    lines: parsedLines.lines,
  };
  const bookingContext = buildFakturaBookingContext({
    internalNote: value(ctx.dom.form, 'internal_note'),
    userPromptText: ctx.state.lastAiPromptText,
    lastProposal: ctx.state.lastAiProposal,
    choices: ctx.state.aiChoices,
    finalBody: baseBody,
  });
  return {
    ok: true as const,
    body: bookingContext ? { ...baseBody, booking_context: bookingContext } : baseBody,
  };
}

export function renderProductPickers(ctx: FakturaContext): void {
  const pickers = [ctx.dom.productPicker, ctx.dom.recurringProductPicker];
  for (const select of pickers) {
    select.replaceChildren();
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = t(
      'Legg til fra produktregister …',
      'Add from product register …',
    );
    select.append(placeholder);
    for (const product of ctx.state.activeProducts) {
      const opt = document.createElement('option');
      opt.value = String(product.id);
      opt.textContent = `${product.product_number} - ${product.name} (${kroner(product.unit_price)})`;
      select.append(opt);
    }
    show(select, ctx.state.mayWrite && ctx.state.activeProducts.length > 0);
  }
}

export function bindLinesEvents(ctx: FakturaContext): void {
  ctx.dom.productPicker.addEventListener('change', () => {
    const id = Number(ctx.dom.productPicker.value);
    ctx.dom.productPicker.value = '';
    const product = ctx.state.activeProducts.find((p) => p.id === id);
    if (!product) return;
    const preset = productToInvoiceLine(product);
    if (ctx.actions.linesAreBlank()) ctx.dom.linesBox.replaceChildren();
    addLine(ctx, preset);
  });

  el('#add-line').addEventListener('click', () => addLine(ctx));

  ctx.dom.form.querySelector('[name="reverse_charge"]')?.addEventListener('change', () => recalculate(ctx));

  ctx.dom.form.querySelector('[name="currency_code"]')?.addEventListener('change', () => {
    syncFxUI(ctx);
    ctx.actions.syncAutoKidForPaymentContext();
    ctx.actions.updateAdvancedSummary();
  });

  ctx.dom.form.querySelector('[name="exchange_rate"]')?.addEventListener('input', () => recalculate(ctx));

  el('#fx-fetch-rate').addEventListener('click', () => void fetchNorgesBankRate(ctx));

  ctx.dom.form
    .querySelector('[name="document_discount_mode"]')
    ?.addEventListener('change', () => {
      syncDocumentDiscountUI(ctx);
      ctx.actions.updateAdvancedSummary();
    });

  ctx.dom.form
    .querySelector('[name="document_discount_value"]')
    ?.addEventListener('input', () => {
      recalculate(ctx);
      ctx.actions.updateAdvancedSummary();
    });
}

/**
 * Recurring invoice line editor rows and live totals calculation.
 */
import type { LinePayload } from '../api';
import { el, show } from '../dom';
import { formatDecimalInput, formatPriceInput, todayIso } from '../format';
import { t } from '../i18n';
import { isVatActiveOn } from '../oppgjor';
import { parseInvoiceLines } from '../produkter';
import { DOCUMENT_TEXT_ATTR, documentLanguage } from '../spellcheck';
import { value } from './dom';
import {
  EXEMPT_SALES_ACCOUNT,
  NO_VAT_CODE,
  UNREGISTERED_EXEMPT_VALUE,
  formatMoney,
  isExemptSalesAccount,
  parseTaxSelectValue,
  selectValueForLine,
} from './labels';
import { catalogueRatePercentString, sellableTaxOptions } from './lines';
import { computeRecurringTotalsExact } from './recurring_helpers';
import type { FakturaContext } from './state';

let lastFocusedLineDesc: HTMLInputElement | null = null;
let onLinesChanged: (() => void) | null = null;

export function setRecurringLinesChangeHandler(handler: (() => void) | null): void {
  onLinesChanged = handler;
}

export function resetFocusedRecurringLineDesc(): void {
  lastFocusedLineDesc = null;
}

export function getTargetRecurringLineDesc(ctx: FakturaContext): HTMLInputElement | null {
  if (lastFocusedLineDesc && document.contains(lastFocusedLineDesc)) {
    return lastFocusedLineDesc;
  }
  return ctx.dom.recurringLinesBody.querySelector<HTMLInputElement>('input[name="description"]');
}

export function recalculateRecurringTotals(ctx: FakturaContext): void {
  const trNodes = [...ctx.dom.recurringLinesBody.querySelectorAll<HTMLTableRowElement>('tr')];
  const rows = trNodes.map((tr) => {
    const rawTax = value(tr, 'tax_code');
    const resolved = parseTaxSelectValue(
      rawTax === '' ? NO_VAT_CODE : rawTax,
      tr.dataset.incomeAccount,
    );
    return {
      quantity: value(tr, 'quantity'),
      unit_price: value(tr, 'unit_price'),
      discount_percent: value(tr, 'discount_percent'),
      tax_code: resolved.tax_code,
    };
  });
  const filledLines = trNodes.filter((tr) => value(tr, 'description').trim() !== '').length;
  const discModeRaw = value(ctx.dom.recurringForm, 'document_discount_mode');
  const discMode: 'none' | 'percent' | 'amount' =
    discModeRaw === 'percent' || discModeRaw === 'amount' ? discModeRaw : 'none';
  const discVal = value(ctx.dom.recurringForm, 'document_discount_value');
  const reverseCharge =
    ctx.dom.recurringForm.querySelector<HTMLInputElement>('[name="reverse_charge"]')?.checked ??
    false;
  const currency = value(ctx.dom.recurringForm, 'currency_code') || 'NOK';

  const totals = computeRecurringTotalsExact(
    rows,
    discMode,
    discVal,
    reverseCharge,
    (code) => catalogueRatePercentString(ctx, code),
  );
  show(el('#recurring-total-discount-row'), totals.allowanceOre > 0n);
  el('#recurring-total-discount').textContent = `-${formatMoney(totals.allowance, currency)}`;
  el('#recurring-total-net').textContent = formatMoney(totals.net, currency);
  el('#recurring-total-vat').textContent = formatMoney(totals.vat, currency);
  el('#recurring-total-gross').textContent = formatMoney(totals.gross, currency);

  const summaryEl = document.querySelector<HTMLElement>('#recurring-part-3-summary');
  const part3 = document.querySelector<HTMLDetailsElement>('#recurring-part-3');
  if (summaryEl) {
    if (filledLines > 0 || totals.grossOre > 0n) {
      const displayCount = filledLines > 0 ? filledLines : rows.length;
      const lineWord = displayCount === 1 ? t('linje', 'line') : t('linjer', 'lines');
      summaryEl.textContent = `${displayCount} ${lineWord} · ${formatMoney(totals.gross, currency)}`;
    } else {
      summaryEl.textContent = t('Linjer og tilpasninger', 'Lines and settings');
    }
  }
  if (part3) {
    if (filledLines > 0) part3.dataset.done = 'true';
    else delete part3.dataset.done;
  }
  onLinesChanged?.();
}

export type RecurringLinePreset = Partial<Omit<LinePayload, 'tax_code'>> & {
  tax_code?: string | null;
  tax_clarification_reason?: string | null;
};

export function addRecurringLineRow(
  ctx: FakturaContext,
  preset?: RecurringLinePreset,
  options?: { source?: 'ki' },
): void {
  const tr = document.createElement('tr');
  if (options?.source === 'ki') {
    tr.dataset.source = 'ki';
  }
  if (preset?.income_account_number) {
    tr.dataset.incomeAccount = preset.income_account_number;
  }

  const desc = document.createElement('input');
  desc.type = 'text';
  desc.name = 'description';
  desc.required = true;
  desc.maxLength = 500;
  desc.placeholder = t(
    'F.eks. Månedlig driftsavtale for {periode}',
    'e.g. Monthly retainer for {period}',
  );
  desc.setAttribute(DOCUMENT_TEXT_ATTR, '');
  desc.spellcheck = true;
  desc.lang = documentLanguage(value(ctx.dom.recurringForm, 'language'));
  desc.value = preset?.description ?? '';
  const clearRowKiSource = (): void => {
    if (tr.dataset.source === 'ki') delete tr.dataset.source;
  };
  desc.addEventListener('focus', () => {
    lastFocusedLineDesc = desc;
  });
  desc.addEventListener('input', () => {
    clearRowKiSource();
    recalculateRecurringTotals(ctx);
  });

  const qty = document.createElement('input');
  qty.type = 'text';
  qty.inputMode = 'decimal';
  qty.name = 'quantity';
  qty.value = formatDecimalInput(preset?.quantity ?? '1');
  qty.addEventListener('input', () => {
    clearRowKiSource();
    recalculateRecurringTotals(ctx);
  });

  const unit = document.createElement('select');
  unit.name = 'unit_code';
  for (const entry of ctx.state.catalogue.units) {
    const opt = document.createElement('option');
    opt.value = entry.code;
    opt.textContent = entry.label;
    unit.append(opt);
  }
  unit.value = preset?.unit_code ?? ctx.state.catalogue.default_unit;

  const price = document.createElement('input');
  price.type = 'text';
  price.inputMode = 'decimal';
  price.name = 'unit_price';
  price.placeholder = '0,00';
  price.value = formatPriceInput(preset?.unit_price ?? '');
  price.addEventListener('input', () => {
    clearRowKiSource();
    recalculateRecurringTotals(ctx);
  });

  const tax = document.createElement('select');
  tax.name = 'tax_code';
  const recurringDate = value(ctx.dom.recurringForm, 'next_issue_date') || todayIso();
  const recurringVatActive = isVatActiveOn(ctx.state.company, recurringDate);
  const defaultRecurringTax = recurringVatActive
    ? (ctx.state.catalogue.tax_options.find((o) => o.tax_code !== NO_VAT_CODE)?.tax_code ?? '3')
    : NO_VAT_CODE;
  const taxUnselected = preset?.tax_code === null;
  const normalizedPreset =
    preset === undefined
      ? undefined
      : {
          ...preset,
          tax_code: preset.tax_code ?? undefined,
        };
  const initialTaxValue = taxUnselected
    ? ''
    : selectValueForLine(
        recurringVatActive,
        ctx.state.company.orgnr !== null,
        normalizedPreset,
        defaultRecurringTax,
      );
  const baseOptions = recurringVatActive
    ? ctx.state.catalogue.tax_options.filter(
        (o) => o.tax_code !== NO_VAT_CODE || initialTaxValue === NO_VAT_CODE,
      )
    : sellableTaxOptions(ctx, initialTaxValue, false);
  if (taxUnselected) {
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = t('Velg mva-kode …', 'Choose VAT code …');
    tax.append(placeholder);
  }
  for (const option of baseOptions) {
    const opt = document.createElement('option');
    opt.value = option.tax_code;
    opt.textContent = option.label;
    tax.append(opt);
  }
  tax.value = initialTaxValue;
  if (preset?.tax_clarification_reason && !taxUnselected) {
    tax.dataset.clarify = 'true';
  }
  if (
    initialTaxValue === UNREGISTERED_EXEMPT_VALUE &&
    !isExemptSalesAccount(tr.dataset.incomeAccount)
  ) {
    tr.dataset.incomeAccount = EXEMPT_SALES_ACCOUNT;
  }
  tax.addEventListener('change', () => {
    clearRowKiSource();
    delete tax.dataset.clarify;
    if (tax.value !== '') {
      const emptyOpt = tax.querySelector<HTMLOptionElement>('option[value=""]');
      emptyOpt?.remove();
    }
    const resolved = parseTaxSelectValue(tax.value, tr.dataset.incomeAccount);
    if (resolved.income_account_number) {
      tr.dataset.incomeAccount = resolved.income_account_number;
    } else {
      delete tr.dataset.incomeAccount;
    }
    recalculateRecurringTotals(ctx);
  });

  const disc = document.createElement('input');
  disc.type = 'text';
  disc.inputMode = 'decimal';
  disc.name = 'discount_percent';
  disc.value = formatDecimalInput(preset?.discount_percent ?? '0');
  disc.addEventListener('input', () => {
    clearRowKiSource();
    recalculateRecurringTotals(ctx);
  });

  const removeBtn = document.createElement('button');
  removeBtn.type = 'button';
  removeBtn.className = 'btn-link';
  removeBtn.textContent = t('Fjern', 'Remove');
  removeBtn.addEventListener('click', () => {
    if (lastFocusedLineDesc === desc) lastFocusedLineDesc = null;
    tr.remove();
    recalculateRecurringTotals(ctx);
  });

  const tds = [desc, qty, unit, price, tax, disc, removeBtn].map((node) => {
    const td = document.createElement('td');
    td.append(node);
    return td;
  });
  tr.append(...tds);
  ctx.dom.recurringLinesBody.append(tr);
  recalculateRecurringTotals(ctx);
}

export function readRecurringLines(ctx: FakturaContext) {
  const trNodes = [...ctx.dom.recurringLinesBody.querySelectorAll<HTMLTableRowElement>('tr')];
  for (let idx = 0; idx < trNodes.length; idx += 1) {
    const tr = trNodes[idx];
    const hasContent =
      value(tr, 'description').trim() !== '' || value(tr, 'unit_price').trim() !== '';
    if (hasContent && value(tr, 'tax_code') === '') {
      return {
        ok: false as const,
        error: {
          index: idx,
          field: 'tax_code',
          message: t(
            'Velg mva-kode på fakturalinjen før du lagrer eller forhåndsviser.',
            'Choose a VAT code on the invoice line before saving or previewing.',
          ),
        },
      };
    }
  }
  const recurringDate = value(ctx.dom.recurringForm, 'next_issue_date') || todayIso();
  const recurringVatActive = isVatActiveOn(ctx.state.company, recurringDate);
  const fallbackTaxCode = recurringVatActive
    ? (ctx.state.catalogue.tax_options.find((o) => o.tax_code !== NO_VAT_CODE)?.tax_code ?? '3')
    : NO_VAT_CODE;
  return parseInvoiceLines(
    trNodes.map((tr) => {
      const resolved = parseTaxSelectValue(
        value(tr, 'tax_code') || fallbackTaxCode,
        tr.dataset.incomeAccount,
      );
      return {
        description: value(tr, 'description'),
        quantity: value(tr, 'quantity'),
        unit_code: value(tr, 'unit_code') || ctx.state.catalogue.default_unit,
        unit_price: value(tr, 'unit_price'),
        tax_code: resolved.tax_code,
        discount_percent: value(tr, 'discount_percent'),
        income_account_number: resolved.income_account_number,
      };
    }),
  );
}

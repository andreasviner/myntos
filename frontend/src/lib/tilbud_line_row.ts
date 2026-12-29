/**
 * DOM row builder for editable quote / order-confirmation lines on `/tilbud/`.
 *
 * Extracted from `tilbud.astro` to keep the page modular while sharing exact
 * VAT-filtering and localized formatting rules with `lib/tilbud.ts`.
 */

import type { SalesTaxOption } from './api';
import { kroner } from './format';
import { t } from './i18n';
import { PRODUCT_UNITS } from './produkter';
import {
  allowedQuoteTaxOptions,
  formatQuoteTaxOptionLabel,
  type EditableQuoteLine,
} from './tilbud';

export interface BuildQuoteLineRowOptions {
  line: EditableQuoteLine;
  index: number;
  canRemove: boolean;
  taxOptions: readonly SalesTaxOption[];
  vatActive: boolean;
  onChange: () => void;
  onRemove: () => void;
}

/** Build one editable `<tr>` for the quote lines table. */
export function buildQuoteLineRow(opts: BuildQuoteLineRowOptions): HTMLTableRowElement {
  const { line, index, canRemove, taxOptions, vatActive, onChange, onRemove } = opts;
  const tr = document.createElement('tr');

  const descTd = document.createElement('td');
  const descInput = document.createElement('input');
  descInput.type = 'text';
  descInput.className = 'line-desc';
  descInput.maxLength = 500;
  descInput.placeholder = t('Vare eller tjeneste', 'Item or service');
  descInput.setAttribute('aria-label', t('Beskrivelse', 'Description'));
  descInput.value = line.description;
  descInput.addEventListener('input', () => {
    line.description = descInput.value;
  });
  descTd.append(descInput);

  const qtyTd = document.createElement('td');
  qtyTd.className = 'num';
  const qtyInput = document.createElement('input');
  qtyInput.type = 'text';
  qtyInput.inputMode = 'decimal';
  qtyInput.className = 'line-qty';
  qtyInput.setAttribute('aria-label', t('Antall', 'Quantity'));
  qtyInput.value = line.quantity;
  qtyInput.addEventListener('input', () => {
    line.quantity = qtyInput.value;
    onChange();
  });
  qtyTd.append(qtyInput);

  const unitTd = document.createElement('td');
  const unitSelect = document.createElement('select');
  unitSelect.className = 'line-unit';
  unitSelect.setAttribute('aria-label', t('Enhet', 'Unit'));
  for (const unitOpt of PRODUCT_UNITS) {
    const opt = document.createElement('option');
    opt.value = unitOpt.value;
    opt.textContent = unitOpt.value;
    unitSelect.append(opt);
  }
  if (!PRODUCT_UNITS.some((u) => u.value === line.unit)) {
    const customOpt = document.createElement('option');
    customOpt.value = line.unit;
    customOpt.textContent = line.unit;
    unitSelect.append(customOpt);
  }
  unitSelect.value = line.unit;
  unitSelect.addEventListener('change', () => {
    line.unit = unitSelect.value;
  });
  unitTd.append(unitSelect);

  const priceTd = document.createElement('td');
  priceTd.className = 'num';
  const priceInput = document.createElement('input');
  priceInput.type = 'text';
  priceInput.inputMode = 'decimal';
  priceInput.className = 'line-price';
  priceInput.placeholder = t('0,00', '0.00');
  priceInput.setAttribute('aria-label', t('Pris eks. mva', 'Price excl. VAT'));
  priceInput.value = line.unit_price;
  priceInput.addEventListener('input', () => {
    line.unit_price = priceInput.value;
    onChange();
  });
  priceTd.append(priceInput);

  const discTd = document.createElement('td');
  discTd.className = 'num';
  const discInput = document.createElement('input');
  discInput.type = 'text';
  discInput.inputMode = 'decimal';
  discInput.className = 'line-disc';
  discInput.placeholder = '0';
  discInput.setAttribute('aria-label', t('Rabatt %', 'Discount %'));
  discInput.value = line.discount_percent;
  discInput.addEventListener('input', () => {
    line.discount_percent = discInput.value;
    onChange();
  });
  discTd.append(discInput);

  const taxTd = document.createElement('td');
  const taxSelect = document.createElement('select');
  taxSelect.className = 'line-tax';
  taxSelect.setAttribute('aria-label', t('Mva-kode', 'VAT code'));
  const allowedOpts = allowedQuoteTaxOptions(taxOptions, vatActive);
  if (line.tax_code !== '' && !allowedOpts.some((opt) => opt.tax_code === line.tax_code)) {
    line.tax_code = vatActive ? '' : '0';
    const resetMatch = allowedOpts.find((o) => o.tax_code === line.tax_code);
    line.income_account_number = resetMatch ? resetMatch.income_account : null;
  }
  if (line.tax_code === '') {
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = t('Velg mva-kode …', 'Select VAT code …');
    taxSelect.append(placeholder);
  }
  for (const option of allowedOpts) {
    const opt = document.createElement('option');
    opt.value = option.tax_code;
    opt.textContent = formatQuoteTaxOptionLabel(option);
    opt.title = option.label;
    taxSelect.append(opt);
  }
  taxSelect.value = line.tax_code;
  taxSelect.addEventListener('change', () => {
    line.tax_code = taxSelect.value;
    const matched = allowedOpts.find((o) => o.tax_code === taxSelect.value);
    line.income_account_number = matched ? matched.income_account : null;
    onChange();
  });
  taxTd.append(taxSelect);

  const netTd = document.createElement('td');
  netTd.className = 'num line-net';
  netTd.setAttribute('data-line-net', String(index));
  netTd.textContent = kroner('0.00');

  const rmTd = document.createElement('td');
  const rmBtn = document.createElement('button');
  rmBtn.type = 'button';
  rmBtn.className = 'btn-link';
  rmBtn.textContent = t('Fjern', 'Remove');
  rmBtn.disabled = !canRemove;
  rmBtn.addEventListener('click', onRemove);
  rmTd.append(rmBtn);

  tr.append(descTd, qtyTd, unitTd, priceTd, discTd, taxTd, netTd, rmTd);
  return tr;
}

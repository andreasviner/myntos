/**
 * Supplier invoice cost-line editor, credit-note toggle, and foreign-currency
 * Norges Bank exchange-rate controller extracted from
 * `src/pages/leverandorfaktura.astro`.
 */

import { ApiError, type CompanyCatalogue, type Dimension } from '../api';
import { getSupplierExchangeRate } from '../api_valuta_oppgjor';
import { createRequestSequence } from '../async_guards';
import { createNode as node, el, show } from '../dom';
import { isoDate, osloToday } from '../format';
import { t, translateText } from '../i18n';
import { formatExchangeRate, purchaseCategories } from '../leverandorfaktura';
import { fillTaxSelect, narrowTaxSelect, reverseChargeHint } from '../taxcodes';
import { appendLineDimensionSelects } from './dimensions';

export interface SupplierLineEditorDeps {
  getCompanyId: () => number;
  getCatalogue: () => CompanyCatalogue | null;
  getDimensions: () => readonly Dimension[];
  linesContainer: HTMLDivElement;
  creditNoteCheck: HTMLInputElement;
  currencySelect: HTMLSelectElement;
  exchangeRateInput: HTMLInputElement;
  exchangeRateDateInput: HTMLInputElement;
  fxRateBox: HTMLDivElement;
  fxRateHint: HTMLParagraphElement;
  linesCurrencyHint: HTMLParagraphElement;
}

export interface SupplierLineEditor {
  addLineRow: () => void;
  syncCurrencyMode: () => void;
  updateCreditNoteMode: () => void;
  syncAllReverseHints: () => void;
  fetchExchangeRateForForm: () => Promise<void>;
}

export function createSupplierLineEditor(deps: SupplierLineEditorDeps): SupplierLineEditor {
  const fxRateSeq = createRequestSequence();

  function populateLineTypeSelect(select: HTMLSelectElement): void {
    const prev = select.value;
    select.replaceChildren();
    const catalogue = deps.getCatalogue();
    if (catalogue === null) return;
    const options = purchaseCategories(catalogue.types, deps.creditNoteCheck.checked);
    for (const entry of options) {
      const opt = node('option', `${translateText(entry.label)} (${entry.account_number})`);
      opt.value = entry.code;
      select.append(opt);
    }
    if (prev && options.some((o) => o.code === prev)) {
      select.value = prev;
    }
  }

  function syncLineReverseHint(row: Element | null): void {
    if (row === null) return;
    const taxSelect = row.querySelector<HTMLSelectElement>('.line-tax');
    const hintEl = row.querySelector<HTMLElement>('.line-reverse-hint');
    if (taxSelect === null || hintEl === null) return;
    const hint = reverseChargeHint(taxSelect.value);
    hintEl.textContent = hint ?? '';
    show(hintEl, hint !== null);
  }

  function syncLineTax(typeSelect: HTMLSelectElement, taxSelect: HTMLSelectElement): void {
    const catalogue = deps.getCatalogue();
    if (catalogue === null) return;
    const chosen = catalogue.types.find((entry) => entry.code === typeSelect.value) ?? null;
    narrowTaxSelect(taxSelect, chosen ? chosen.books_as : 'ut');
    if (chosen !== null && !taxSelect.dataset.userPicked) {
      taxSelect.value = chosen.default_tax_code;
    }
    syncLineReverseHint(taxSelect.closest('.line-row'));
  }

  function refreshRemoveButtons(): void {
    const rows = deps.linesContainer.querySelectorAll<HTMLElement>('.line-row');
    const multiple = rows.length > 1;
    for (const row of rows) {
      const btn = row.querySelector<HTMLButtonElement>('.remove-line-btn');
      if (btn !== null) show(btn, multiple);
    }
  }

  function addLineRow(): void {
    const row = node('div', undefined, 'line-row');
    const catalogue = deps.getCatalogue();

    const typeField = node('label', undefined, 'field');
    const typeSelect = node('select');
    typeSelect.className = 'line-type';
    typeSelect.required = true;
    populateLineTypeSelect(typeSelect);
    typeField.append(node('span', t('Kostnadskategori', 'Expense category')), typeSelect);

    const taxField = node('label', undefined, 'field');
    const taxSelect = node('select');
    taxSelect.className = 'line-tax';
    if (catalogue !== null) fillTaxSelect(taxSelect, catalogue.tax_codes);
    const reverseHint = node('p', '', 'field-hint line-reverse-hint');
    reverseHint.hidden = true;
    taxSelect.addEventListener('change', () => {
      taxSelect.dataset.userPicked = '1';
      syncLineReverseHint(row);
    });
    typeSelect.addEventListener('change', () => {
      delete taxSelect.dataset.userPicked;
      syncLineTax(typeSelect, taxSelect);
    });
    taxField.append(node('span', t('Mva-kode', 'VAT code')), taxSelect);

    const amountField = node('label', undefined, 'field');
    const amountInput = node('input');
    amountInput.type = 'text';
    amountInput.inputMode = 'decimal';
    amountInput.className = 'line-amount';
    amountInput.placeholder = '0,00';
    amountInput.required = true;
    const cur = deps.currencySelect.value || 'NOK';
    const amountLabel = node(
      'span',
      cur === 'NOK'
        ? t('Beløp (inkl. mva)', 'Amount (incl. VAT)')
        : t(`Beløp i ${cur}`, `Amount in ${cur}`),
    );
    amountLabel.className = 'line-amount-label';
    amountField.append(amountLabel, amountInput);

    const descField = node('label', undefined, 'field');
    const descInput = node('input');
    descInput.type = 'text';
    descInput.maxLength = 255;
    descInput.className = 'line-desc';
    descInput.placeholder = t('Valgfri linjetekst', 'Optional line description');
    descField.append(node('span', t('Linjetekst', 'Line description')), descInput);

    const removeBtn = node(
      'button',
      t('Fjern', 'Remove'),
      'btn btn-ghost btn-small remove-line-btn',
    );
    removeBtn.type = 'button';
    removeBtn.addEventListener('click', () => {
      row.remove();
      refreshRemoveButtons();
    });

    row.append(typeField, taxField, amountField, descField, removeBtn);
    appendLineDimensionSelects(row, deps.getDimensions());
    row.append(reverseHint);
    deps.linesContainer.append(row);
    syncLineTax(typeSelect, taxSelect);
    refreshRemoveButtons();
  }

  function syncCurrencyMode(): void {
    fxRateSeq.invalidate();
    const fetchBtn = el<HTMLButtonElement>('#fx-fetch-rate');
    if (fetchBtn.dataset.lockedForAttachment !== '1') {
      fetchBtn.disabled = false;
    }
    const cur = (deps.currencySelect.value || 'NOK').trim().toUpperCase();
    const isForeign = cur !== 'NOK';
    show(deps.fxRateBox, isForeign);
    el('#fx-currency-unit').textContent = cur;
    for (const label of deps.linesContainer.querySelectorAll<HTMLSpanElement>('.line-amount-label')) {
      label.textContent = isForeign
        ? t(`Beløp i ${cur}`, `Amount in ${cur}`)
        : t('Beløp (inkl. mva)', 'Amount (incl. VAT)');
    }
    if (isForeign) {
      deps.linesCurrencyHint.textContent = t(
        `Oppgi brutto beløp i ${cur} på hver linje. Myntos regner om til NOK med valgt kurs og bokfører bilaget i NOK med valutainformasjon for SAF-T.`,
        `Enter the gross amount in ${cur} on each line. Myntos converts to NOK at the selected rate and posts the voucher in NOK with currency details for SAF-T.`,
      );
    } else {
      deps.exchangeRateInput.value = '';
      deps.exchangeRateDateInput.value = '';
      deps.linesCurrencyHint.textContent = t(
        'Oppgi brutto beløp i NOK (inkl. mva) på hver linje. Myntos beregner netto og inngående mva ut fra mva-koden på fakturadatoen.',
        'Enter the gross amount in NOK (incl. VAT) on each line. Myntos calculates net and input VAT based on the VAT code on the invoice date.',
      );
    }
  }

  function updateCreditNoteMode(): void {
    const isCredit = deps.creditNoteCheck.checked;
    el('#form-title').textContent = isCredit
      ? t('Registrer leverandørkreditnota', 'Record supplier credit note')
      : t('Registrer leverandørfaktura', 'Record supplier invoice');
    el('#submit-invoice-btn').textContent = isCredit
      ? t('Registrer kreditnota', 'Record credit note')
      : t('Registrer leverandørfaktura', 'Record supplier invoice');
    show(el('#credit-note-hint'), isCredit);
    for (const select of deps.linesContainer.querySelectorAll<HTMLSelectElement>('.line-type')) {
      populateLineTypeSelect(select);
      const row = select.closest('.line-row');
      const taxSelect = row?.querySelector<HTMLSelectElement>('.line-tax') ?? null;
      if (taxSelect !== null) syncLineTax(select, taxSelect);
    }
  }

  async function fetchExchangeRateForForm(): Promise<void> {
    const currency = (deps.currencySelect.value || 'NOK').toUpperCase();
    if (currency === 'NOK') return;
    const ticket = fxRateSeq.next();
    const invoiceDate = el<HTMLInputElement>('#invoice-date').value || osloToday();
    const fetchBtn = el<HTMLButtonElement>('#fx-fetch-rate');
    fetchBtn.disabled = true;
    deps.fxRateHint.textContent = t(
      `Henter Norges Banks midkurs for ${currency} per ${isoDate(invoiceDate)} …`,
      `Fetching Norges Bank mid-rate for ${currency} as of ${isoDate(invoiceDate)} …`,
    );
    try {
      const quoted = await getSupplierExchangeRate(deps.getCompanyId(), currency, invoiceDate);
      if (!fxRateSeq.isCurrent(ticket) || (deps.currencySelect.value || 'NOK').toUpperCase() !== currency) {
        return;
      }
      deps.exchangeRateInput.value = formatExchangeRate(quoted.exchange_rate);
      deps.exchangeRateDateInput.value = quoted.quoted_on;
      deps.fxRateHint.textContent = t(
        `Norges Banks midkurs per ${isoDate(quoted.quoted_on)}: 1 ${quoted.currency_code} = ${formatExchangeRate(quoted.exchange_rate)} NOK. Du kan overstyre kursen manuelt ved behov.`,
        `Norges Bank mid-rate as of ${isoDate(quoted.quoted_on)}: 1 ${quoted.currency_code} = ${formatExchangeRate(quoted.exchange_rate)} NOK. You can override the rate manually if needed.`,
      );
    } catch (error: unknown) {
      if (!fxRateSeq.isCurrent(ticket) || (deps.currencySelect.value || 'NOK').toUpperCase() !== currency) {
        return;
      }
      deps.fxRateHint.textContent =
        error instanceof ApiError
          ? error.message
          : t(
              'Kunne ikke hente valutakurs fra Norges Bank. Du kan oppgi kursen manuelt.',
              'Could not fetch exchange rate from Norges Bank. You can enter the rate manually.',
            );
    } finally {
      if (fxRateSeq.isCurrent(ticket)) fetchBtn.disabled = false;
    }
  }

  function syncAllReverseHints(): void {
    for (const row of deps.linesContainer.querySelectorAll('.line-row')) {
      syncLineReverseHint(row);
    }
  }

  return {
    addLineRow,
    syncCurrencyMode,
    updateCreditNoteMode,
    syncAllReverseHints,
    fetchExchangeRateForForm,
  };
}

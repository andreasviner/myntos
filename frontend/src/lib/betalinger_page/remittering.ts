/**
 * Controller for the «Remittering (pain.001)» tab on `/betalinger/`:
 * - Payment batch creation (open supplier invoices, posted payroll runs, manual tax/VAT items)
 * - Delegates batch list rendering, approval, pain.001 export, and pain.002 upload to `batches_list.ts`
 */

import { normaliseAmount, parseOreBigInt } from '../amount';
import type { Company, PayrollRun, SupplierInvoice } from '../api';
import {
  createPaymentBatch,
  type ManualPaymentItemInput,
  type PaymentBatch,
  type SupplierPaymentItemInput,
} from '../api_bank_payments';
import { refreshAfterWrite } from '../async_guards';
import {
  SUPPORTED_PAYMENT_CURRENCIES,
  isValidBic,
  isValidKid,
  sumDecimalStrings,
} from '../bank_payments';
import { populateCountrySelect } from '../countries';
import { clearStatus, el, setStatus, show } from '../dom';
import {
  formatCurrencyAmount as formatBatchAmount,
  isoDate,
  kontonummer,
  kroner,
  todayIso,
} from '../format';
import { t } from '../i18n';
import { BATCHES_PAGE_LIMIT, createBatchesListController } from './batches_list';
import {
  errorMessage,
  localizedItemKindLabel,
  validatePaymentAccountInput,
} from './labels';

export { BATCHES_PAGE_LIMIT };

export interface RemitteringDeps {
  getCompany: () => Company | null;
  getCurrentUserId: () => number | null;
  getOpenBills: () => SupplierInvoice[];
  getPostedRuns: () => PayrollRun[];
  mayWrite: () => boolean;
  mayManage: () => boolean;
}

export interface RemitteringController {
  populateBatchSelectors: () => void;
  setInitialBatches: (batches: PaymentBatch[]) => void;
  reloadBatches: () => Promise<void>;
}

export function createRemitteringController(deps: RemitteringDeps): RemitteringController {
  const batchesList = createBatchesListController({
    getCompany: deps.getCompany,
    getCurrentUserId: deps.getCurrentUserId,
    mayWrite: deps.mayWrite,
    mayManage: deps.mayManage,
  });

  let stagedManualItems: ManualPaymentItemInput[] = [];
  let isCreatingBatch = false;

  function populateManualSelectors(): void {
    const ccySelect = el<HTMLSelectElement>('#manual-currency');
    if (ccySelect.options.length <= 1) {
      ccySelect.replaceChildren();
      for (const ccy of SUPPORTED_PAYMENT_CURRENCIES) {
        const opt = document.createElement('option');
        opt.value = ccy;
        opt.textContent = ccy;
        ccySelect.append(opt);
      }
      ccySelect.value = 'NOK';
    }
    const countrySelect = el<HTMLSelectElement>('#manual-country');
    if (countrySelect.options.length <= 1) {
      populateCountrySelect(countrySelect, 'NO');
    }
  }

  function updateBillsTally(): void {
    const checked = Array.from(
      document.querySelectorAll<HTMLInputElement>('#open-bills-list input[type="checkbox"]:checked'),
    );
    const tally = el<HTMLElement>('#open-bills-tally');
    if (checked.length === 0) {
      show(tally, false);
      return;
    }
    const byCurrency = new Map<string, string[]>();
    for (const cb of checked) {
      const ccy = (cb.dataset.currency || 'NOK').toUpperCase();
      const bucket = byCurrency.get(ccy) ?? [];
      bucket.push(cb.dataset.amount ?? '0.00');
      byCurrency.set(ccy, bucket);
    }
    const parts = Array.from(byCurrency.entries()).map(([ccy, amounts]) =>
      formatBatchAmount(sumDecimalStrings(amounts), ccy),
    );
    tally.textContent = t(
      `${checked.length} valgte leverandørfakturaer: ${parts.join(' · ')}`,
      checked.length === 1
        ? `1 selected supplier invoice: ${parts.join(' · ')}`
        : `${checked.length} selected supplier invoices: ${parts.join(' · ')}`,
    );
    show(tally, true);
  }

  function populateBatchSelectors(): void {
    const company = deps.getCompany();
    if (company === null) return;
    populateManualSelectors();
    const sourceSelect = el<HTMLSelectElement>('#batch-source-account');
    sourceSelect.replaceChildren();
    for (const acct of company.bank_accounts) {
      const opt = document.createElement('option');
      opt.value = String(acct.id);
      const label = acct.label ? ` · ${acct.label}` : '';
      const primary = acct.is_primary ? t(' (Hovedkonto)', ' (Primary account)') : '';
      opt.textContent = `${kontonummer(acct.account)}${label}${primary}`;
      if (acct.is_primary) opt.selected = true;
      sourceSelect.append(opt);
    }
    const hasAccounts = company.bank_accounts.length > 0;
    show(el<HTMLElement>('#no-bank-account-notice'), !hasAccounts);
    show(el<HTMLElement>('#batch-create-form'), hasAccounts);

    const execDate = el<HTMLInputElement>('#batch-execution-date');
    if (!execDate.value) execDate.value = todayIso();

    const billsBox = el<HTMLElement>('#open-bills-list');
    billsBox.replaceChildren();
    const payableBills = deps
      .getOpenBills()
      .filter(
        (b) =>
          !b.is_credit_note &&
          b.reversed_by_voucher_id === null &&
          parseOreBigInt(b.outstanding) > 0n,
      );
    show(el<HTMLElement>('#open-bills-empty'), payableBills.length === 0);
    const canManage = deps.mayManage();
    for (const bill of payableBills) {
      const wrap = document.createElement('div');
      wrap.className = 'pick-bill';
      wrap.dataset.billId = String(bill.id);

      const row = document.createElement('label');
      row.className = 'pick-row';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.name = 'bill_id';
      cb.value = String(bill.id);
      cb.dataset.amount = bill.outstanding;
      cb.dataset.currency = bill.currency || 'NOK';

      const text = document.createElement('span');
      text.className = 'pick-text';
      const acctInfo = bill.supplier_bank_account
        ? kontonummer(bill.supplier_bank_account)
        : t('mangler kontonummer', 'missing account number');
      const countryCode = (bill.supplier_country || 'NO').toUpperCase();
      const countryTag = countryCode !== 'NO' ? ` (${countryCode})` : '';
      text.textContent = t(
        `${bill.supplier_name}${countryTag} · Faktura ${bill.invoice_number} · Forfall ${isoDate(bill.due_date)} · Konto ${acctInfo}`,
        `${bill.supplier_name}${countryTag} · Invoice ${bill.invoice_number} · Due ${isoDate(bill.due_date)} · Account ${acctInfo}`,
      );

      const amt = document.createElement('span');
      amt.className = 'pick-amount';
      amt.textContent = formatBatchAmount(bill.outstanding, bill.currency || 'NOK');

      row.append(cb, text, amt);

      if (canManage) {
        const extra = document.createElement('div');
        extra.className = 'bill-payment-extra';
        extra.hidden = true;

        const acctField = document.createElement('label');
        acctField.className = 'field';
        const acctLabel = document.createElement('span');
        acctLabel.textContent = t(
          'Kontonummer eller IBAN (valgfritt)',
          'Account number or IBAN (optional)',
        );
        const acctInput = document.createElement('input');
        acctInput.type = 'text';
        acctInput.maxLength = 34;
        acctInput.dataset.billAccount = String(bill.id);
        acctInput.placeholder = bill.supplier_bank_account
          ? t(
              `Standard: ${kontonummer(bill.supplier_bank_account)}`,
              `Default: ${kontonummer(bill.supplier_bank_account)}`,
            )
          : t('Oppgi kontonummer eller IBAN', 'Enter account number or IBAN');
        acctField.append(acctLabel, acctInput);

        const bicField = document.createElement('label');
        bicField.className = 'field';
        const bicLabel = document.createElement('span');
        bicLabel.textContent = t('BIC/SWIFT (valgfritt)', 'BIC/SWIFT (optional)');
        const bicInput = document.createElement('input');
        bicInput.type = 'text';
        bicInput.maxLength = 16;
        bicInput.dataset.billBic = String(bill.id);
        bicInput.placeholder = t('F.eks. COBADEFFXXX', 'E.g. COBADEFFXXX');
        bicField.append(bicLabel, bicInput);

        const countryField = document.createElement('label');
        countryField.className = 'field';
        const countryLabel = document.createElement('span');
        countryLabel.textContent = t('Mottakerland', 'Recipient country');
        const billCountrySelect = document.createElement('select');
        billCountrySelect.dataset.billCountry = String(bill.id);
        billCountrySelect.dataset.defaultCountry = countryCode;
        populateCountrySelect(billCountrySelect, countryCode);
        countryField.append(countryLabel, billCountrySelect);

        extra.append(acctField, bicField, countryField);
        cb.addEventListener('change', () => {
          show(extra, cb.checked);
          updateBillsTally();
        });
        wrap.append(row, extra);
      } else {
        cb.addEventListener('change', updateBillsTally);
        wrap.append(row);
      }
      billsBox.append(wrap);
    }
    updateBillsTally();

    const payrollSelect = el<HTMLSelectElement>('#batch-payroll-run');
    payrollSelect.replaceChildren();
    const noneOpt = document.createElement('option');
    noneOpt.value = '';
    noneOpt.textContent = t('Ingen lønnskjøring valgt', 'No payroll run selected');
    payrollSelect.append(noneOpt);
    for (const run of deps.getPostedRuns()) {
      const opt = document.createElement('option');
      opt.value = String(run.id);
      opt.textContent = t(
        `${run.period}: Nettolønn ${kroner(run.total_net)} + skattetrekk ${kroner(run.total_forskuddstrekk)}`,
        `${run.period}: Net pay ${kroner(run.total_net)} + withholding tax ${kroner(run.total_forskuddstrekk)}`,
      );
      payrollSelect.append(opt);
    }
  }

  function renderStagedManualItems(): void {
    const list = el<HTMLUListElement>('#manual-staged-list');
    list.replaceChildren();
    stagedManualItems.forEach((item, idx) => {
      const li = document.createElement('li');
      li.className = 'staged-item';
      const info = document.createElement('span');
      const refText = item.kid
        ? `KID ${item.kid}`
        : (item.remittance_info ?? t('uten melding', 'no message'));
      const ccy = (item.currency ?? 'NOK').toUpperCase();
      const country = (item.creditor_country ?? 'NO').toUpperCase();
      const intlBits = [
        item.creditor_bic ? `BIC ${item.creditor_bic.toUpperCase()}` : null,
        country !== 'NO' ? country : null,
      ]
        .filter(Boolean)
        .join(' · ');
      const acctDisplay = intlBits
        ? `${kontonummer(item.creditor_account)} · ${intlBits}`
        : kontonummer(item.creditor_account);
      info.textContent = `${localizedItemKindLabel(item.item_kind)} ${t('til', 'to')} ${item.creditor_name} (${acctDisplay}) · ${formatBatchAmount(item.amount, ccy)} · ${refText}`;

      const removeBtn = document.createElement('button');
      removeBtn.type = 'button';
      removeBtn.className = 'btn btn-ghost btn-small';
      removeBtn.textContent = t('Fjern', 'Remove');
      removeBtn.addEventListener('click', () => {
        stagedManualItems.splice(idx, 1);
        renderStagedManualItems();
      });
      li.append(info, removeBtn);
      list.append(li);
    });
  }

  el<HTMLButtonElement>('#manual-add-btn').addEventListener('click', () => {
    if (!deps.mayManage()) return;
    const statusNode = el<HTMLElement>('#batch-create-status');
    clearStatus(statusNode);
    const kind = el<HTMLSelectElement>('#manual-kind').value as ManualPaymentItemInput['item_kind'];
    const name = el<HTMLInputElement>('#manual-name').value.trim();
    const account = el<HTMLInputElement>('#manual-account').value.trim();
    const bic = el<HTMLInputElement>('#manual-bic').value.trim();
    const currency = el<HTMLSelectElement>('#manual-currency').value || 'NOK';
    const country = (el<HTMLSelectElement>('#manual-country').value || 'NO').toUpperCase();
    const rawAmount = el<HTMLInputElement>('#manual-amount').value.trim();
    const kid = el<HTMLInputElement>('#manual-kid').value.trim();
    const remittance = el<HTMLInputElement>('#manual-remittance').value.trim();

    if (!name || !account || !rawAmount) {
      setStatus(
        statusNode,
        t(
          'Fyll inn mottakers navn, kontonummer og beløp for å legge til linjen.',
          'Fill in recipient name, account number and amount to add this line.',
        ),
      );
      return;
    }
    const normAmt = normaliseAmount(rawAmount);
    if (normAmt === null || parseOreBigInt(normAmt) <= 0n) {
      setStatus(
        statusNode,
        t(
          'Beløpet må være et gyldig tall større enn null.',
          'The amount must be a valid number greater than zero.',
        ),
      );
      return;
    }
    const acctErr = validatePaymentAccountInput(account, country);
    if (acctErr !== null) {
      setStatus(statusNode, acctErr);
      return;
    }
    if (bic && !isValidBic(bic)) {
      setStatus(
        statusNode,
        t(
          'BIC/SWIFT-koden må være 8 eller 11 tegn (f.eks. DNBANOKK).',
          'The BIC/SWIFT code must be 8 or 11 characters (e.g. DNBANOKK).',
        ),
      );
      return;
    }
    if (kid && !isValidKid(kid)) {
      setStatus(
        statusNode,
        t(
          'KID-nummeret har feil kontrollsiffer (MOD10/MOD11).',
          'The KID number has an invalid check digit (MOD10/MOD11).',
        ),
      );
      return;
    }

    stagedManualItems.push({
      item_kind: kind,
      creditor_name: name,
      creditor_account: account,
      creditor_bic: bic ? bic.replace(/[\s.-]+/g, '').toUpperCase() : null,
      creditor_country: country,
      amount: normAmt,
      currency,
      kid: kid || null,
      remittance_info: kid ? null : remittance || null,
    });
    el<HTMLInputElement>('#manual-name').value = '';
    el<HTMLInputElement>('#manual-account').value = '';
    el<HTMLInputElement>('#manual-bic').value = '';
    el<HTMLSelectElement>('#manual-currency').value = 'NOK';
    el<HTMLSelectElement>('#manual-country').value = 'NO';
    el<HTMLInputElement>('#manual-amount').value = '';
    el<HTMLInputElement>('#manual-kid').value = '';
    el<HTMLInputElement>('#manual-remittance').value = '';
    renderStagedManualItems();
  });

  el<HTMLFormElement>('#batch-create-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const company = deps.getCompany();
    if (company === null || !deps.mayWrite() || isCreatingBatch) return;
    const statusNode = el<HTMLElement>('#batch-create-status');
    const submitBtn = el<HTMLButtonElement>('#batch-create-submit');
    clearStatus(statusNode);

    const canManage = deps.mayManage();
    const sourceId = Number(el<HTMLSelectElement>('#batch-source-account').value);
    const execDate = el<HTMLInputElement>('#batch-execution-date').value;
    const note = el<HTMLInputElement>('#batch-note').value.trim() || null;
    const twoPerson = canManage ? el<HTMLInputElement>('#batch-two-person').checked : true;
    const payrollVal = el<HTMLSelectElement>('#batch-payroll-run').value;
    const includeTax = el<HTMLInputElement>('#batch-include-tax').checked;
    const rawTaxKid = el<HTMLInputElement>('#batch-tax-kid').value.trim() || null;
    const effectiveTaxKid = payrollVal && includeTax ? rawTaxKid : null;
    if (!Number.isInteger(sourceId) || sourceId <= 0) {
      setStatus(
        statusNode,
        t('Velg en gyldig bankkonto å betale fra.', 'Select a valid source bank account.'),
      );
      return;
    }
    if (effectiveTaxKid && !isValidKid(effectiveTaxKid)) {
      setStatus(
        statusNode,
        t(
          'KID-nummeret har feil kontrollsiffer (MOD10/MOD11).',
          'The KID number has an invalid check digit (MOD10/MOD11).',
        ),
      );
      return;
    }

    const checkedBillBoxes = Array.from(
      document.querySelectorAll<HTMLInputElement>('#open-bills-list input[type="checkbox"]:checked'),
    );
    const billIds: number[] = [];
    const supplierItems: SupplierPaymentItemInput[] = [];
    for (const cb of checkedBillBoxes) {
      const billId = Number(cb.value);
      if (!canManage) {
        billIds.push(billId);
        continue;
      }
      const wrap = cb.closest<HTMLElement>('.pick-bill');
      const acctInput = wrap?.querySelector<HTMLInputElement>(`[data-bill-account="${billId}"]`);
      const bicInput = wrap?.querySelector<HTMLInputElement>(`[data-bill-bic="${billId}"]`);
      const countrySelect = wrap?.querySelector<HTMLSelectElement>(
        `[data-bill-country="${billId}"]`,
      );
      const acctVal = acctInput?.value.trim() ?? '';
      const bicVal = bicInput?.value.trim() ?? '';
      const countryVal = (countrySelect?.value ?? 'NO').toUpperCase();
      const defaultCountry = (countrySelect?.dataset.defaultCountry ?? 'NO').toUpperCase();

      if (acctVal) {
        const acctErr = validatePaymentAccountInput(acctVal, countryVal);
        if (acctErr !== null) {
          setStatus(statusNode, acctErr);
          acctInput?.focus();
          return;
        }
      }
      if (bicVal && !isValidBic(bicVal)) {
        setStatus(
          statusNode,
          t(
            'BIC/SWIFT-koden må være 8 eller 11 tegn (f.eks. COBADEFFXXX).',
            'The BIC/SWIFT code must be 8 or 11 characters (e.g. COBADEFFXXX).',
          ),
        );
        bicInput?.focus();
        return;
      }
      const hasOverride = acctVal !== '' || bicVal !== '' || countryVal !== defaultCountry;
      if (hasOverride) {
        supplierItems.push({
          supplier_invoice_id: billId,
          creditor_account: acctVal || null,
          creditor_bic: bicVal ? bicVal.replace(/[\s.-]+/g, '').toUpperCase() : null,
          creditor_country: countryVal !== defaultCountry ? countryVal : null,
        });
      } else {
        billIds.push(billId);
      }
    }

    if (!execDate) {
      setStatus(
        statusNode,
        t(
          'Velg utførelsesdato for betalingsbunten.',
          'Select an execution date for the payment batch.',
        ),
      );
      return;
    }

    isCreatingBatch = true;
    submitBtn.disabled = true;
    submitBtn.textContent = t('Oppretter betalingsbunt …', 'Creating payment batch …');
    try {
      const created = await createPaymentBatch(company.id, {
        source_bank_account_id: sourceId,
        execution_date: execDate,
        require_two_person_approval: twoPerson,
        note,
        supplier_invoice_ids: billIds,
        supplier_items: supplierItems,
        payroll_run_id: payrollVal ? Number(payrollVal) : null,
        include_forskuddstrekk: includeTax,
        forskuddstrekk_kid: effectiveTaxKid,
        manual_items: canManage ? stagedManualItems : [],
      });
      stagedManualItems = [];
      renderStagedManualItems();
      el<HTMLInputElement>('#batch-note').value = '';
      el<HTMLSelectElement>('#batch-payroll-run').value = '';
      el<HTMLInputElement>('#batch-tax-kid').value = '';
      for (const cb of document.querySelectorAll<HTMLInputElement>(
        '#open-bills-list input[type="checkbox"]',
      )) {
        cb.checked = false;
        const wrap = cb.closest<HTMLElement>('.pick-bill');
        const extra = wrap?.querySelector<HTMLElement>('.bill-payment-extra');
        if (extra) show(extra, false);
        const acctInput = wrap?.querySelector<HTMLInputElement>('[data-bill-account]');
        if (acctInput) acctInput.value = '';
        const bicInput = wrap?.querySelector<HTMLInputElement>('[data-bill-bic]');
        if (bicInput) bicInput.value = '';
        const countrySelect = wrap?.querySelector<HTMLSelectElement>('[data-bill-country]');
        if (countrySelect && countrySelect.dataset.defaultCountry) {
          countrySelect.value = countrySelect.dataset.defaultCountry;
        }
      }
      updateBillsTally();
      await refreshAfterWrite(
        batchesList.reloadBatches,
        statusNode,
        t(
          `Betalingsbunt ${created.batch_reference} opprettet med ${created.item_count} betalinger (${formatBatchAmount(created.total_amount, created.currency)}).`,
          created.item_count === 1
            ? `Payment batch ${created.batch_reference} created with 1 payment (${formatBatchAmount(created.total_amount, created.currency)}).`
            : `Payment batch ${created.batch_reference} created with ${created.item_count} payments (${formatBatchAmount(created.total_amount, created.currency)}).`,
        ),
      );
    } catch (error) {
      setStatus(
        statusNode,
        errorMessage(
          error,
          t('Fikk ikke opprettet betalingsbunten.', 'Could not create the payment batch.'),
        ),
      );
    } finally {
      isCreatingBatch = false;
      submitBtn.disabled = false;
      submitBtn.textContent = t('Opprett betalingsbunt', 'Create payment batch');
    }
  });

  return {
    populateBatchSelectors,
    setInitialBatches: batchesList.setInitialBatches,
    reloadBatches: batchesList.reloadBatches,
  };
}

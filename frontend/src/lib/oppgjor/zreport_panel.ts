/**
 * Daily cash settlement (Z-report / dagsoppgjør) controller for `/oppgjor/`.
 *
 * Uses exact BigInt øre comparisons and guards preview requests with a monotonic
 * `RequestSequence` invalidated on every form edit so stale previews can never
 * overwrite edited amounts or be booked accidentally.
 */

import { normaliseAmount, parseOreBigInt } from '../amount';
import {
  bookZReport,
  previewZReport,
  type Company,
  type LedgerAccount,
  type ZReportPaymentLineInput,
  type ZReportPaymentMethod,
  type ZReportPreview,
  type ZReportRequest,
  type ZReportSaleLineInput,
} from '../api';
import { createRequestSequence } from '../async_guards';
import { clearStatus, el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import {
  DEFAULT_PAYMENT_ACCOUNT,
  PAYMENT_METHOD_LABELS,
  ZREPORT_PAYMENT_ACCOUNTS,
  availableSalesTaxCodes,
  computeZReportBalance,
  defaultIncomeAccountForTaxCode,
  isVatActiveOn,
} from '../oppgjor';
import {
  oppgjorErrMessage,
  renderNoticeList,
  renderVoucherLines,
  showOppgjorReceipt,
} from './settlement_csv';

const PAYMENT_METHOD_CYCLE: readonly ZReportPaymentMethod[] = [
  'kontant',
  'bankkort',
  'vipps',
  'gavekort',
  'annet',
];

export interface ZReportDeps {
  getCompany: () => Company;
  getRevenueAccounts: () => LedgerAccount[];
  mayWrite: () => boolean;
}

export function createZReportController(deps: ZReportDeps) {
  const zForm = el<HTMLFormElement>('#z-form');
  const zStatus = el<HTMLParagraphElement>('#z-status');
  const zDateInput = el<HTMLInputElement>('#z-date');
  const zNumberInput = el<HTMLInputElement>('#z-number');
  const zDescInput = el<HTMLInputElement>('#z-description');
  const zSalesRows = el<HTMLDivElement>('#z-sales-rows');
  const zPaymentRows = el<HTMLDivElement>('#z-payment-rows');
  const zBalanceBanner = el<HTMLDivElement>('#z-balance-banner');
  const zAllowVariance = el<HTMLInputElement>('#z-allow-variance');
  const zVarianceReasonWrap = el<HTMLLabelElement>('#z-variance-reason-wrap');
  const zVarianceReason = el<HTMLInputElement>('#z-variance-reason');
  const btnPreviewZ = el<HTMLButtonElement>('#btn-preview-z');
  const zPreviewCard = el<HTMLDivElement>('#z-preview-card');
  const btnBookZ = el<HTMLButtonElement>('#btn-book-z');

  const previewSeq = createRequestSequence();
  let lastZRequest: ZReportRequest | null = null;
  let lastZPreview: ZReportPreview | null = null;
  let isBookingZ = false;

  function invalidatePreview(): void {
    previewSeq.invalidate();
    lastZRequest = null;
    lastZPreview = null;
    // Re-enable immediately so edits made while a preview request is in flight
    // never leave the button permanently disabled after the stale request settles.
    btnPreviewZ.disabled = false;
    btnPreviewZ.textContent = 'Forhåndsvis bilag';
    show(zPreviewCard, false);
  }

  function populateSaleTaxSelect(select: HTMLSelectElement, preferredCode?: string): void {
    const company = deps.getCompany();
    const vatActive = isVatActiveOn(company, zDateInput.value || todayIso());
    const options = availableSalesTaxCodes(vatActive);
    const current = preferredCode ?? select.value;
    select.replaceChildren(
      ...options.map((opt) => {
        const node = document.createElement('option');
        node.value = opt.code;
        node.textContent = opt.label;
        return node;
      }),
    );
    if (options.some((o) => o.code === current)) {
      select.value = current;
    } else {
      select.value = vatActive ? '3' : '0';
    }
  }

  function syncRemoveButtons(): void {
    const saleButtons = zSalesRows.querySelectorAll<HTMLButtonElement>('button');
    for (const btn of saleButtons) btn.disabled = zSalesRows.children.length <= 1;
    const payButtons = zPaymentRows.querySelectorAll<HTMLButtonElement>('button');
    for (const btn of payButtons) btn.disabled = zPaymentRows.children.length <= 1;
  }

  function refreshLiveBalance(): void {
    const saleValues = Array.from(
      zSalesRows.querySelectorAll<HTMLInputElement>('[data-role="sale-amount"]'),
    ).map((i) => i.value);
    const payValues = Array.from(
      zPaymentRows.querySelectorAll<HTMLInputElement>('[data-role="pay-amount"]'),
    ).map((i) => i.value);

    const summary = computeZReportBalance(saleValues, payValues);
    zBalanceBanner.dataset.state = summary.status;
    el('#z-live-sales').textContent = kroner(summary.totalSalesDecimal);
    el('#z-live-payments').textContent = kroner(summary.totalPaymentsDecimal);

    const pill = el('#z-live-pill');
    const note = el('#z-live-note');

    if (summary.status === 'empty') {
      pill.textContent = 'Ikke utfylt';
      note.textContent = 'Fyll inn salg og betalingsmåter for å kontrollere balansen.';
    } else if (summary.status === 'balanced') {
      pill.textContent = 'I balanse';
      note.textContent = 'Salg og betalinger stemmer på øret.';
    } else if (summary.status === 'shortage') {
      pill.textContent = 'Kassamanko';
      note.textContent = `Manko ${kroner(summary.absVarianceDecimal)} føres til debet på konto 7790 (mva-kode 0).`;
    } else if (summary.status === 'overage') {
      pill.textContent = 'Kassaoverskudd';
      note.textContent = `Overskudd ${kroner(summary.absVarianceDecimal)} føres til kredit på konto 3900 (mva-kode 0).`;
    } else {
      pill.textContent = 'Ugyldig tall';
      note.textContent = 'Kontroller beløpene: bruk positive tall med inntil to desimaler.';
    }

    const hasVariance = summary.status === 'shortage' || summary.status === 'overage';
    show(zVarianceReasonWrap, hasVariance && zAllowVariance.checked);
  }

  function addSaleRow(initialTaxCode?: string): void {
    const row = document.createElement('div');
    row.className = 'dyn-row';

    const taxField = document.createElement('label');
    taxField.className = 'dyn-field';
    const taxSpan = document.createElement('span');
    taxSpan.textContent = 'MVA-kode';
    const taxSelect = document.createElement('select');
    taxSelect.dataset.role = 'sale-tax';
    populateSaleTaxSelect(taxSelect, initialTaxCode);
    taxField.append(taxSpan, taxSelect);

    const amountField = document.createElement('label');
    amountField.className = 'dyn-field';
    const amountSpan = document.createElement('span');
    amountSpan.textContent = 'Brutto beløp (inkl. mva)';
    const amountInput = document.createElement('input');
    amountInput.type = 'text';
    amountInput.inputMode = 'decimal';
    amountInput.placeholder = '0,00';
    amountInput.className = 'dyn-amount';
    amountInput.dataset.role = 'sale-amount';
    amountField.append(amountSpan, amountInput);

    const accField = document.createElement('label');
    accField.className = 'dyn-field';
    const accSpan = document.createElement('span');
    accSpan.textContent = 'Salgskonto';
    const accSelect = document.createElement('select');
    accSelect.dataset.role = 'sale-account';
    const stdOpt = document.createElement('option');
    stdOpt.value = '';
    stdOpt.textContent = `Standard (${defaultIncomeAccountForTaxCode(taxSelect.value)})`;
    accSelect.append(stdOpt);
    for (const acc of deps.getRevenueAccounts()) {
      const opt = document.createElement('option');
      opt.value = acc.number;
      opt.textContent = `${acc.number} ${acc.description}`;
      accSelect.append(opt);
    }
    accField.append(accSpan, accSelect);

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn btn-ghost btn-small';
    removeBtn.textContent = 'Fjern';
    removeBtn.addEventListener('click', () => {
      if (zSalesRows.children.length <= 1) return;
      row.remove();
      syncRemoveButtons();
      refreshLiveBalance();
      invalidatePreview();
    });

    taxSelect.addEventListener('change', () => {
      stdOpt.textContent = `Standard (${defaultIncomeAccountForTaxCode(taxSelect.value)})`;
      invalidatePreview();
    });
    amountInput.addEventListener('input', () => {
      refreshLiveBalance();
      invalidatePreview();
    });
    accSelect.addEventListener('change', () => {
      invalidatePreview();
    });

    row.append(taxField, amountField, accField, removeBtn);
    zSalesRows.append(row);
    syncRemoveButtons();
    refreshLiveBalance();
  }

  function addPaymentRow(initialMethod?: ZReportPaymentMethod): void {
    const existingMethods = new Set(
      Array.from(zPaymentRows.querySelectorAll<HTMLSelectElement>('[data-role="pay-method"]')).map(
        (s) => s.value as ZReportPaymentMethod,
      ),
    );
    const chosenMethod: ZReportPaymentMethod =
      initialMethod ??
      PAYMENT_METHOD_CYCLE.find((m) => !existingMethods.has(m)) ??
      'bankkort';

    const row = document.createElement('div');
    row.className = 'dyn-row';

    const methodField = document.createElement('label');
    methodField.className = 'dyn-field';
    const methodSpan = document.createElement('span');
    methodSpan.textContent = 'Betalingsmåte';
    const methodSelect = document.createElement('select');
    methodSelect.dataset.role = 'pay-method';
    for (const method of PAYMENT_METHOD_CYCLE) {
      const opt = document.createElement('option');
      opt.value = method;
      opt.textContent = PAYMENT_METHOD_LABELS[method];
      methodSelect.append(opt);
    }
    methodSelect.value = chosenMethod;
    methodField.append(methodSpan, methodSelect);

    const amountField = document.createElement('label');
    amountField.className = 'dyn-field';
    const amountSpan = document.createElement('span');
    amountSpan.textContent = 'Beløp (kr)';
    const amountInput = document.createElement('input');
    amountInput.type = 'text';
    amountInput.inputMode = 'decimal';
    amountInput.placeholder = '0,00';
    amountInput.className = 'dyn-amount';
    amountInput.dataset.role = 'pay-amount';
    amountField.append(amountSpan, amountInput);

    const accField = document.createElement('label');
    accField.className = 'dyn-field';
    const accSpan = document.createElement('span');
    accSpan.textContent = 'Konto';
    const accSelect = document.createElement('select');
    accSelect.dataset.role = 'pay-account';
    for (const acc of ZREPORT_PAYMENT_ACCOUNTS) {
      const opt = document.createElement('option');
      opt.value = acc.number;
      opt.textContent = acc.label;
      accSelect.append(opt);
    }
    accSelect.value = DEFAULT_PAYMENT_ACCOUNT[chosenMethod];
    accField.append(accSpan, accSelect);

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn btn-ghost btn-small';
    removeBtn.textContent = 'Fjern';
    removeBtn.addEventListener('click', () => {
      if (zPaymentRows.children.length <= 1) return;
      row.remove();
      syncRemoveButtons();
      refreshLiveBalance();
      invalidatePreview();
    });

    methodSelect.addEventListener('change', () => {
      const nextMethod = methodSelect.value as ZReportPaymentMethod;
      accSelect.value = DEFAULT_PAYMENT_ACCOUNT[nextMethod];
      invalidatePreview();
    });
    amountInput.addEventListener('input', () => {
      refreshLiveBalance();
      invalidatePreview();
    });
    accSelect.addEventListener('change', () => {
      invalidatePreview();
    });

    row.append(methodField, amountField, accField, removeBtn);
    zPaymentRows.append(row);
    syncRemoveButtons();
    refreshLiveBalance();
  }

  function collectPayload(): ZReportRequest | null {
    clearStatus(zStatus);
    const settlementDate = zDateInput.value.trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(settlementDate)) {
      setStatus(zStatus, 'Velg en gyldig oppgjørsdato.');
      return null;
    }

    const salesLines: ZReportSaleLineInput[] = [];
    for (const row of zSalesRows.querySelectorAll<HTMLDivElement>('.dyn-row')) {
      const taxCode = row.querySelector<HTMLSelectElement>('[data-role="sale-tax"]')?.value ?? '';
      const rawAmount =
        row.querySelector<HTMLInputElement>('[data-role="sale-amount"]')?.value.trim() ?? '';
      const incomeAccount =
        row.querySelector<HTMLSelectElement>('[data-role="sale-account"]')?.value || null;
      const amount = normaliseAmount(rawAmount, 2);
      if (rawAmount === '' || amount === null || parseOreBigInt(amount) <= 0n) {
        setStatus(zStatus, 'Alle salgslinjer må ha et gyldig bruttobeløp større enn null.');
        return null;
      }
      salesLines.push({
        tax_code: taxCode,
        gross_amount: amount,
        income_account: incomeAccount,
      });
    }

    const paymentLines: ZReportPaymentLineInput[] = [];
    for (const row of zPaymentRows.querySelectorAll<HTMLDivElement>('.dyn-row')) {
      const method = (row.querySelector<HTMLSelectElement>('[data-role="pay-method"]')?.value ??
        'kontant') as ZReportPaymentMethod;
      const rawAmount =
        row.querySelector<HTMLInputElement>('[data-role="pay-amount"]')?.value.trim() ?? '';
      const accountNumber =
        row.querySelector<HTMLSelectElement>('[data-role="pay-account"]')?.value || null;
      const amount = normaliseAmount(rawAmount, 2);
      if (rawAmount === '' || amount === null || parseOreBigInt(amount) <= 0n) {
        setStatus(zStatus, 'Alle betalingslinjer må ha et gyldig beløp større enn null.');
        return null;
      }
      paymentLines.push({
        method,
        amount,
        account_number: accountNumber,
      });
    }

    const zNumber = zNumberInput.value.trim() || null;
    const description = zDescInput.value.trim();
    const allowVariance = zAllowVariance.checked;
    const varianceReason = zVarianceReason.value.trim() || null;

    return {
      settlement_date: settlementDate,
      z_number: zNumber,
      description,
      sales_lines: salesLines,
      payment_lines: paymentLines,
      allow_variance: allowVariance,
      variance_reason: allowVariance ? varianceReason : null,
    };
  }

  function renderPreview(preview: ZReportPreview): void {
    el('#z-preview-title').textContent = `Forhåndsvisning: ${preview.description}`;
    el('#z-preview-meta').textContent =
      `Oppgjørsdato ${isoDate(preview.settlement_date)}${preview.z_number ? ` | Z-nr ${preview.z_number}` : ''} | Journal BILAG`;

    const badge = el('#z-preview-badge');
    const varianceOre = parseOreBigInt(preview.variance);
    if (varianceOre === 0n) {
      badge.textContent = 'I balanse';
      badge.className = 'pill pill-positive';
    } else if (varianceOre < 0n) {
      badge.textContent = `Kassamanko (${preview.variance_account ?? '7790'})`;
      badge.className = 'pill pill-warn';
    } else {
      badge.textContent = `Kassaoverskudd (${preview.variance_account ?? '3900'})`;
      badge.className = 'pill pill-warn';
    }

    el('#z-kpi-gross').textContent = kroner(preview.total_sales_gross);
    el('#z-kpi-net').textContent = kroner(preview.total_sales_net);
    el('#z-kpi-vat').textContent = kroner(preview.total_vat);
    el('#z-kpi-payments').textContent = kroner(preview.total_payments);
    el('#z-kpi-variance').textContent = kroner(preview.variance);

    renderNoticeList(el('#z-warnings'), 'Merknader', preview.warnings);
    const autoItems = preview.will_create_accounts.map(
      (num) => `Konto ${num} opprettes automatisk i kontoplanen ved bokføring.`,
    );
    renderNoticeList(el('#z-autocreate'), 'Kontoplan', autoItems);

    renderVoucherLines(el('#z-lines-body'), preview.lines);
    el('#z-sum-debit').textContent = kroner(preview.total_debit);
    el('#z-sum-credit').textContent = kroner(preview.total_credit);

    show(btnBookZ, deps.mayWrite());
    show(zPreviewCard, true);
  }

  async function handlePreview(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (isBookingZ) return;
    show(el('#z-receipt'), false);
    const payload = collectPayload();
    if (payload === null) return;

    const company = deps.getCompany();
    const ticket = previewSeq.next();
    lastZRequest = null;
    lastZPreview = null;
    show(zPreviewCard, false);
    btnPreviewZ.disabled = true;
    btnPreviewZ.textContent = 'Beregner bilag …';
    try {
      const preview = await previewZReport(company.id, payload);
      if (!previewSeq.isCurrent(ticket)) return;
      lastZRequest = payload;
      lastZPreview = preview;
      renderPreview(preview);
    } catch (error) {
      if (!previewSeq.isCurrent(ticket)) return;
      invalidatePreview();
      setStatus(zStatus, oppgjorErrMessage(error, 'Kunne ikke forhåndsvise dagsoppgjøret.'));
    } finally {
      if (previewSeq.isCurrent(ticket)) {
        btnPreviewZ.disabled = false;
        btnPreviewZ.textContent = 'Forhåndsvis bilag';
      }
    }
  }

  async function handleBook(): Promise<void> {
    if (isBookingZ) return;
    clearStatus(zStatus);
    if (!deps.mayWrite()) {
      setStatus(zStatus, 'Du har ikke tilgang til å bokføre bilag i dette selskapet.');
      return;
    }
    if (lastZRequest === null || lastZPreview === null) {
      setStatus(zStatus, 'Forhåndsvis dagsoppgjøret før du bokfører.');
      return;
    }

    const company = deps.getCompany();
    const requestPayload = lastZRequest;
    isBookingZ = true;
    btnBookZ.disabled = true;
    btnBookZ.textContent = 'Bokfører …';
    try {
      const booked = await bookZReport(company.id, requestPayload);
      showOppgjorReceipt(
        '#z-receipt',
        '#z-receipt-title',
        '#z-receipt-meta',
        '#z-receipt-link',
        booked,
        'Dagsoppgjøret er',
      );
      resetForm();
    } catch (error) {
      setStatus(zStatus, oppgjorErrMessage(error, 'Kunne ikke bokføre dagsoppgjøret.'));
    } finally {
      isBookingZ = false;
      btnBookZ.disabled = false;
      btnBookZ.textContent = 'Bokfør dagsoppgjør';
    }
  }

  function resetForm(): void {
    const company = deps.getCompany();
    zDateInput.value = todayIso();
    zNumberInput.value = '';
    zDescInput.value = '';
    zAllowVariance.checked = true;
    zVarianceReason.value = '';
    zSalesRows.replaceChildren();
    zPaymentRows.replaceChildren();
    addSaleRow(isVatActiveOn(company, zDateInput.value) ? '3' : '0');
    addPaymentRow('kontant');
    invalidatePreview();
    refreshLiveBalance();
  }

  function wire(): void {
    el('#btn-add-sale').addEventListener('click', () => {
      addSaleRow();
      invalidatePreview();
    });
    el('#btn-add-payment').addEventListener('click', () => {
      addPaymentRow();
      invalidatePreview();
    });
    zDateInput.addEventListener('change', () => {
      for (const row of zSalesRows.querySelectorAll<HTMLDivElement>('.dyn-row')) {
        const sel = row.querySelector<HTMLSelectElement>('[data-role="sale-tax"]');
        if (sel === null) continue;
        populateSaleTaxSelect(sel);
        const accSelect = row.querySelector<HTMLSelectElement>('[data-role="sale-account"]');
        const firstOpt = accSelect?.options[0];
        if (firstOpt && firstOpt.value === '') {
          firstOpt.textContent = `Standard (${defaultIncomeAccountForTaxCode(sel.value)})`;
        }
      }
      invalidatePreview();
    });
    zNumberInput.addEventListener('input', invalidatePreview);
    zDescInput.addEventListener('input', invalidatePreview);
    zAllowVariance.addEventListener('change', () => {
      refreshLiveBalance();
      invalidatePreview();
    });
    zVarianceReason.addEventListener('input', invalidatePreview);

    zForm.addEventListener('submit', (event) => {
      void handlePreview(event);
    });
    btnBookZ.addEventListener('click', () => {
      void handleBook();
    });
    el('#btn-reset-z').addEventListener('click', () => {
      clearStatus(zStatus);
      resetForm();
    });
    el('#z-receipt-close').addEventListener('click', () => {
      show(el('#z-receipt'), false);
    });
  }

  return { wire, resetForm };
}

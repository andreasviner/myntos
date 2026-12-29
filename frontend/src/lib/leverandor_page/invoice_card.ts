/**
 * Supplier invoice & credit-note card renderer extracted from
 * `src/pages/leverandorfaktura.astro` to keep the page modular and prevent
 * double-payment / float-comparison bugs in inline payment forms.
 */

import { parseDecimalToOreBigInt } from '../amount';
import {
  ApiError,
  reverseSupplierInvoice,
  submitAttesteringRequest,
  type AttesteringRequest,
} from '../api';
import {
  registerSupplierPaymentFx,
  type SupplierInvoiceFx,
} from '../api_valuta_oppgjor';
import {
  attesteringProgressLabel,
  attesteringStatusTone,
  canSubmitDocumentForApproval,
  localizedAttesteringStatusLabel,
} from '../attestering';
import { refreshAfterWrite } from '../async_guards';
import { clearStatus, createNode as node, setStatus } from '../dom';
import { formatDecimalInput, isoDate, kontonummer, kroner, osloToday } from '../format';
import { t, translateText } from '../i18n';
import {
  canPaySupplierInvoice,
  canReverseSupplierInvoice,
  estimateNokFromForeign,
  estimateSupplierPaymentFxDiff,
  formatCurrencyAmount,
  formatExchangeRate,
  parsePositiveDecimalAmount,
  supplierStateLabel,
  supplierStateTone,
} from '../leverandorfaktura';
import { normalizeNorwegianDecimal } from '../number_parse';
import {
  openPsd2PayDialog,
  type Psd2PaymentReadiness,
  type Psd2SupplierInvoiceSummary,
} from '../psd2_pay_flow';
import { buildSupplierInvoiceAmountSummary } from './amount_summary';
import {
  appendSupplierInvoiceAttachments,
  createSupplierAttachControl,
} from './attachments';
import {
  createCreditNoteOffsetControl,
  renderCreditNoteApplications,
} from './credit_note_offset';
import { formatLineDimensionTags } from './dimensions';

export interface InvoiceCardDeps {
  companyId: number;
  mayWrite: () => boolean;
  canPayViaPsd2: () => boolean;
  psd2Readiness: Psd2PaymentReadiness;
  selectedPsd2InvoiceIds: Set<number>;
  onPsd2SelectionChange: () => void;
  toPsd2InvoiceSummary: (invoice: SupplierInvoiceFx) => Psd2SupplierInvoiceSummary;
  approvalsByInvoice: ReadonlyMap<number, AttesteringRequest>;
  dimLookup: ReadonlyMap<number, string>;
  openInvoices: readonly SupplierInvoiceFx[];
  listStatus: HTMLElement;
  refreshList: (throwOnError?: boolean) => Promise<void>;
}

export function renderSupplierInvoiceCard(
  invoice: SupplierInvoiceFx,
  deps: InvoiceCardDeps,
): HTMLElement {
  const card = node('article', undefined, 'inv-card');
  const isForeign = (invoice.currency || 'NOK').trim().toUpperCase() !== 'NOK';

  const top = node('div', undefined, 'inv-top');
  const left = node('div');
  const titleRow = node('div', undefined, 'inv-title-row');
  if (deps.canPayViaPsd2() && canPaySupplierInvoice(invoice) && !invoice.is_credit_note) {
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.className = 'inv-select-cb';
    cb.checked = deps.selectedPsd2InvoiceIds.has(invoice.id);
    cb.setAttribute(
      'aria-label',
      t(
        `Velg leverandørfaktura ${invoice.invoice_number} for bankbetaling`,
        `Select supplier invoice ${invoice.invoice_number} for bank payment`,
      ),
    );
    cb.addEventListener('change', () => {
      if (cb.checked) deps.selectedPsd2InvoiceIds.add(invoice.id);
      else deps.selectedPsd2InvoiceIds.delete(invoice.id);
      deps.onPsd2SelectionChange();
    });
    titleRow.append(cb);
  }

  const title = node('span', undefined, 'inv-title');
  const supplierSpan = node('span', invoice.supplier_name);
  supplierSpan.setAttribute('data-no-translate', '');
  const numberSpan = node('span', invoice.invoice_number);
  numberSpan.setAttribute('data-no-translate', '');
  title.append(supplierSpan, t(' · nr. ', ' · no. '), numberSpan);

  const stateBadge = node('span', translateText(supplierStateLabel(invoice.payment_state)), 'badge');
  stateBadge.dataset.tone = supplierStateTone(invoice.payment_state);
  titleRow.append(title, stateBadge);
  if (isForeign) {
    const fxBadge = node(
      'span',
      t(
        `${invoice.currency} · kurs ${formatExchangeRate(invoice.exchange_rate)}`,
        `${invoice.currency} · rate ${formatExchangeRate(invoice.exchange_rate)}`,
      ),
      'badge',
    );
    fxBadge.dataset.tone = 'muted';
    titleRow.append(fxBadge);
  }
  if (invoice.is_credit_note) {
    const cnBadge = node('span', t('Kreditnota', 'Credit note'), 'badge');
    cnBadge.dataset.tone = 'muted';
    titleRow.append(cnBadge);
  }
  const approvalReq = deps.approvalsByInvoice.get(invoice.id);
  if (approvalReq !== undefined) {
    const approvalText =
      approvalReq.status === 'delvis_godkjent'
        ? t(
            `Attestering: ${attesteringProgressLabel(approvalReq)}`,
            `Approval: ${approvalReq.approvals_count} of ${approvalReq.required_approvals} approvals`,
          )
        : t(
            `Attestering: ${localizedAttesteringStatusLabel(approvalReq.status)}`,
            `Approval: ${localizedAttesteringStatusLabel(approvalReq.status)}`,
          );
    const appBadge = node('span', approvalText, 'badge');
    appBadge.dataset.tone = attesteringStatusTone(approvalReq.status);
    titleRow.append(appBadge);
  }

  const metaParts = [
    t(
      `Fakturadato ${isoDate(invoice.invoice_date)}`,
      `Invoice date ${isoDate(invoice.invoice_date)}`,
    ),
    t(`Forfall ${isoDate(invoice.due_date)}`, `Due ${isoDate(invoice.due_date)}`),
    t(`Bilag ${invoice.voucher_no}`, `Voucher ${invoice.voucher_no}`),
  ];
  if (isForeign && invoice.exchange_rate_date) {
    metaParts.push(
      t(
        `Kursdato ${isoDate(invoice.exchange_rate_date)}`,
        `Rate date ${isoDate(invoice.exchange_rate_date)}`,
      ),
    );
  }
  if (invoice.payment_reference) metaParts.push(`KID ${invoice.payment_reference}`);
  if (invoice.supplier_bank_account) {
    metaParts.push(
      t(
        `Konto ${kontonummer(invoice.supplier_bank_account)}`,
        `Account ${kontonummer(invoice.supplier_bank_account)}`,
      ),
    );
  }
  left.append(titleRow, node('p', metaParts.join(' · '), 'inv-meta'));

  const right = node('div', undefined, 'inv-amounts');
  const amountSummary = buildSupplierInvoiceAmountSummary(invoice);
  right.append(
    node('div', amountSummary.mainLabel, 'inv-outstanding'),
    node('div', amountSummary.subText, 'inv-sub-amount'),
  );
  top.append(left, right);
  card.append(top);

  const details = node('div', undefined, 'inv-details');
  if (invoice.lines.length > 0) {
    const linesList = node('ul', undefined, 'inv-lines-list');
    for (const line of invoice.lines) {
      const label = translateText(line.type_label ?? line.account_description);
      const vatPart = line.tax_code
        ? t(` (mva-kode ${line.tax_code})`, ` (VAT code ${line.tax_code})`)
        : '';
      const dimTags = formatLineDimensionTags(line.dimension_value_ids, deps.dimLookup);
      const dimPart = dimTags.length > 0 ? ` · ${dimTags.join(' · ')}` : '';
      linesList.append(
        node(
          'li',
          `${label} ${line.account_number}: ${kroner(line.gross_amount)}${vatPart}${dimPart}`,
          'muted',
        ),
      );
    }
    details.append(linesList);
  }

  if (invoice.payments.length > 0) {
    const payList = node('ul', undefined, 'inv-payments-list');
    for (const pay of invoice.payments) {
      const fxDiffOre = parseDecimalToOreBigInt(pay.fx_gain_loss) ?? 0n;
      let fxNote = '';
      if (isForeign) {
        const nokText = t(`betalt ${kroner(pay.paid_nok)}`, `paid ${kroner(pay.paid_nok)}`);
        if (fxDiffOre > 0n) {
          fxNote = t(
            `, ${nokText}, valutagevinst ${kroner(pay.fx_gain_loss)} på 8060`,
            `, ${nokText}, FX gain ${kroner(pay.fx_gain_loss)} on 8060`,
          );
        } else if (fxDiffOre < 0n) {
          const absLoss = kroner(pay.fx_gain_loss.trim().replace(/^[-−]/, ''));
          fxNote = t(
            `, ${nokText}, valutatap ${absLoss} på 8160`,
            `, ${nokText}, FX loss ${absLoss} on 8160`,
          );
        } else {
          fxNote = `, ${nokText}`;
        }
      }
      const verb = invoice.is_credit_note ? t('Tilbakebetalt', 'Refunded') : t('Betalt', 'Paid');
      payList.append(
        node(
          'li',
          t(
            `${verb} ${isoDate(pay.paid_on)}: ${formatCurrencyAmount(pay.amount, invoice.currency)}${fxNote} (bilag ${pay.voucher_no}, konto ${pay.payment_account})`,
            `${verb} ${isoDate(pay.paid_on)}: ${formatCurrencyAmount(pay.amount, invoice.currency)}${fxNote} (voucher ${pay.voucher_no}, account ${pay.payment_account})`,
          ),
        ),
      );
    }
    details.append(payList);
  }

  appendSupplierInvoiceAttachments(details, {
    companyId: deps.companyId,
    invoice,
    mayWrite: deps.mayWrite,
    listStatus: deps.listStatus,
    refreshList: deps.refreshList,
  });
  const cnAppsEl = renderCreditNoteApplications({
    companyId: deps.companyId,
    invoice,
    mayWrite: deps.mayWrite,
    listStatus: deps.listStatus,
    refreshList: deps.refreshList,
  });
  if (cnAppsEl !== null) details.append(cnAppsEl);
  card.append(details);

  if (deps.mayWrite()) {
    const actions = node('div', undefined, 'inv-actions');
    let payForm: HTMLFormElement | null = null;
    let cnOffsetForm: HTMLFormElement | null = null;
    let cardActionInFlight = false;
    const cardActionButtons: HTMLButtonElement[] = [];
    const setCardActionsBusy = (busy: boolean): void => {
      cardActionInFlight = busy;
      for (const btn of cardActionButtons) btn.disabled = busy;
    };

    const cnOffset = createCreditNoteOffsetControl({
      companyId: deps.companyId,
      creditNote: invoice,
      mayWrite: deps.mayWrite,
      openInvoices: deps.openInvoices,
      listStatus: deps.listStatus,
      refreshList: deps.refreshList,
    });
    if (cnOffset !== null) {
      cardActionButtons.push(cnOffset.button);
      actions.append(cnOffset.button);
      cnOffsetForm = cnOffset.form;
    }

    if (canPaySupplierInvoice(invoice)) {
      const payToggle = node(
        'button',
        invoice.is_credit_note
          ? t('Registrer tilbakebetaling', 'Record refund')
          : t('Registrer betaling', 'Record payment'),
        'btn btn-primary btn-small',
      );
      payToggle.type = 'button';
      cardActionButtons.push(payToggle);

      payForm = node('form', undefined, 'pay-form');
      payForm.noValidate = true;
      payForm.hidden = true;

      const dateField = node('label', undefined, 'field');
      const dateInput = node('input');
      dateInput.type = 'date';
      dateInput.value = osloToday();
      dateInput.required = true;
      dateField.append(node('span', t('Betalingsdato', 'Payment date')), dateInput);

      const amountField = node('label', undefined, 'field');
      const amountInput = node('input');
      amountInput.type = 'text';
      amountInput.inputMode = 'decimal';
      amountInput.value = formatDecimalInput(invoice.outstanding, {
        minFractionDigitsIfNonInteger: 2,
      });
      amountInput.required = true;
      amountField.append(
        node(
          'span',
          isForeign
            ? t(`Beløp i ${invoice.currency}`, `Amount in ${invoice.currency}`)
            : t('Beløp (NOK)', 'Amount (NOK)'),
        ),
        amountInput,
      );

      let nokPaidInput: HTMLInputElement | null = null;
      let payFxHint: HTMLParagraphElement | null = null;
      let nokField: HTMLLabelElement | null = null;
      if (isForeign) {
        nokField = node('label', undefined, 'field');
        nokPaidInput = node('input');
        nokPaidInput.type = 'text';
        nokPaidInput.inputMode = 'decimal';
        const formattedNok = formatDecimalInput(invoice.outstanding_nok, {
          minFractionDigitsIfNonInteger: 2,
        });
        nokPaidInput.value = formattedNok;
        nokPaidInput.placeholder = formattedNok;
        nokField.append(
          node('span', t('Betalt beløp i NOK (fra bank)', 'Amount paid in NOK (from bank)')),
          nokPaidInput,
        );

        payFxHint = node('p', undefined, 'pay-fx-hint');
        const updatePayFxPreview = (): void => {
          if (payFxHint === null || nokPaidInput === null) return;
          const rawForeign = normalizeNorwegianDecimal(amountInput.value, { decimals: 2 });
          const rawNok = normalizeNorwegianDecimal(nokPaidInput.value, { decimals: 2 });
          const foreignOre = parseDecimalToOreBigInt(rawForeign);
          const outstandingOre = parseDecimalToOreBigInt(invoice.outstanding);
          const isFull =
            foreignOre !== null && outstandingOre !== null && foreignOre === outstandingOre;
          const carryingNok = isFull
            ? invoice.outstanding_nok
            : (estimateNokFromForeign(rawForeign, invoice.exchange_rate) ??
              invoice.outstanding_nok);
          if (!rawNok) {
            payFxHint.textContent = t(
              `Bokført verdi på 2400: ${kroner(carryingNok)}. La feltet stå tomt for 0,00 kr i valutadifferanse.`,
              `Booked value on 2400: ${kroner(carryingNok)}. Leave blank for NOK 0.00 currency difference.`,
            );
            return;
          }
          const diff = estimateSupplierPaymentFxDiff(carryingNok, rawNok, invoice.is_credit_note);
          if (diff.kind === 'gain') {
            payFxHint.textContent = t(
              `Valutagevinst ${kroner(diff.amount)} føres kredit konto 8060 (mva-fritt).`,
              `FX gain ${kroner(diff.amount)} posted credit account 8060 (VAT-free).`,
            );
          } else if (diff.kind === 'loss') {
            payFxHint.textContent = t(
              `Valutatap ${kroner(diff.amount)} føres debet konto 8160 (mva-fritt).`,
              `FX loss ${kroner(diff.amount)} posted debit account 8160 (VAT-free).`,
            );
          } else {
            payFxHint.textContent = t(
              `Ingen valutadifferanse (bokført verdi ${kroner(carryingNok)}).`,
              `No currency difference (booked value ${kroner(carryingNok)}).`,
            );
          }
        };
        amountInput.addEventListener('input', updatePayFxPreview);
        nokPaidInput.addEventListener('input', updatePayFxPreview);
        updatePayFxPreview();
      }

      const methodField = node('label', undefined, 'field');
      const methodSelect = node('select');
      const bankOpt = node('option', t('Bank (1920)', 'Bank (1920)'));
      bankOpt.value = 'bank';
      const cashOpt = node('option', t('Kontant (1900)', 'Cash (1900)'));
      cashOpt.value = 'kontant';
      methodSelect.append(bankOpt, cashOpt);
      methodField.append(node('span', t('Betalt via', 'Paid via')), methodSelect);

      const paySubmit = node(
        'button',
        t('Bokfør betaling', 'Post payment'),
        'btn btn-primary btn-small',
      );
      paySubmit.type = 'submit';
      const payStatus = node('p', undefined, 'status');
      payStatus.hidden = true;

      payForm.append(dateField, amountField);
      if (nokField !== null) payForm.append(nokField);
      payForm.append(methodField, paySubmit);
      if (payFxHint !== null) payForm.append(payFxHint);
      payForm.append(payStatus);

      payToggle.addEventListener('click', () => {
        if (cardActionInFlight) return;
        if (payForm !== null) payForm.hidden = !payForm.hidden;
      });

      payForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (cardActionInFlight || !deps.mayWrite()) return;
        const cleaned = parsePositiveDecimalAmount(amountInput.value, { decimals: 2 });
        if (!dateInput.value || cleaned === null) {
          setStatus(
            payStatus,
            t(
              'Oppgi betalingsdato og et gyldig beløp over 0.',
              'Enter a payment date and a valid amount greater than 0.',
            ),
          );
          return;
        }
        let cleanedNok: string | null = null;
        if (isForeign && nokPaidInput !== null && nokPaidInput.value.trim() !== '') {
          cleanedNok = parsePositiveDecimalAmount(nokPaidInput.value, { decimals: 2 });
          if (cleanedNok === null) {
            setStatus(
              payStatus,
              t(
                'Betalt beløp i NOK må være et gyldig beløp over 0.',
                'Amount paid in NOK must be a valid amount greater than 0.',
              ),
            );
            return;
          }
        }
        setCardActionsBusy(true);
        paySubmit.disabled = true;
        clearStatus(payStatus);
        void registerSupplierPaymentFx(deps.companyId, invoice.id, {
          paid_on: dateInput.value,
          amount: cleaned,
          payment_method: methodSelect.value as 'bank' | 'kontant',
          nok_paid_amount: isForeign ? cleanedNok : null,
        })
          .then(() => {
            if (payForm !== null) payForm.hidden = true;
            return refreshAfterWrite(
              () => deps.refreshList(true),
              deps.listStatus,
              t(
                `Betaling på leverandørfaktura nr. ${invoice.invoice_number} er registrert.`,
                `Payment on supplier invoice no. ${invoice.invoice_number} recorded.`,
              ),
            );
          })
          .catch((error: unknown) => {
            setCardActionsBusy(false);
            paySubmit.disabled = false;
            setStatus(
              payStatus,
              error instanceof ApiError
                ? error.message
                : t('Vi fikk ikke registrert betalingen.', 'Could not record the payment.'),
            );
          });
      });

      actions.append(payToggle);
      if (deps.canPayViaPsd2() && !invoice.is_credit_note) {
        const psd2Btn = node(
          'button',
          t('Betal i banken (PSD2)', 'Pay in bank (PSD2)'),
          'btn btn-ghost btn-small',
        );
        psd2Btn.type = 'button';
        cardActionButtons.push(psd2Btn);
        psd2Btn.addEventListener('click', () => {
          if (cardActionInFlight) return;
          openPsd2PayDialog(
            {
              kind: 'supplier_invoices',
              companyId: deps.companyId,
              invoices: [deps.toPsd2InvoiceSummary(invoice)],
            },
            deps.psd2Readiness,
          );
        });
        actions.append(psd2Btn);
      }
    }

    actions.append(
      createSupplierAttachControl({
        companyId: deps.companyId,
        invoice,
        mayWrite: deps.mayWrite,
        listStatus: deps.listStatus,
        refreshList: deps.refreshList,
      }),
    );

    if (canPaySupplierInvoice(invoice) && canSubmitDocumentForApproval(approvalReq)) {
      const submitAppBtn = node(
        'button',
        t('Send til attestering', 'Submit for approval'),
        'btn btn-ghost btn-small',
      );
      submitAppBtn.type = 'button';
      cardActionButtons.push(submitAppBtn);
      submitAppBtn.addEventListener('click', () => {
        if (cardActionInFlight || !deps.mayWrite()) return;
        setCardActionsBusy(true);
        clearStatus(deps.listStatus);
        void submitAttesteringRequest(deps.companyId, {
          document_kind: 'leverandorfaktura',
          document_id: invoice.id,
        })
          .then(() =>
            refreshAfterWrite(
              () => deps.refreshList(true),
              deps.listStatus,
              t(
                `Leverandørfaktura nr. ${invoice.invoice_number} er sendt til attestering.`,
                `Supplier invoice no. ${invoice.invoice_number} has been submitted for approval.`,
              ),
            ),
          )
          .catch((error: unknown) => {
            setCardActionsBusy(false);
            setStatus(
              deps.listStatus,
              error instanceof ApiError
                ? error.message
                : t(
                    'Vi fikk ikke sendt leverandørfakturaen til attestering.',
                    'Could not submit the supplier invoice for approval.',
                  ),
            );
          });
      });
      actions.append(submitAppBtn);
    }

    if (canReverseSupplierInvoice(invoice)) {
      const revBtn = node('button', t('Reverser', 'Reverse'), 'btn btn-ghost btn-small');
      revBtn.type = 'button';
      cardActionButtons.push(revBtn);
      revBtn.addEventListener('click', () => {
        if (cardActionInFlight || !deps.mayWrite()) return;
        const ok = window.confirm(
          t(
            `Reversere leverandørfaktura nr. ${invoice.invoice_number} fra ${invoice.supplier_name}?\n\n` +
              'Det føres et motbilag i samme periode, og opprinnelig bilag blir liggende i regnskapet.',
            `Reverse supplier invoice no. ${invoice.invoice_number} from ${invoice.supplier_name}?\n\n` +
              'A reversal voucher will be posted in the same period, and the original voucher will remain in the ledger.',
          ),
        );
        if (!ok) return;
        setCardActionsBusy(true);
        clearStatus(deps.listStatus);
        void reverseSupplierInvoice(deps.companyId, invoice.id)
          .then(() =>
            refreshAfterWrite(
              () => deps.refreshList(true),
              deps.listStatus,
              t(
                `Leverandørfaktura nr. ${invoice.invoice_number} er reversert.`,
                `Supplier invoice no. ${invoice.invoice_number} has been reversed.`,
              ),
            ),
          )
          .catch((error: unknown) => {
            setCardActionsBusy(false);
            setStatus(
              deps.listStatus,
              error instanceof ApiError
                ? error.message
                : t(
                    'Vi fikk ikke reversert leverandørfakturaen.',
                    'Could not reverse the supplier invoice.',
                  ),
            );
          });
      });
      actions.append(revBtn);
    }

    card.append(actions);
    if (cnOffsetForm !== null) card.append(cnOffsetForm);
    if (payForm !== null) card.append(payForm);
  }

  return card;
}

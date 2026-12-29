/**
 * EHF detail booking, PSD2 direct-payment, dismiss, and reopen actions for `/innkommende/`.
 */

import { parseDecimalToOreBigInt } from './amount';
import {
  ApiError,
  bookIncomingEhf,
  dismissIncomingEhf,
  getSupplierInvoice,
  reopenIncomingEhf,
  type Company,
  type IncomingEhfDetail,
  type SupplierInvoice,
} from './api';
import { refreshSafely } from './async_guards';
import { clearStatus, el, setStatus } from './dom';
import { postWithDuplicateConfirm } from './duplicate_supplier_confirm';
import { t } from './i18n';
import { parseOre } from './meldinger';
import {
  rememberRecentDirectAccount,
  type MottakAccountPickerController,
} from './mottak_account_picker';
import { describePrepaidInvoice } from './mottak_prepaid';
import { normalizeNorwegianDecimal } from './number_parse';
import {
  confirmPsd2PaymentEntry,
  estimatePsd2TargetFee,
  formatMoneyWithCurrency,
  openPsd2PayDialog,
  type Psd2PaymentReadiness,
  type Psd2SupplierInvoiceSummary,
} from './psd2_pay_flow';

/** Map a supplier invoice row into the summary payload expected by the PSD2 payment dialog. */
export function supplierInvoiceToPsd2Summary(
  invoice: SupplierInvoice,
): Psd2SupplierInvoiceSummary {
  return {
    id: invoice.id,
    invoice_number: invoice.invoice_number,
    supplier_name: invoice.supplier_name,
    amount: invoice.outstanding,
    currency: invoice.currency,
    due_date: invoice.due_date,
    payment_reference: invoice.payment_reference,
    supplier_bank_account: invoice.supplier_bank_account,
    country: invoice.supplier_country ?? null,
  };
}

/** Wire an already-booked EHF/mail «Betal i banken (PSD2)» button with stale-selection guards. */
export function wireBookedSupplierInvoicePayButton(options: {
  button: HTMLButtonElement;
  statusEl: HTMLParagraphElement;
  getCompanyId: () => number;
  getTarget: () => { id: number; supplier_invoice_id: number | null } | null;
  canPayViaPsd2: () => boolean;
  getPsd2Readiness: () => Psd2PaymentReadiness;
}): void {
  const { button, statusEl, getCompanyId, getTarget, canPayViaPsd2, getPsd2Readiness } = options;
  button.addEventListener('click', () => {
    const selected = getTarget();
    if (selected === null || selected.supplier_invoice_id === null || !canPayViaPsd2()) {
      return;
    }
    const targetId = selected.id;
    const companyId = getCompanyId();
    const supplierInvId = selected.supplier_invoice_id;
    button.disabled = true;
    clearStatus(statusEl);
    void getSupplierInvoice(companyId, supplierInvId)
      .then((invoice) => {
        if (getTarget()?.id !== targetId) return;
        if (
          invoice.is_credit_note ||
          invoice.payment_state === 'betalt' ||
          parseOre(invoice.outstanding) <= 0n
        ) {
          setStatus(
            statusEl,
            t('Leverandørfakturaen er allerede betalt.', 'The supplier invoice is already paid.'),
          );
          return;
        }
        openPsd2PayDialog(
          {
            kind: 'supplier_invoices',
            companyId,
            invoices: [supplierInvoiceToPsd2Summary(invoice)],
          },
          getPsd2Readiness(),
        );
      })
      .catch((error: unknown) => {
        if (getTarget()?.id !== targetId) return;
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke hentet leverandørfakturaen.', 'Could not load the supplier invoice.'),
        );
      })
      .finally(() => {
        button.disabled = false;
      });
  });
}

/** Wire EHF booking, PSD2 pay-now, already-booked PSD2 pay, dismiss, and reopen buttons. */
export function wireEhfDetailActions(options: {
  detailStatus: HTMLParagraphElement;
  detailBookedStatus: HTMLParagraphElement;
  detailReopenStatus: HTMLParagraphElement;
  ehfTypeSelect: HTMLSelectElement;
  ehfTaxSelect: HTMLSelectElement;
  getCompany: () => Company;
  getSelectedEhf: () => IncomingEhfDetail | null;
  isDirectAccountMode: () => boolean;
  getAccountPicker: () => MottakAccountPickerController | null;
  getSelectedProjectId?: () => number | null;
  getExtraMailIds?: () => number[];
  canPayViaPsd2: () => boolean;
  getPsd2Readiness: () => Psd2PaymentReadiness;
  clearAllEhfStatuses: () => void;
  drawEhfDetail: (doc: IncomingEhfDetail) => void;
  refreshList: () => Promise<void>;
}): void {
  const {
    detailStatus,
    detailBookedStatus,
    detailReopenStatus,
    ehfTypeSelect,
    ehfTaxSelect,
    getCompany,
    getSelectedEhf,
    isDirectAccountMode,
    getAccountPicker,
    getSelectedProjectId,
    getExtraMailIds,
    canPayViaPsd2,
    getPsd2Readiness,
    clearAllEhfStatuses,
    drawEhfDetail,
    refreshList,
  } = options;

  const resolveEhfBookingTarget = (): {
    type_code: string | null;
    account_number: string | null;
  } | null => {
    if (!isDirectAccountMode()) {
      return { type_code: ehfTypeSelect.value, account_number: null };
    }
    const picker = getAccountPicker();
    const picked = picker?.getSelectedAccount() ?? null;
    if (picked === null) {
      setStatus(
        detailStatus,
        t(
          'Velg en gyldig konto fra selskapets kontoplan før du bokfører.',
          'Select a valid account from the company chart of accounts before posting.',
        ),
      );
      picker?.focus();
      return null;
    }
    return { type_code: null, account_number: picked.number };
  };

  const bookForm = el<HTMLFormElement>('#book-form');
  const bookSubmit = el<HTMLButtonElement>('#book-submit');
  const bookPayNowBtn = el<HTMLButtonElement>('#book-pay-now-btn');
  const dismissBtn = el<HTMLButtonElement>('#dismiss-btn');
  const reopenBtn = el<HTMLButtonElement>('#reopen-btn');

  let actionInFlight = false;
  const setActionBusy = (busy: boolean): void => {
    actionInFlight = busy;
    bookSubmit.disabled = busy;
    bookPayNowBtn.disabled = busy;
    dismissBtn.disabled = busy;
    reopenBtn.disabled = busy;
  };

  bookForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (actionInFlight) return;
    const selectedEhf = getSelectedEhf();
    if (selectedEhf === null) return;
    const ehfId = selectedEhf.id;
    clearAllEhfStatuses();
    const target = resolveEhfBookingTarget();
    if (target === null) return;
    if (!ehfTaxSelect.value) {
      setStatus(
        detailStatus,
        t('Velg mva-kode før du bokfører.', 'Select a VAT code before posting.'),
      );
      ehfTaxSelect.focus();
      return;
    }
    setActionBusy(true);
    const rawAmount = normalizeNorwegianDecimal(el<HTMLInputElement>('#book-amount').value, {
      decimals: 2,
    });
    const asSupplierInvoice = el<HTMLSelectElement>('#book-mode').value === 'supplier_invoice';
    const isForeignAp = asSupplierInvoice && selectedEhf.currency !== 'NOK';
    const rawRate = isForeignAp
      ? normalizeNorwegianDecimal(el<HTMLInputElement>('#book-exchange-rate').value, {
          decimals: 6,
          allowThousandsDot: false,
        })
      : '';
    const rawRateDate = isForeignAp
      ? el<HTMLInputElement>('#book-exchange-rate-date').value || null
      : null;
    const projectId = getSelectedProjectId?.() ?? null;
    const extraMailIds = getExtraMailIds?.() ?? [];
    const ehfBookPayload = {
      type_code: target.type_code,
      account_number: target.account_number,
      occurred_on: el<HTMLInputElement>('#book-date').value || null,
      gross_amount: rawAmount || null,
      tax_code: ehfTaxSelect.value || null,
      payment_method: el<HTMLSelectElement>('#book-method').value as 'bank' | 'kontant',
      description: el<HTMLInputElement>('#book-desc').value.trim() || null,
      create_supplier: asSupplierInvoice ? true : el<HTMLInputElement>('#book-supplier').checked,
      ...(projectId !== null ? { project_id: projectId } : {}),
      ...(extraMailIds.length > 0 ? { extra_mail_ids: extraMailIds } : {}),
      as_supplier_invoice: asSupplierInvoice,
      due_date: asSupplierInvoice ? el<HTMLInputElement>('#book-due-date').value || null : null,
      payment_reference: asSupplierInvoice
        ? el<HTMLInputElement>('#book-kid').value.trim() || null
        : null,
      exchange_rate: rawRate || null,
      exchange_rate_date: rawRateDate,
    };
    void postWithDuplicateConfirm((allowDuplicate) =>
      bookIncomingEhf(getCompany().id, ehfId, {
        ...ehfBookPayload,
        ...(allowDuplicate ? { allow_duplicate: true } : {}),
      }),
    )
      .then(async (outcome) => {
        if (outcome.status === 'cancelled') return;
        const updated = outcome.value;
        if (target.account_number !== null) {
          rememberRecentDirectAccount(getCompany().id, target.account_number);
        }
        if (getSelectedEhf()?.id === ehfId) {
          drawEhfDetail(updated);
        }
        await refreshSafely(refreshList);
      })
      .catch((error: unknown) => {
        if (getSelectedEhf()?.id !== ehfId) return;
        setStatus(
          detailStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke bokført e-fakturaen.', 'Could not post the e-invoice.'),
        );
      })
      .finally(() => {
        setActionBusy(false);
      });
  });

  bookPayNowBtn.addEventListener('click', () => {
    if (actionInFlight) return;
    const doc = getSelectedEhf();
    if (doc === null || !canPayViaPsd2()) return;
    const ehfId = doc.id;
    clearAllEhfStatuses();
    const rawAmount = normalizeNorwegianDecimal(el<HTMLInputElement>('#book-amount').value, {
      decimals: 2,
    });
    const occurredOn = el<HTMLInputElement>('#book-date').value;
    const desc = el<HTMLInputElement>('#book-desc').value.trim();
    const isForeign = doc.currency !== 'NOK';
    const target = resolveEhfBookingTarget();
    if (target === null) return;
    if (!ehfTaxSelect.value) {
      setStatus(
        detailStatus,
        t('Velg mva-kode før du bokfører.', 'Select a VAT code before posting.'),
      );
      ehfTaxSelect.focus();
      return;
    }
    const amountOre = !isForeign ? parseDecimalToOreBigInt(rawAmount) : null;
    if (!occurredOn || !desc || (!isForeign && (amountOre === null || amountOre <= 0n))) {
      setStatus(
        detailStatus,
        t(
          'Oppgi dato, beløp og beskrivelse før du godkjenner og betaler.',
          'Enter date, amount, and description before approving and paying.',
        ),
      );
      return;
    }

    const payCurrency = doc.currency.toUpperCase();
    const prepaidInfo = describePrepaidInvoice({
      gross_amount: doc.gross_amount,
      prepaid_amount: doc.prepaid_amount,
      payable_amount: doc.payable_amount,
      currency: doc.currency,
      isCreditNote: doc.document_type === 'kreditnota',
    });
    if (prepaidInfo.isFullyPrepaid) {
      setStatus(
        detailStatus,
        t(
          'Fakturaen er allerede fullt forhåndsbetalt og trenger ikke betales i banken.',
          'This invoice is already fully prepaid and does not need to be paid in the bank.',
        ),
      );
      return;
    }
    const payAmount = prepaidInfo.hasPrepaid
      ? prepaidInfo.payableAmount.replace(/^-/, '')
      : isForeign
        ? doc.gross_amount.replace(/^-/, '')
        : rawAmount;
    const readiness = getPsd2Readiness();
    const feeEst = estimatePsd2TargetFee(
      {
        kind: 'supplier_invoices',
        companyId: getCompany().id,
        invoices: [
          {
            id: 0,
            invoice_number: doc.invoice_number,
            supplier_name: doc.seller_name,
            amount: payAmount,
            currency: payCurrency,
            due_date: el<HTMLInputElement>('#book-due-date').value || doc.due_date || occurredOn,
            payment_reference:
              el<HTMLInputElement>('#book-kid').value.trim() || doc.payment_reference,
            supplier_bank_account: doc.seller_bank_account,
            country: payCurrency === 'NOK' ? 'NO' : null,
          },
        ],
      },
      readiness.feeStatus,
    );

    setActionBusy(true);
    void (async () => {
      try {
        const confirmed = await confirmPsd2PaymentEntry({
          amountDisplay: formatMoneyWithCurrency(payAmount, payCurrency),
          feeExclVat: feeEst.totalExclVat,
          feeExclVatOre: feeEst.totalExclVatOre,
          readiness,
        });
        if (!confirmed || getSelectedEhf()?.id !== ehfId) return;

        bookPayNowBtn.textContent = t('Bokfører …', 'Posting …');
        const isForeignAp = doc.currency !== 'NOK';
        const rawRate = isForeignAp
          ? normalizeNorwegianDecimal(el<HTMLInputElement>('#book-exchange-rate').value, {
              decimals: 6,
              allowThousandsDot: false,
            })
          : '';
        const rawRateDate = isForeignAp
          ? el<HTMLInputElement>('#book-exchange-rate-date').value || null
          : null;
        const companyId = getCompany().id;
        const projectId = getSelectedProjectId?.() ?? null;
        const extraMailIds = getExtraMailIds?.() ?? [];
        const ehfPayNowPayload = {
          type_code: target.type_code,
          account_number: target.account_number,
          occurred_on: occurredOn,
          gross_amount: rawAmount || null,
          tax_code: ehfTaxSelect.value || null,
          payment_method: el<HTMLSelectElement>('#book-method').value as 'bank' | 'kontant',
          description: desc,
          create_supplier: true,
          ...(projectId !== null ? { project_id: projectId } : {}),
          ...(extraMailIds.length > 0 ? { extra_mail_ids: extraMailIds } : {}),
          as_supplier_invoice: true,
          due_date: el<HTMLInputElement>('#book-due-date').value || null,
          payment_reference: el<HTMLInputElement>('#book-kid').value.trim() || null,
          exchange_rate: rawRate || null,
          exchange_rate_date: rawRateDate,
        };
        const outcome = await postWithDuplicateConfirm((allowDuplicate) =>
          bookIncomingEhf(companyId, ehfId, {
            ...ehfPayNowPayload,
            ...(allowDuplicate ? { allow_duplicate: true } : {}),
          }),
        );
        if (outcome.status === 'cancelled') return;
        const updated = outcome.value;
        if (target.account_number !== null) {
          rememberRecentDirectAccount(companyId, target.account_number);
        }
        if (getSelectedEhf()?.id === ehfId) {
          drawEhfDetail(updated);
        }
        await refreshSafely(refreshList);

        if (updated.supplier_invoice_id !== null && getSelectedEhf()?.id === ehfId) {
          let summary: Psd2SupplierInvoiceSummary;
          try {
            const supplierInv = await getSupplierInvoice(companyId, updated.supplier_invoice_id);
            summary = supplierInvoiceToPsd2Summary(supplierInv);
          } catch {
            summary = {
              id: updated.supplier_invoice_id,
              invoice_number: updated.invoice_number,
              supplier_name: updated.seller_name,
              amount: payAmount,
              currency: payCurrency,
              due_date: updated.due_date ?? occurredOn,
              payment_reference: updated.payment_reference,
              supplier_bank_account: updated.seller_bank_account,
              country: payCurrency === 'NOK' ? 'NO' : null,
            };
          }
          if (getSelectedEhf()?.id !== ehfId) return;
          openPsd2PayDialog(
            {
              kind: 'supplier_invoices',
              companyId,
              invoices: [summary],
            },
            readiness,
            { skipEntryGate: true },
          );
        }
      } catch (error: unknown) {
        if (getSelectedEhf()?.id !== ehfId) return;
        setStatus(
          detailStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke bokført e-fakturaen.', 'Could not post the e-invoice.'),
        );
      } finally {
        setActionBusy(false);
        bookPayNowBtn.textContent = t('Godkjenn og betal nå', 'Approve and pay now');
      }
    })();
  });

  wireBookedSupplierInvoicePayButton({
    button: el<HTMLButtonElement>('#detail-pay-psd2-btn'),
    statusEl: detailBookedStatus,
    getCompanyId: () => getCompany().id,
    getTarget: getSelectedEhf,
    canPayViaPsd2,
    getPsd2Readiness,
  });

  dismissBtn.addEventListener('click', () => {
    if (actionInFlight) return;
    const selectedEhf = getSelectedEhf();
    if (selectedEhf === null) return;
    const ehfId = selectedEhf.id;
    setActionBusy(true);
    clearAllEhfStatuses();
    void dismissIncomingEhf(getCompany().id, ehfId)
      .then(async (updated) => {
        if (getSelectedEhf()?.id === ehfId) {
          drawEhfDetail(updated);
        }
        await refreshSafely(refreshList);
      })
      .catch((error: unknown) => {
        if (getSelectedEhf()?.id !== ehfId) return;
        setStatus(
          detailStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke avvist e-fakturaen.', 'Could not dismiss the e-invoice.'),
        );
      })
      .finally(() => {
        setActionBusy(false);
      });
  });

  reopenBtn.addEventListener('click', () => {
    if (actionInFlight) return;
    const selectedEhf = getSelectedEhf();
    if (selectedEhf === null) return;
    const ehfId = selectedEhf.id;
    setActionBusy(true);
    clearAllEhfStatuses();
    void reopenIncomingEhf(getCompany().id, ehfId)
      .then(async (updated) => {
        if (getSelectedEhf()?.id === ehfId) {
          drawEhfDetail(updated);
        }
        await refreshSafely(refreshList);
      })
      .catch((error: unknown) => {
        if (getSelectedEhf()?.id !== ehfId) return;
        setStatus(
          detailReopenStatus,
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke åpnet e-fakturaen på nytt.', 'Could not reopen the e-invoice.'),
        );
      })
      .finally(() => {
        setActionBusy(false);
      });
  });
}

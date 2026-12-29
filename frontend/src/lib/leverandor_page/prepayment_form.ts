/**
 * Supplier prepayment creation form and PSD2 batch-selection bar controllers
 * extracted from `src/pages/leverandorfaktura.astro` for modularity.
 */

import { ApiError, createSupplierPrepayment } from '../api';
import type { SupplierInvoiceFx } from '../api_valuta_oppgjor';
import { refreshAfterWrite } from '../async_guards';
import { clearStatus, el, setStatus, show } from '../dom';
import { kroner, osloToday } from '../format';
import { t } from '../i18n';
import { canPaySupplierInvoice, parsePositiveDecimalAmount } from '../leverandorfaktura';
import { sumDecimalStrings } from '../meldinger';
import {
  formatMoneyWithCurrency,
  openPsd2PayDialog,
  type Psd2PaymentReadiness,
  type Psd2SupplierInvoiceSummary,
} from '../psd2_pay_flow';

export function toPsd2InvoiceSummary(invoice: SupplierInvoiceFx): Psd2SupplierInvoiceSummary {
  return {
    id: invoice.id,
    invoice_number: invoice.invoice_number,
    supplier_name: invoice.supplier_name,
    amount: invoice.outstanding,
    currency: invoice.currency,
    due_date: invoice.due_date,
    payment_reference: invoice.payment_reference,
    supplier_bank_account: invoice.supplier_bank_account,
  };
}

export interface Psd2SelectionControllerDeps {
  getCompanyId: () => number;
  canPayViaPsd2: () => boolean;
  getReadiness: () => Psd2PaymentReadiness;
  getVisibleInvoices: () => readonly SupplierInvoiceFx[];
  selectedIds: Set<number>;
}

export interface Psd2SelectionController {
  updateBar: () => void;
  bindButtons: () => void;
}

export function createPsd2SelectionController(
  deps: Psd2SelectionControllerDeps,
): Psd2SelectionController {
  const clearSelection = (): void => {
    deps.selectedIds.clear();
    for (const cb of document.querySelectorAll<HTMLInputElement>('.inv-select-cb')) {
      cb.checked = false;
    }
    updateBar();
  };

  const updateBar = (): void => {
    const bar = el('#psd2-selection-bar');
    const summary = el('#psd2-selection-summary');
    if (!deps.canPayViaPsd2()) {
      show(bar, false);
      return;
    }
    const chosen = deps
      .getVisibleInvoices()
      .filter(
        (inv) =>
          deps.selectedIds.has(inv.id) && canPaySupplierInvoice(inv) && !inv.is_credit_note,
      );
    if (chosen.length === 0) {
      show(bar, false);
      return;
    }
    const currencies = new Set(chosen.map((inv) => (inv.currency || 'NOK').trim().toUpperCase()));
    const countLabel =
      chosen.length === 1
        ? t('1 faktura valgt', '1 invoice selected')
        : t(`${chosen.length} fakturaer valgt`, `${chosen.length} invoices selected`);
    if (currencies.size === 1) {
      const ccy = [...currencies][0];
      const total = sumDecimalStrings(chosen.map((inv) => inv.outstanding));
      summary.textContent = t(
        `${countLabel} · Totalt ${formatMoneyWithCurrency(total, ccy)}`,
        `${countLabel} · Total ${formatMoneyWithCurrency(total, ccy)}`,
      );
    } else {
      summary.textContent = t(
        `${countLabel} (flere valutaer)`,
        `${countLabel} (multiple currencies)`,
      );
    }
    show(bar, true);
  };

  const bindButtons = (): void => {
    el<HTMLButtonElement>('#psd2-pay-selected-btn').addEventListener('click', () => {
      if (!deps.canPayViaPsd2()) return;
      const chosen = deps
        .getVisibleInvoices()
        .filter(
          (inv) =>
            deps.selectedIds.has(inv.id) && canPaySupplierInvoice(inv) && !inv.is_credit_note,
        );
      if (chosen.length === 0) return;
      openPsd2PayDialog(
        {
          kind: 'supplier_invoices',
          companyId: deps.getCompanyId(),
          invoices: chosen.map(toPsd2InvoiceSummary),
          onInitiated: clearSelection,
        },
        deps.getReadiness(),
      );
    });
    el<HTMLButtonElement>('#psd2-clear-selected-btn').addEventListener('click', clearSelection);
  };

  return { updateBar, bindButtons };
}

export interface PrepaymentFormDeps {
  getCompanyId: () => number;
  mayWrite: () => boolean;
  prepPartySelect: HTMLSelectElement;
  prepFormStatus: HTMLParagraphElement;
  refreshList: (throwOnError?: boolean) => Promise<void>;
}

export function bindSupplierPrepaymentForm(deps: PrepaymentFormDeps): void {
  const prepForm = el<HTMLFormElement>('#prepayment-form');
  const prepSubmit = el<HTMLButtonElement>('#prep-submit-btn');
  let prepInFlight = false;

  prepForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (prepInFlight || !deps.mayWrite()) return;
    clearStatus(deps.prepFormStatus);
    const partyRaw = deps.prepPartySelect.value;
    const paymentDate = el<HTMLInputElement>('#prep-date').value;
    const rawAmount = parsePositiveDecimalAmount(el<HTMLInputElement>('#prep-amount').value, {
      decimals: 2,
    });
    if (!partyRaw || !paymentDate || rawAmount === null) {
      setStatus(
        deps.prepFormStatus,
        t(
          'Velg leverandør og oppgi betalingsdato og et gyldig beløp over 0.',
          'Select a supplier and enter a payment date and a valid amount greater than 0.',
        ),
      );
      return;
    }
    prepInFlight = true;
    prepSubmit.disabled = true;
    void createSupplierPrepayment(deps.getCompanyId(), {
      party_id: Number(partyRaw),
      payment_date: paymentDate,
      amount: rawAmount,
      prepayment_account_code: el<HTMLSelectElement>('#prep-account').value as '1480' | '1570',
      payment_account_code: el<HTMLInputElement>('#prep-bank').value.trim() || '1920',
      reference: el<HTMLInputElement>('#prep-ref').value.trim() || null,
      description: el<HTMLInputElement>('#prep-desc').value.trim() || null,
    })
      .then((created) => {
        prepForm.reset();
        el<HTMLInputElement>('#prep-date').value = osloToday();
        el<HTMLInputElement>('#prep-bank').value = '1920';
        return refreshAfterWrite(
          () => deps.refreshList(true),
          deps.prepFormStatus,
          t(
            `Registrerte forskuddsbetaling på ${kroner(created.amount)} til ${created.supplier_name} (bilag ${created.voucher_no}).`,
            `Recorded prepayment of ${kroner(created.amount)} to ${created.supplier_name} (voucher ${created.voucher_no}).`,
          ),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          deps.prepFormStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke registrert forskuddsbetalingen.', 'Could not record the prepayment.'),
        );
      })
      .finally(() => {
        prepInFlight = false;
        prepSubmit.disabled = false;
      });
  });
}

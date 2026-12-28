/**
 * Supplier credit-note offset (`Avregning` on 2400) panel and application history
 * controller for `/leverandorfaktura/`.
 */

import {
  ApiError,
  applySupplierCreditNote,
  reverseSupplierCreditNoteApplication,
} from '../api';
import type { SupplierInvoiceFx } from '../api_valuta_oppgjor';
import { clearStatus, setStatus } from '../dom';
import { isoDate, kroner, osloToday } from '../format';
import { t } from '../i18n';
import {
  canOffsetCreditNote,
  formatCurrencyAmount,
  matchingOpenInvoicesForCreditNote,
  minDecimalAmount,
} from '../leverandorfaktura';
import { normalizeNorwegianDecimal } from '../number_parse';

function elNode<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className !== undefined) el.className = className;
  return el;
}

export interface CreditNoteApplicationsDeps {
  companyId: number;
  invoice: SupplierInvoiceFx;
  mayWrite: boolean;
  listStatus: HTMLElement;
  refreshList: () => Promise<void>;
}

/** Render existing credit-note offset applications with inline «Reverser avregning». */
export function renderCreditNoteApplications(deps: CreditNoteApplicationsDeps): HTMLElement | null {
  const apps = deps.invoice.credit_note_applications ?? [];
  if (apps.length === 0) return null;

  const list = elNode('ul', undefined, 'prep-apps');
  for (const app of apps) {
    const li = elNode('li', undefined, 'prep-app-row');
    const isForeign = app.currency.toUpperCase() !== 'NOK';
    const amountText = isForeign ? formatCurrencyAmount(app.applied_amount, app.currency) : kroner(app.applied_amount);
    const statusSuffix = app.reversed_by_voucher_no
      ? t(
          ` (reversert, bilag ${app.reversed_by_voucher_no})`,
          ` (reversed, voucher ${app.reversed_by_voucher_no})`,
        )
      : '';
    const lineText = deps.invoice.is_credit_note
      ? t(
          `Avregnet ${isoDate(app.applied_date)} mot faktura nr. ${app.supplier_invoice_number}: ${amountText} (bilag ${app.voucher_no})${statusSuffix}`,
          `Offset ${isoDate(app.applied_date)} against invoice no. ${app.supplier_invoice_number}: ${amountText} (voucher ${app.voucher_no})${statusSuffix}`,
        )
      : t(
          `Avregnet ${isoDate(app.applied_date)} med kreditnota nr. ${app.credit_note_number}: ${amountText} (bilag ${app.voucher_no})${statusSuffix}`,
          `Offset ${isoDate(app.applied_date)} with credit note no. ${app.credit_note_number}: ${amountText} (voucher ${app.voucher_no})${statusSuffix}`,
        );

    li.append(elNode('span', lineText, app.reversed_by_voucher_no ? 'muted' : undefined));

    if (deps.mayWrite && app.reversed_by_voucher_id === null) {
      const revBtn = elNode(
        'button',
        t('Reverser avregning', 'Reverse offset'),
        'btn btn-ghost btn-small',
      );
      revBtn.type = 'button';

      const revForm = elNode('form', undefined, 'pay-form');
      revForm.noValidate = true;
      revForm.hidden = true;

      const reasonField = elNode('label', undefined, 'field');
      const reasonInput = elNode('input');
      reasonInput.type = 'text';
      reasonInput.minLength = 5;
      reasonInput.maxLength = 4000;
      reasonInput.placeholder = t(
        'Begrunnelse for reversering (minst 5 tegn)',
        'Reason for reversal (at least 5 characters)',
      );
      reasonField.append(elNode('span', t('Begrunnelse', 'Reason')), reasonInput);

      const confirmBtn = elNode(
        'button',
        t('Bekreft reversering', 'Confirm reversal'),
        'btn btn-primary btn-small',
      );
      confirmBtn.type = 'submit';
      const cancelBtn = elNode('button', t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small');
      cancelBtn.type = 'button';
      const revStatus = elNode('p', undefined, 'status');
      revStatus.hidden = true;

      revForm.append(reasonField, confirmBtn, cancelBtn, revStatus);

      revBtn.addEventListener('click', () => {
        revForm.hidden = !revForm.hidden;
        if (!revForm.hidden) reasonInput.focus();
      });
      cancelBtn.addEventListener('click', () => {
        revForm.hidden = true;
        clearStatus(revStatus);
      });
      revForm.addEventListener('submit', (event) => {
        event.preventDefault();
        const reason = reasonInput.value.trim();
        if (reason.length < 5) {
          setStatus(
            revStatus,
            t('Begrunnelsen må være minst 5 tegn.', 'Reason must be at least 5 characters.'),
          );
          reasonInput.focus();
          return;
        }
        confirmBtn.disabled = true;
        clearStatus(revStatus);
        clearStatus(deps.listStatus);
        void reverseSupplierCreditNoteApplication(deps.companyId, app.id, reason)
          .then(async () => {
            setStatus(
              deps.listStatus,
              t(
                `Avregningen mot faktura nr. ${app.supplier_invoice_number} er reversert.`,
                `Offset against invoice no. ${app.supplier_invoice_number} has been reversed.`,
              ),
              'ok',
            );
            await deps.refreshList();
          })
          .catch((error: unknown) => {
            confirmBtn.disabled = false;
            setStatus(
              revStatus,
              error instanceof ApiError
                ? error.message
                : t(
                    'Vi fikk ikke reversert kreditnotaavregningen.',
                    'Could not reverse the credit note offset.',
                  ),
            );
          });
      });

      li.append(revBtn, revForm);
    }
    list.append(li);
  }
  return list;
}

export interface CreditNoteOffsetDeps {
  companyId: number;
  creditNote: SupplierInvoiceFx;
  openInvoices: readonly SupplierInvoiceFx[];
  listStatus: HTMLElement;
  refreshList: () => Promise<void>;
}

/** Build «Avregn mot faktura» button + inline panel for open supplier credit notes. */
export function createCreditNoteOffsetControl(
  deps: CreditNoteOffsetDeps,
): { button: HTMLButtonElement; form: HTMLFormElement } | null {
  const { creditNote, openInvoices } = deps;
  if (!canOffsetCreditNote(creditNote)) return null;

  const matchingInvoices = matchingOpenInvoicesForCreditNote(creditNote, openInvoices);
  const ccy = creditNote.currency.toUpperCase();
  const isForeign = ccy !== 'NOK';

  const button = elNode(
    'button',
    t('Avregn mot faktura', 'Offset against invoice'),
    'btn btn-soft btn-small',
  );
  button.type = 'button';

  const form = elNode('form', undefined, 'pay-form');
  form.noValidate = true;
  form.hidden = true;

  const invField = elNode('label', undefined, 'field');
  const invSelect = elNode('select');
  if (matchingInvoices.length === 0) {
    const emptyOpt = elNode(
      'option',
      t(
        `Ingen åpne ubetalte fakturaer fra samme leverandør (${ccy})`,
        `No open unpaid invoices from the same supplier (${ccy})`,
      ),
    );
    emptyOpt.value = '';
    invSelect.append(emptyOpt);
  } else {
    for (const inv of matchingInvoices) {
      const remLabel = isForeign ? formatCurrencyAmount(inv.outstanding, ccy) : kroner(inv.outstanding);
      const opt = elNode(
        'option',
        t(
          `Faktura nr. ${inv.invoice_number} · forfall ${isoDate(inv.due_date)} (gjenstår ${remLabel})`,
          `Invoice no. ${inv.invoice_number} · due ${isoDate(inv.due_date)} (remaining ${remLabel})`,
        ),
      );
      opt.value = String(inv.id);
      invSelect.append(opt);
    }
  }
  invField.append(
    elNode('span', t('Leverandørfaktura (samme leverandør)', 'Supplier invoice (same supplier)')),
    invSelect,
  );

  const dateField = elNode('label', undefined, 'field');
  const dateInput = elNode('input');
  dateInput.type = 'date';
  dateInput.value = osloToday();
  dateInput.required = true;
  dateField.append(elNode('span', t('Avregningsdato', 'Offset date')), dateInput);

  const amountField = elNode('label', undefined, 'field');
  const amountInput = elNode('input');
  amountInput.type = 'text';
  amountInput.inputMode = 'decimal';
  const firstInv = matchingInvoices[0];
  const initialAmt = firstInv
    ? minDecimalAmount(creditNote.outstanding, firstInv.outstanding)
    : creditNote.outstanding;
  amountInput.value = initialAmt.replace('.', ',');
  amountInput.required = true;
  amountField.append(elNode('span', t(`Beløp (${ccy})`, `Amount (${ccy})`)), amountInput);

  invSelect.addEventListener('change', () => {
    const picked = matchingInvoices.find((i) => String(i.id) === invSelect.value);
    if (picked) {
      amountInput.value = minDecimalAmount(creditNote.outstanding, picked.outstanding).replace(
        '.',
        ',',
      );
    }
  });

  const submitBtn = elNode('button', t('Bokfør avregning', 'Post offset'), 'btn btn-primary btn-small');
  submitBtn.type = 'submit';
  submitBtn.disabled = matchingInvoices.length === 0;
  const offsetStatus = elNode('p', undefined, 'status');
  offsetStatus.hidden = true;

  form.append(invField, dateField, amountField, submitBtn, offsetStatus);

  button.addEventListener('click', () => {
    form.hidden = !form.hidden;
    if (!form.hidden && matchingInvoices.length > 0) invSelect.focus();
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const cleaned = normalizeNorwegianDecimal(amountInput.value, { decimals: 2 });
    if (!invSelect.value || !dateInput.value || !cleaned) {
      setStatus(
        offsetStatus,
        t(
          'Velg faktura og oppgi både dato og beløp.',
          'Select an invoice and enter both date and amount.',
        ),
      );
      return;
    }
    submitBtn.disabled = true;
    clearStatus(offsetStatus);
    clearStatus(deps.listStatus);
    void applySupplierCreditNote(deps.companyId, creditNote.id, {
      supplier_invoice_id: Number(invSelect.value),
      applied_amount: cleaned,
      applied_date: dateInput.value,
    })
      .then(async (res) => {
        setStatus(
          deps.listStatus,
          t(
            `Kreditnota nr. ${creditNote.invoice_number} er avregnet mot faktura nr. ${res.application.supplier_invoice_number} (bilag ${res.application.voucher_no}).`,
            `Credit note no. ${creditNote.invoice_number} offset against invoice no. ${res.application.supplier_invoice_number} (voucher ${res.application.voucher_no}).`,
          ),
          'ok',
        );
        await deps.refreshList();
      })
      .catch((error: unknown) => {
        submitBtn.disabled = false;
        setStatus(
          offsetStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke avregnet kreditnotaen mot fakturaen.',
                'Could not offset the credit note against the invoice.',
              ),
        );
      });
  });

  return { button, form };
}

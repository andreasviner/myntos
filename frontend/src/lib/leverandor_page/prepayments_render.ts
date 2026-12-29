/**
 * Prepayment card renderer extracted from `/leverandorfaktura/` to keep the
 * page script compact and modular.
 *
 * Irreversible prepayment and offset reversals use inline reason forms (never
 * `window.prompt`) with explicit in-flight guards and live `mayWrite()` checks.
 */

import { isZeroDecimal } from '../amount';
import {
  ApiError,
  applySupplierPrepayment,
  reverseSupplierPrepayment,
  reverseSupplierPrepaymentApplication,
  type SupplierPrepayment,
} from '../api';
import type { SupplierInvoiceFx } from '../api_valuta_oppgjor';
import { refreshAfterWrite } from '../async_guards';
import { clearStatus, createNode as node, setStatus } from '../dom';
import { formatDecimalInput, isoDate, kroner, osloToday } from '../format';
import { t, translateText } from '../i18n';
import {
  canApplyPrepayment,
  canReversePrepayment,
  matchingOpenInvoicesForPrepayment,
  minDecimalAmount,
  parsePositiveDecimalAmount,
  prepaymentStatusLabel,
  prepaymentStatusTone,
} from '../leverandorfaktura';

export interface PrepaymentCardDeps {
  companyId: number;
  mayWrite: () => boolean;
  openInvoices: readonly SupplierInvoiceFx[];
  prepListStatus: HTMLElement;
  refreshList: (throwOnError?: boolean) => Promise<void>;
}

function createInlineReversalControl(options: {
  buttonLabel: string;
  mayWrite: () => boolean;
  isCardBusy: () => boolean;
  setCardBusy: (busy: boolean) => void;
  onSubmit: (reason: string) => Promise<void>;
  fallbackError: string;
}): { button: HTMLButtonElement; form: HTMLFormElement } {
  const button = node('button', options.buttonLabel, 'btn btn-ghost btn-small');
  button.type = 'button';

  const form = node('form', undefined, 'pay-form');
  form.noValidate = true;
  form.hidden = true;

  const reasonField = node('label', undefined, 'field');
  const reasonInput = node('input');
  reasonInput.type = 'text';
  reasonInput.minLength = 5;
  reasonInput.maxLength = 4000;
  reasonInput.placeholder = t(
    'Begrunnelse for reversering (minst 5 tegn)',
    'Reason for reversal (at least 5 characters)',
  );
  reasonField.append(node('span', t('Begrunnelse', 'Reason')), reasonInput);

  const confirmBtn = node(
    'button',
    t('Bekreft reversering', 'Confirm reversal'),
    'btn btn-primary btn-small',
  );
  confirmBtn.type = 'submit';
  const cancelBtn = node('button', t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small');
  cancelBtn.type = 'button';
  const revStatus = node('p', undefined, 'status');
  revStatus.hidden = true;

  form.append(reasonField, confirmBtn, cancelBtn, revStatus);

  button.addEventListener('click', () => {
    if (options.isCardBusy()) return;
    form.hidden = !form.hidden;
    if (!form.hidden) reasonInput.focus();
  });
  cancelBtn.addEventListener('click', () => {
    form.hidden = true;
    clearStatus(revStatus);
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (options.isCardBusy() || !options.mayWrite()) return;
    const reason = reasonInput.value.trim();
    if (reason.length < 5) {
      setStatus(
        revStatus,
        t('Begrunnelsen må være minst 5 tegn.', 'Reason must be at least 5 characters.'),
      );
      reasonInput.focus();
      return;
    }
    options.setCardBusy(true);
    confirmBtn.disabled = true;
    clearStatus(revStatus);
    void options
      .onSubmit(reason)
      .then(() => {
        form.hidden = true;
      })
      .catch((error: unknown) => {
        options.setCardBusy(false);
        confirmBtn.disabled = false;
        setStatus(revStatus, error instanceof ApiError ? error.message : options.fallbackError);
      });
  });

  return { button, form };
}

export function renderPrepaymentCard(
  prep: SupplierPrepayment,
  deps: PrepaymentCardDeps,
): HTMLElement {
  const card = node('article', undefined, 'inv-card');
  let cardMutationInFlight = false;
  const actionButtons: HTMLButtonElement[] = [];
  const setCardBusy = (busy: boolean): void => {
    cardMutationInFlight = busy;
    for (const btn of actionButtons) btn.disabled = busy;
  };

  const top = node('div', undefined, 'inv-top');
  const left = node('div');
  const titleRow = node('div', undefined, 'inv-title-row');
  const title = node('span', undefined, 'inv-title');
  const supplierSpan = node('span', prep.supplier_name);
  supplierSpan.setAttribute('data-no-translate', '');
  title.append(
    supplierSpan,
    t(` · konto ${prep.prepayment_account_code}`, ` · account ${prep.prepayment_account_code}`),
  );
  const badge = node('span', translateText(prepaymentStatusLabel(prep.status)), 'badge');
  badge.dataset.tone = prepaymentStatusTone(prep.status);
  titleRow.append(title, badge);

  const metaParts = [
    t(`Betalt ${isoDate(prep.payment_date)}`, `Paid ${isoDate(prep.payment_date)}`),
    t(`Fra konto ${prep.payment_account_code}`, `From account ${prep.payment_account_code}`),
    t(`Bilag ${prep.voucher_no}`, `Voucher ${prep.voucher_no}`),
  ];
  if (prep.reference) metaParts.push(`Ref. ${prep.reference}`);
  if (prep.description) metaParts.push(prep.description);
  if (prep.reversed_by_voucher_no) {
    metaParts.push(
      t(
        `Reversert med bilag ${prep.reversed_by_voucher_no}`,
        `Reversed by voucher ${prep.reversed_by_voucher_no}`,
      ),
    );
  }
  left.append(titleRow, node('p', metaParts.join(' · '), 'inv-meta'));

  const right = node('div', undefined, 'inv-amounts');
  const mainLabel =
    prep.status === 'reversert'
      ? t('Reversert', 'Reversed')
      : prep.status === 'avregnet'
        ? t(`Avregnet ${kroner(prep.amount)}`, `Offset ${kroner(prep.amount)}`)
        : t(
            `Gjenstår ${kroner(prep.remaining_amount)}`,
            `Remaining ${kroner(prep.remaining_amount)}`,
          );
  const prepSubParts = [t(`Forskudd ${kroner(prep.amount)}`, `Prepayment ${kroner(prep.amount)}`)];
  if (!isZeroDecimal(prep.applied_amount)) {
    prepSubParts.push(
      t(`Avregnet ${kroner(prep.applied_amount)}`, `Offset ${kroner(prep.applied_amount)}`),
    );
  }
  right.append(
    node('div', mainLabel, 'inv-outstanding'),
    node('div', prepSubParts.join(' · '), 'inv-sub-amount'),
  );
  top.append(left, right);
  card.append(top);

  if (prep.applications.length > 0) {
    const appList = node('ul', undefined, 'prep-apps');
    for (const app of prep.applications) {
      const li = node('li', undefined, 'prep-app-row');
      const statusSuffix = app.reversed_by_voucher_no
        ? t(
            ` (reversert, bilag ${app.reversed_by_voucher_no})`,
            ` (reversed, voucher ${app.reversed_by_voucher_no})`,
          )
        : '';
      li.append(
        node(
          'span',
          t(
            `Avregnet ${isoDate(app.applied_date)} mot faktura nr. ${app.supplier_invoice_number}: ${kroner(app.applied_amount)} (bilag ${app.voucher_no})${statusSuffix}`,
            `Offset ${isoDate(app.applied_date)} against invoice no. ${app.supplier_invoice_number}: ${kroner(app.applied_amount)} (voucher ${app.voucher_no})${statusSuffix}`,
          ),
          app.reversed_by_voucher_no ? 'muted' : undefined,
        ),
      );
      if (deps.mayWrite() && app.reversed_by_voucher_id === null) {
        const revApp = createInlineReversalControl({
          buttonLabel: t('Reverser avregning', 'Reverse offset'),
          mayWrite: deps.mayWrite,
          isCardBusy: () => cardMutationInFlight,
          setCardBusy,
          fallbackError: t(
            'Vi fikk ikke reversert forskuddsavregningen.',
            'Could not reverse the prepayment offset.',
          ),
          onSubmit: async (reason) => {
            clearStatus(deps.prepListStatus);
            await reverseSupplierPrepaymentApplication(deps.companyId, prep.id, app.id, reason);
            await refreshAfterWrite(
              () => deps.refreshList(true),
              deps.prepListStatus,
              t(
                `Avregningen mot faktura nr. ${app.supplier_invoice_number} er reversert.`,
                `Offset against invoice no. ${app.supplier_invoice_number} has been reversed.`,
              ),
            );
          },
        });
        actionButtons.push(revApp.button);
        li.append(revApp.button, revApp.form);
      }
      appList.append(li);
    }
    card.append(appList);
  }

  if (deps.mayWrite()) {
    const actions = node('div', undefined, 'inv-actions');
    let applyForm: HTMLFormElement | null = null;
    let revPrepForm: HTMLFormElement | null = null;

    if (canApplyPrepayment(prep)) {
      const matchingInvoices = matchingOpenInvoicesForPrepayment(prep, deps.openInvoices);
      const applyToggle = node(
        'button',
        t('Avregn mot faktura', 'Offset against invoice'),
        'btn btn-primary btn-small',
      );
      applyToggle.type = 'button';
      actionButtons.push(applyToggle);

      applyForm = node('form', undefined, 'pay-form');
      applyForm.noValidate = true;
      applyForm.hidden = true;

      const invField = node('label', undefined, 'field');
      const invSelect = node('select');
      if (matchingInvoices.length === 0) {
        const emptyOpt = node(
          'option',
          t(
            'Ingen åpne NOK-fakturaer fra samme leverandør',
            'No open NOK invoices from the same supplier',
          ),
        );
        emptyOpt.value = '';
        invSelect.append(emptyOpt);
      } else {
        for (const inv of matchingInvoices) {
          const opt = node(
            'option',
            t(
              `Faktura nr. ${inv.invoice_number} (gjenstår ${kroner(inv.outstanding)})`,
              `Invoice no. ${inv.invoice_number} (remaining ${kroner(inv.outstanding)})`,
            ),
          );
          opt.value = String(inv.id);
          invSelect.append(opt);
        }
      }
      invField.append(
        node('span', t('Leverandørfaktura (samme leverandør)', 'Supplier invoice (same supplier)')),
        invSelect,
      );

      const dateField = node('label', undefined, 'field');
      const dateInput = node('input');
      dateInput.type = 'date';
      dateInput.value = osloToday();
      dateInput.required = true;
      dateField.append(node('span', t('Avregningsdato', 'Offset date')), dateInput);

      const amountField = node('label', undefined, 'field');
      const amountInput = node('input');
      amountInput.type = 'text';
      amountInput.inputMode = 'decimal';
      const firstInv = matchingInvoices[0];
      const suggested = firstInv
        ? minDecimalAmount(prep.remaining_amount, firstInv.outstanding)
        : prep.remaining_amount;
      amountInput.value = formatDecimalInput(suggested, { minFractionDigitsIfNonInteger: 2 });
      amountInput.required = true;
      amountField.append(node('span', t('Beløp (NOK)', 'Amount (NOK)')), amountInput);

      invSelect.addEventListener('change', () => {
        const picked = matchingInvoices.find((i) => String(i.id) === invSelect.value);
        if (picked) {
          amountInput.value = formatDecimalInput(
            minDecimalAmount(prep.remaining_amount, picked.outstanding),
            { minFractionDigitsIfNonInteger: 2 },
          );
        }
      });

      const applySubmit = node(
        'button',
        t('Bokfør avregning', 'Post offset'),
        'btn btn-primary btn-small',
      );
      applySubmit.type = 'submit';
      applySubmit.disabled = matchingInvoices.length === 0;
      const applyStatus = node('p', undefined, 'status');
      applyStatus.hidden = true;

      applyForm.append(invField, dateField, amountField, applySubmit, applyStatus);

      applyToggle.addEventListener('click', () => {
        if (cardMutationInFlight) return;
        if (revPrepForm !== null) revPrepForm.hidden = true;
        if (applyForm !== null) applyForm.hidden = !applyForm.hidden;
      });

      applyForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (cardMutationInFlight || !deps.mayWrite()) return;
        const cleaned = parsePositiveDecimalAmount(amountInput.value, { decimals: 2 });
        if (!invSelect.value || !dateInput.value || cleaned === null) {
          setStatus(
            applyStatus,
            t(
              'Velg faktura og oppgi gyldig dato og beløp over 0.',
              'Select an invoice and enter a valid date and amount greater than 0.',
            ),
          );
          return;
        }
        setCardBusy(true);
        applySubmit.disabled = true;
        clearStatus(applyStatus);
        void applySupplierPrepayment(deps.companyId, prep.id, {
          supplier_invoice_id: Number(invSelect.value),
          amount: cleaned,
          applied_date: dateInput.value,
        })
          .then(() => {
            if (applyForm !== null) applyForm.hidden = true;
            return refreshAfterWrite(
              () => deps.refreshList(true),
              deps.prepListStatus,
              t(
                'Forskuddet er avregnet mot leverandørfakturaen.',
                'Prepayment offset against the supplier invoice.',
              ),
            );
          })
          .catch((error: unknown) => {
            setCardBusy(false);
            applySubmit.disabled = matchingInvoices.length === 0;
            setStatus(
              applyStatus,
              error instanceof ApiError
                ? error.message
                : t(
                    'Vi fikk ikke avregnet forskuddsbetalingen.',
                    'Could not offset the prepayment.',
                  ),
            );
          });
      });

      actions.append(applyToggle);
    }

    if (canReversePrepayment(prep)) {
      const revPrep = createInlineReversalControl({
        buttonLabel: t('Reverser forskudd', 'Reverse prepayment'),
        mayWrite: deps.mayWrite,
        isCardBusy: () => cardMutationInFlight,
        setCardBusy,
        fallbackError: t(
          'Vi fikk ikke reversert forskuddsbetalingen.',
          'Could not reverse the prepayment.',
        ),
        onSubmit: async (reason) => {
          clearStatus(deps.prepListStatus);
          await reverseSupplierPrepayment(deps.companyId, prep.id, reason);
          await refreshAfterWrite(
            () => deps.refreshList(true),
            deps.prepListStatus,
            t(
              `Forskuddsbetalingen til ${prep.supplier_name} er reversert.`,
              `Prepayment to ${prep.supplier_name} has been reversed.`,
            ),
          );
        },
      });
      actionButtons.push(revPrep.button);
      revPrep.button.addEventListener('click', () => {
        if (applyForm !== null) applyForm.hidden = true;
      });
      actions.append(revPrep.button);
      revPrepForm = revPrep.form;
    }

    if (actions.childElementCount > 0) card.append(actions);
    if (applyForm !== null) card.append(applyForm);
    if (revPrepForm !== null) card.append(revPrepForm);
  }

  return card;
}

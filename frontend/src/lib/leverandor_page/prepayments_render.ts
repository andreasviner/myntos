/**
 * Prepayment card renderer extracted from `/leverandorfaktura/` to keep the
 * page script compact and modular.
 */

import {
  ApiError,
  applySupplierPrepayment,
  reverseSupplierPrepayment,
  reverseSupplierPrepaymentApplication,
  type SupplierPrepayment,
} from '../api';
import type { SupplierInvoiceFx } from '../api_valuta_oppgjor';
import { clearStatus, setStatus } from '../dom';
import { isoDate, kroner, osloToday } from '../format';
import { t, translateText } from '../i18n';
import {
  canApplyPrepayment,
  canReversePrepayment,
  matchingOpenInvoicesForPrepayment,
  minDecimalAmount,
  prepaymentStatusLabel,
  prepaymentStatusTone,
} from '../leverandorfaktura';
import { normalizeNorwegianDecimal } from '../number_parse';

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className !== undefined) el.className = className;
  return el;
}

export interface PrepaymentCardDeps {
  companyId: number;
  mayWrite: boolean;
  openInvoices: readonly SupplierInvoiceFx[];
  prepListStatus: HTMLElement;
  refreshList: () => Promise<void>;
}

export function renderPrepaymentCard(
  prep: SupplierPrepayment,
  deps: PrepaymentCardDeps,
): HTMLElement {
  const card = node('article', undefined, 'inv-card');

  const top = node('div', undefined, 'inv-top');
  const left = node('div');
  const titleRow = node('div', undefined, 'inv-title-row');
  const title = node(
    'span',
    t(
      `${prep.supplier_name} · konto ${prep.prepayment_account_code}`,
      `${prep.supplier_name} · account ${prep.prepayment_account_code}`,
    ),
    'inv-title',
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
        : t(`Gjenstår ${kroner(prep.remaining_amount)}`, `Remaining ${kroner(prep.remaining_amount)}`);
  const prepSubParts = [t(`Forskudd ${kroner(prep.amount)}`, `Prepayment ${kroner(prep.amount)}`)];
  if (prep.applied_amount !== '0.00') {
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
      if (deps.mayWrite && app.reversed_by_voucher_id === null) {
        const revAppBtn = node(
          'button',
          t('Reverser avregning', 'Reverse offset'),
          'btn btn-ghost btn-small',
        );
        revAppBtn.type = 'button';
        revAppBtn.addEventListener('click', () => {
          const reason = window.prompt(
            t(
              `Oppgi begrunnelse for å reversere avregningen mot faktura nr. ${app.supplier_invoice_number} (minst 5 tegn):`,
              `Enter a reason for reversing the settlement against invoice no. ${app.supplier_invoice_number} (at least 5 characters):`,
            ),
          );
          if (reason === null) return;
          if (reason.trim().length < 5) {
            setStatus(
              deps.prepListStatus,
              t('Begrunnelsen må være minst 5 tegn.', 'Reason must be at least 5 characters.'),
            );
            return;
          }
          revAppBtn.disabled = true;
          clearStatus(deps.prepListStatus);
          void reverseSupplierPrepaymentApplication(deps.companyId, prep.id, app.id, reason.trim())
            .then(async () => {
              setStatus(
                deps.prepListStatus,
                t(
                  `Avregningen mot faktura nr. ${app.supplier_invoice_number} er reversert.`,
                  `Offset against invoice no. ${app.supplier_invoice_number} has been reversed.`,
                ),
                'ok',
              );
              await deps.refreshList();
            })
            .catch((error: unknown) => {
              revAppBtn.disabled = false;
              setStatus(
                deps.prepListStatus,
                error instanceof ApiError
                  ? error.message
                  : t(
                      'Vi fikk ikke reversert forskuddsavregningen.',
                      'Could not reverse the prepayment offset.',
                    ),
              );
            });
        });
        li.append(revAppBtn);
      }
      appList.append(li);
    }
    card.append(appList);
  }

  if (deps.mayWrite) {
    const actions = node('div', undefined, 'inv-actions');
    let applyForm: HTMLFormElement | null = null;

    if (canApplyPrepayment(prep)) {
      const matchingInvoices = matchingOpenInvoicesForPrepayment(prep, deps.openInvoices);
      const applyToggle = node(
        'button',
        t('Avregn mot faktura', 'Offset against invoice'),
        'btn btn-primary btn-small',
      );
      applyToggle.type = 'button';

      applyForm = node('form', undefined, 'pay-form');
      applyForm.noValidate = true;
      applyForm.hidden = true;

      const invField = node('label', undefined, 'field');
      const invSelect = node('select');
      if (matchingInvoices.length === 0) {
        const emptyOpt = node(
          'option',
          t('Ingen åpne fakturaer fra samme leverandør', 'No open invoices from the same supplier'),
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
      amountInput.value = suggested.replace('.', ',');
      amountInput.required = true;
      amountField.append(node('span', t('Beløp (NOK)', 'Amount (NOK)')), amountInput);

      invSelect.addEventListener('change', () => {
        const picked = matchingInvoices.find((i) => String(i.id) === invSelect.value);
        if (picked) {
          amountInput.value = minDecimalAmount(prep.remaining_amount, picked.outstanding).replace(
            '.',
            ',',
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
        if (applyForm !== null) applyForm.hidden = !applyForm.hidden;
      });

      applyForm.addEventListener('submit', (event) => {
        event.preventDefault();
        const cleaned = normalizeNorwegianDecimal(amountInput.value, { decimals: 2 });
        if (!invSelect.value || !dateInput.value || !cleaned) {
          setStatus(
            applyStatus,
            t(
              'Velg faktura og oppgi både dato og beløp.',
              'Select an invoice and enter both date and amount.',
            ),
          );
          return;
        }
        applySubmit.disabled = true;
        clearStatus(applyStatus);
        void applySupplierPrepayment(deps.companyId, prep.id, {
          supplier_invoice_id: Number(invSelect.value),
          amount: cleaned,
          applied_date: dateInput.value,
        })
          .then(async () => {
            setStatus(
              deps.prepListStatus,
              t(
                'Forskuddet er avregnet mot leverandørfakturaen.',
                'Prepayment offset against the supplier invoice.',
              ),
              'ok',
            );
            await deps.refreshList();
          })
          .catch((error: unknown) => {
            applySubmit.disabled = false;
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
      const revBtn = node('button', t('Reverser forskudd', 'Reverse prepayment'), 'btn btn-ghost btn-small');
      revBtn.type = 'button';
      revBtn.addEventListener('click', () => {
        const reason = window.prompt(
          t(
            `Oppgi begrunnelse for å reversere forskuddsbetalingen til ${prep.supplier_name} (minst 5 tegn):`,
            `Enter a reason for reversing the prepayment to ${prep.supplier_name} (at least 5 characters):`,
          ),
        );
        if (reason === null) return;
        if (reason.trim().length < 5) {
          setStatus(
            deps.prepListStatus,
            t('Begrunnelsen må være minst 5 tegn.', 'Reason must be at least 5 characters.'),
          );
          return;
        }
        revBtn.disabled = true;
        clearStatus(deps.prepListStatus);
        void reverseSupplierPrepayment(deps.companyId, prep.id, reason.trim())
          .then(async () => {
            setStatus(
              deps.prepListStatus,
              t(
                `Forskuddsbetalingen til ${prep.supplier_name} er reversert.`,
                `Prepayment to ${prep.supplier_name} has been reversed.`,
              ),
              'ok',
            );
            await deps.refreshList();
          })
          .catch((error: unknown) => {
            revBtn.disabled = false;
            setStatus(
              deps.prepListStatus,
              error instanceof ApiError
                ? error.message
                : t(
                    'Vi fikk ikke reversert forskuddsbetalingen.',
                    'Could not reverse the prepayment.',
                  ),
            );
          });
      });
      actions.append(revBtn);
    }

    if (actions.childElementCount > 0) card.append(actions);
    if (applyForm !== null) card.append(applyForm);
  }

  return card;
}

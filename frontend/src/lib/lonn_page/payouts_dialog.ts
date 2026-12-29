import { normaliseAmount, parseDecimalToOreBigInt, parseOreBigInt } from '../amount';
import { ApiError, listPayrollRuns, recordCashFlow } from '../api';
import type { ExtendedPayrollRun } from '../api_hr';
import { createRequestSequence } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  buildPayrollPayoutPlan,
  formatAccountNumber,
  formatPeriodLabel,
  formatPeriodLabelEn,
  type PayrollPayoutItemPlan,
} from '../lonn';
import { isIsoDateString } from './form_validation';
import { mayWrite, type LonnPageContext } from './state';

export interface PayoutsDialogController {
  openPayrollPaymentsDialog(run: ExtendedPayrollRun): void;
}

export function createPayoutsDialogController(ctx: LonnPageContext): PayoutsDialogController {
  const closeBtn = el<HTMLButtonElement>('#payout-dialog-close');
  const doneBtn = el<HTMLButtonElement>('#payout-dialog-done');
  const runsRefreshSeq = createRequestSequence();
  let inFlightCount = 0;

  function syncCloseButtons(): void {
    const locked = inFlightCount > 0;
    closeBtn.disabled = locked;
    doneBtn.disabled = locked;
  }

  closeBtn.addEventListener('click', () => {
    if (inFlightCount === 0) ctx.payoutDialog.close();
  });
  doneBtn.addEventListener('click', () => {
    if (inFlightCount === 0) ctx.payoutDialog.close();
  });
  ctx.payoutDialog.addEventListener('click', (event) => {
    if (event.target === ctx.payoutDialog && inFlightCount === 0) ctx.payoutDialog.close();
  });
  ctx.payoutDialog.addEventListener('cancel', (event) => {
    if (inFlightCount > 0) event.preventDefault();
  });
  ctx.payoutDialog.addEventListener('close', () => {
    ctx.payoutItemsBox.replaceChildren();
  });

  function payoutItemHeading(index: number, key: PayrollPayoutItemPlan['key']): string {
    if (key === 'net_salary') {
      return t(`${index}. Nettolønn til ansatte`, `${index}. Net salary to employees`);
    }
    if (key === 'forskuddstrekk') {
      return t(
        `${index}. Forskuddstrekk til Skatteetaten`,
        `${index}. Withholding tax to Skatteetaten`,
      );
    }
    return t(
      `${index}. Arbeidsgiveravgift (AGA) til Skatteetaten`,
      `${index}. Employer's NIC (AGA) to Skatteetaten`,
    );
  }

  function payoutItemMetaText(item: PayrollPayoutItemPlan, run: ExtendedPayrollRun): string {
    const parts: string[] = [t(`Konto ${item.accountNumber}`, `Account ${item.accountNumber}`)];
    if (item.key === 'net_salary') {
      parts.push(
        t(`Lønnskjøring: ${kroner(item.runAmount)}`, `Payroll run: ${kroner(item.runAmount)}`),
      );
    } else if (item.key === 'forskuddstrekk') {
      parts.push(
        t(
          `Frist: ${isoDate(run.forskuddstrekk_due_date)}`,
          `Due: ${isoDate(run.forskuddstrekk_due_date)}`,
        ),
      );
      parts.push(
        t(
          `Skatteetaten ${formatAccountNumber(run.skatteetaten_payment_account)}`,
          `Skatteetaten ${formatAccountNumber(run.skatteetaten_payment_account)}`,
        ),
      );
    } else {
      parts.push(t('Betales annenhver måned', 'Paid every two months'));
      parts.push(t(`Frist: ${isoDate(run.aga_due_date)}`, `Due: ${isoDate(run.aga_due_date)}`));
    }
    parts.push(
      t(
        `Åpen saldo: ${kroner(item.accountBalance)}`,
        `Open balance: ${kroner(item.accountBalance)}`,
      ),
    );
    return parts.join(' · ');
  }

  function openPayrollPaymentsDialog(initialRun: ExtendedPayrollRun): void {
    if (inFlightCount > 0 || !mayWrite(ctx)) return;
    const run = ctx.allLoadedRuns.find((r) => r.id === initialRun.id) ?? initialRun;
    const periodTitle = t(
      `Før lønnsbetalinger · ${formatPeriodLabel(run.year, run.month)}`,
      `Record payroll payments · ${formatPeriodLabelEn(run.year, run.month)}`,
    );
    ctx.payoutDialogTitle.textContent = periodTitle;
    const plan = buildPayrollPayoutPlan(run);

    const buildPaymentForm = (
      item: PayrollPayoutItemPlan,
      card: HTMLElement,
      statusBadge: HTMLSpanElement,
    ): HTMLDivElement => {
      const formWrap = document.createElement('div');

      const fields = document.createElement('div');
      fields.className = 'payout-fields';

      const dateField = document.createElement('label');
      dateField.className = 'payout-field';
      dateField.textContent = t('Betalingsdato', 'Payment date');
      const dateInput = document.createElement('input');
      dateInput.type = 'date';
      dateInput.value = item.defaultDate;
      dateField.append(dateInput);

      const amountField = document.createElement('label');
      amountField.className = 'payout-field';
      amountField.textContent = t('Beløp (kr)', 'Amount (NOK)');
      const amountInput = document.createElement('input');
      amountInput.type = 'text';
      amountInput.inputMode = 'decimal';
      amountInput.autocomplete = 'off';
      amountInput.className = 'tabular-input';
      amountInput.value =
        parseOreBigInt(item.remainingAmount) > 0n ? item.remainingAmount : item.runAmount;
      amountField.append(amountInput);

      const descField = document.createElement('label');
      descField.className = 'payout-field';
      descField.textContent = t('Beskrivelse', 'Description');
      const descInput = document.createElement('input');
      descInput.type = 'text';
      descInput.autocomplete = 'off';
      descInput.maxLength = 255;
      descInput.value = t(item.defaultDescriptionNb, item.defaultDescriptionEn);
      descField.append(descInput);

      fields.append(dateField, amountField, descField);

      const actionRow = document.createElement('div');
      actionRow.className = 'payout-item-actions';

      const approveBtn = document.createElement('button');
      approveBtn.type = 'button';
      approveBtn.className =
        item.status === 'paid' ? 'btn btn-ghost btn-small' : 'btn btn-primary btn-small';
      approveBtn.textContent = t('Godkjenn og før', 'Approve and record');

      const rowStatus = document.createElement('p');
      rowStatus.className = 'status';
      rowStatus.setAttribute('role', 'status');
      show(rowStatus, false);

      actionRow.append(approveBtn);

      let useBalBtn: HTMLButtonElement | null = null;
      // AGA is settled bimonthly in Norway; when two months are open on 2770,
      // offer a 1-click shortcut to prefill the combined open balance.
      if (
        item.key === 'aga' &&
        item.status !== 'paid' &&
        parseOreBigInt(item.accountBalance) > parseOreBigInt(item.remainingAmount)
      ) {
        useBalBtn = document.createElement('button');
        useBalBtn.type = 'button';
        useBalBtn.className = 'btn btn-ghost btn-small';
        useBalBtn.textContent = t(
          `Bruk samlet åpen saldo (${kroner(item.accountBalance)})`,
          `Use total open balance (${kroner(item.accountBalance)})`,
        );
        useBalBtn.addEventListener('click', () => {
          amountInput.value = item.accountBalance;
          amountInput.focus();
        });
        actionRow.append(useBalBtn);
      }

      let itemInFlight = false;
      approveBtn.addEventListener('click', () => {
        if (itemInFlight || !mayWrite(ctx)) return;
        const dateVal = dateInput.value.trim();
        if (!isIsoDateString(dateVal)) {
          setStatus(rowStatus, t('Velg en gyldig betalingsdato.', 'Choose a valid payment date.'));
          return;
        }
        const normAmount = normaliseAmount(amountInput.value.trim(), 2);
        const amountOre = normAmount === null ? null : parseDecimalToOreBigInt(normAmount);
        if (
          normAmount === null ||
          normAmount.startsWith('-') ||
          amountOre === null ||
          amountOre <= 0n
        ) {
          setStatus(
            rowStatus,
            t('Oppgi et gyldig beløp over 0.', 'Enter a valid amount greater than 0.'),
          );
          return;
        }
        const descVal =
          descInput.value.trim() || t(item.defaultDescriptionNb, item.defaultDescriptionEn);

        itemInFlight = true;
        inFlightCount += 1;
        syncCloseButtons();
        approveBtn.disabled = true;
        if (useBalBtn !== null) useBalBtn.disabled = true;
        const idleText = approveBtn.textContent;
        approveBtn.textContent = t('Fører …', 'Recording …');
        setStatus(rowStatus, '');

        void recordCashFlow(ctx.company.id, {
          type_code: item.typeCode,
          occurred_on: dateVal,
          gross_amount: normAmount,
          description: descVal,
          tax_code: '0',
          payment_method: 'bank',
        })
          .then((entry) => {
            card.dataset.state = 'paid';
            statusBadge.dataset.tone = 'positive';
            statusBadge.textContent = t('Bokført', 'Recorded');
            dateInput.disabled = true;
            amountInput.disabled = true;
            descInput.disabled = true;
            approveBtn.hidden = true;
            if (useBalBtn !== null) useBalBtn.hidden = true;
            setStatus(
              rowStatus,
              t(
                `Bokført som bilag ${entry.voucher_no} (${kroner(entry.gross_amount)}).`,
                `Recorded as voucher ${entry.voucher_no} (${kroner(entry.gross_amount)}).`,
              ),
              'ok',
            );
            // Refresh payroll runs behind the dialog so open badges stay live.
            const ticket = runsRefreshSeq.next();
            void listPayrollRuns(ctx.company.id)
              .then((updatedRuns) => {
                if (!runsRefreshSeq.isCurrent(ticket)) return;
                ctx.allLoadedRuns = updatedRuns as ExtendedPayrollRun[];
                ctx.actions.populateRunsYearFilter(ctx.allLoadedRuns);
                ctx.actions.renderRunsFromFilter();
              })
              .catch(() => {
                /* keep dialog responsive; user already received confirmation */
              });
          })
          .catch((err: unknown) => {
            approveBtn.disabled = false;
            if (useBalBtn !== null) useBalBtn.disabled = false;
            approveBtn.textContent = idleText;
            setStatus(
              rowStatus,
              err instanceof ApiError
                ? err.message
                : t('Klarte ikke å føre betalingen.', 'Could not record the payment.'),
            );
          })
          .finally(() => {
            itemInFlight = false;
            inFlightCount = Math.max(0, inFlightCount - 1);
            syncCloseButtons();
          });
      });

      formWrap.append(fields, actionRow, rowStatus);
      return formWrap;
    };

    ctx.payoutItemsBox.replaceChildren(
      ...plan.map((item, idx) => {
        const card = document.createElement('div');
        card.className = 'payout-item';
        card.dataset.state = item.status;

        const head = document.createElement('div');
        head.className = 'payout-item-head';
        const title = document.createElement('span');
        title.className = 'payout-item-title';
        title.textContent = payoutItemHeading(idx + 1, item.key);

        const statusBadge = document.createElement('span');
        statusBadge.className = 'badge';
        if (item.status === 'paid') {
          statusBadge.dataset.tone = 'positive';
          statusBadge.textContent = t('Betalt', 'Paid');
        } else if (item.status === 'partial') {
          statusBadge.dataset.tone = 'warning';
          statusBadge.textContent = t(
            `Delvis betalt (${kroner(item.remainingAmount)} igjen)`,
            `Partially paid (${kroner(item.remainingAmount)} left)`,
          );
        } else {
          statusBadge.dataset.tone = 'warning';
          statusBadge.textContent = t('Ubetalt', 'Open');
        }
        head.append(title, statusBadge);

        const meta = document.createElement('p');
        meta.className = 'payout-item-meta';
        meta.textContent = payoutItemMetaText(item, run);

        card.append(head, meta);

        if (item.status === 'paid') {
          const note = document.createElement('p');
          note.className = 'payout-done-note';
          note.textContent = t(
            `Ingen åpen saldo på konto ${item.accountNumber}. Betalingen er allerede ført i regnskapet (for eksempel via Excel-import eller bank).`,
            `No open balance on account ${item.accountNumber}. This payment is already recorded in the books (for example via Excel import or bank).`,
          );
          const details = document.createElement('details');
          details.className = 'payout-override';
          const summary = document.createElement('summary');
          summary.textContent = t(
            'Før betaling manuelt likevel',
            'Record a payment manually anyway',
          );
          const body = document.createElement('div');
          body.className = 'payout-override-body';
          body.append(buildPaymentForm(item, card, statusBadge));
          details.append(summary, body);
          card.append(note, details);
        } else {
          card.append(buildPaymentForm(item, card, statusBadge));
        }

        return card;
      }),
    );

    if (!ctx.payoutDialog.open) ctx.payoutDialog.showModal();
  }

  return { openPayrollPaymentsDialog };
}

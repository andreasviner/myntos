/**
 * Credit-note payout/refund recording, FX preview, and refund reversal.
 */
import { normaliseAmount } from '../amount';
import {
  ApiError,
  registerCreditNoteRefund,
  reverseCashFlow,
  type Faktura,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import { computeFxSettlementPreview } from './decimal_math';
import { button, fillDefinitionList } from './dom';
import { absDecimalString, decimalSign, formatMoney } from './labels';
import type { FakturaContext } from './state';

export function closeRefund(ctx: FakturaContext): void {
  ctx.state.refunding = null;
  show(ctx.dom.refundCard, false);
  ctx.actions.syncOpenRowState();
}

export function updateRefundFxPreview(ctx: FakturaContext): void {
  const preview = el('#refund-fx-preview');
  if (ctx.state.refunding === null || ctx.state.refunding.currency_code === 'NOK') {
    preview.textContent = '';
    return;
  }
  // Ved utbetaling til kunde: betaler vi mindre i NOK enn bokført gjeld på 1500,
  // er det valutagevinst (8060); betaler vi mer, er det valutatap (8160).
  const result = computeFxSettlementPreview({
    paidNokRaw:
      ctx.dom.refundForm.querySelector<HTMLInputElement>('[name="refund_amount"]')?.value ?? '',
    settledForeignRaw:
      ctx.dom.refundForm.querySelector<HTMLInputElement>('[name="refund_settled_foreign"]')
        ?.value ?? '',
    remainingForeign: ctx.state.refunding.remaining_refundable ?? ctx.state.refunding.gross_total,
    remainingNok:
      ctx.state.refunding.remaining_refundable_nok ?? ctx.state.refunding.gross_total_nok ?? '0',
    exchangeRate: ctx.state.refunding.exchange_rate ?? '0',
    direction: 'refund',
  });
  if (result === null) {
    preview.textContent = '';
    return;
  }
  if (result.sign > 0) {
    preview.textContent = t(
      `Beregnet valutagevinst (agio, konto 8060): ${kroner(result.diffAbs)} (bokført på 1500: ${kroner(result.carryingNok)}).`,
      `Estimated FX gain (account 8060): ${kroner(result.diffAbs)} (booked on 1500: ${kroner(result.carryingNok)}).`,
    );
  } else if (result.sign < 0) {
    preview.textContent = t(
      `Beregnet valutatap (disagio, konto 8160): ${kroner(result.diffAbs)} (bokført på 1500: ${kroner(result.carryingNok)}).`,
      `Estimated FX loss (account 8160): ${kroner(result.diffAbs)} (booked on 1500: ${kroner(result.carryingNok)}).`,
    );
  } else {
    preview.textContent = t(
      `Ingen kursdifferanse (0,00 kr mot bokført ${kroner(result.carryingNok)}).`,
      `No FX difference (NOK 0.00 against booked ${kroner(result.carryingNok)}).`,
    );
  }
}

export function renderRefund(ctx: FakturaContext, item: Faktura): void {
  const isForeign = item.currency_code !== 'NOK';
  const rem = item.remaining_refundable ?? item.gross_total;
  const refunded = item.refunded_amount ?? '0.00';
  el('#refund-title').textContent = t(
    `Utbetaling / refusjon på kreditnota ${item.document_number ?? ''} til ${item.buyer_name}`,
    `Payout / refund for credit note ${item.document_number ?? ''} to ${item.buyer_name}`,
  );
  const rows: [string, string, 'grand' | 'warn' | null][] = [
    [
      t('Kreditnota totalt', 'Credit note total'),
      formatMoney(item.gross_total, item.currency_code),
      null,
    ],
    [t('Allerede utbetalt', 'Already refunded'), formatMoney(refunded, item.currency_code), null],
    [t('Gjenstår å utbetale', 'Remaining to refund'), formatMoney(rem, item.currency_code), 'grand'],
  ];
  if (isForeign && item.remaining_refundable_nok !== null && item.remaining_refundable_nok !== undefined) {
    rows.push([
      t('Gjenstår i NOK (1500)', 'Remaining in NOK (1500)'),
      kroner(item.remaining_refundable_nok),
      null,
    ]);
  }
  fillDefinitionList(el<HTMLDListElement>('#refund-summary'), rows);

  const list = el<HTMLUListElement>('#refund-list');
  list.replaceChildren();
  const refunds = item.refunds ?? [];
  for (const entry of refunds) {
    const li = document.createElement('li');
    const amount = document.createElement('span');
    amount.className = 'amount';
    amount.textContent = formatMoney(entry.amount, item.currency_code);
    const where =
      entry.payment_account === '1900' ? t('kontant', 'cash') : t('fra banken', 'from bank');
    const extras: string[] = [];
    if (isForeign) {
      extras.push(t(`utbetalt ${kroner(entry.paid_nok)}`, `paid out ${kroner(entry.paid_nok)}`));
    }
    const fxRaw = entry.fx_gain_loss;
    const fxSign = decimalSign(fxRaw);
    if (fxSign > 0 && fxRaw !== undefined && fxRaw !== null) {
      const formatted = kroner(fxRaw);
      extras.push(t(`agio 8060: ${formatted}`, `FX gain 8060: ${formatted}`));
    } else if (fxSign < 0 && fxRaw !== undefined && fxRaw !== null) {
      const formatted = kroner(absDecimalString(fxRaw));
      extras.push(t(`disagio 8160: ${formatted}`, `FX loss 8160: ${formatted}`));
    }
    const extraText = extras.length > 0 ? ` (${extras.join(', ')})` : '';
    li.append(
      amount,
      t(
        `${isoDate(entry.refunded_on)}, ${where}, bilag ${entry.voucher_no}${extraText}`,
        `${isoDate(entry.refunded_on)}, ${where}, voucher ${entry.voucher_no}${extraText}`,
      ),
    );
    if (ctx.state.mayWriteBooks) {
      const revBtn = button(t('Reverser', 'Reverse'), () =>
        void undoRefund(ctx, item, entry.voucher_id, ctx.dom.refundStatus, revBtn),
      );
      li.append(revBtn);
    }
    list.append(li);
  }
  show(el('#refund-history'), refunds.length > 0);

  el('#refund-amount-label').textContent = isForeign
    ? t('Utbetalt i NOK', 'Paid out in NOK')
    : t('Utbetalt beløp (kr)', 'Refund amount (NOK)');
  el('#refund-foreign-label').textContent = t(
    `Avregnet beløp i ${item.currency_code}`,
    `Settled amount in ${item.currency_code}`,
  );
  show(el('#refund-fx-row'), isForeign);

  const open = ctx.state.mayWriteBooks && decimalSign(rem) > 0;
  show(ctx.dom.refundForm, open);
  show(el('#refund-closed'), !open);
  el('#refund-amount-hint').textContent = open
    ? isForeign
      ? t(
          `Faktisk beløp i norske kroner som ble utbetalt til kunden (bokført på 1500: ${kroner(item.remaining_refundable_nok ?? '0')}).`,
          `Actual NOK amount paid out to the customer (booked on 1500: ${kroner(item.remaining_refundable_nok ?? '0')}).`,
        )
      : t(
          `Gjenstår ${kroner(rem)}. Du kan registrere delutbetaling eller hele beløpet.`,
          `Remaining ${kroner(rem)}. You can record a partial payout or the full amount.`,
        )
    : '';
}

export function openRefund(ctx: FakturaContext, item: Faktura): void {
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  ctx.actions.closeDetail();
  ctx.actions.closePayment();
  ctx.actions.closeReminder();
  ctx.actions.closeWriteOff();
  ctx.actions.closeCredit();
  ctx.actions.closeRedate();
  ctx.actions.closeAttachments();
  ctx.state.refunding = item;
  show(ctx.dom.refundStatus, false);
  renderRefund(ctx, item);
  const today = todayIso();
  const dateInput = ctx.dom.refundForm.querySelector<HTMLInputElement>('[name="refunded_on"]');
  if (dateInput !== null) {
    dateInput.value = today;
    dateInput.max = today;
  }
  const isForeign = item.currency_code !== 'NOK';
  const amountInput = ctx.dom.refundForm.querySelector<HTMLInputElement>('[name="refund_amount"]');
  if (amountInput !== null) {
    amountInput.value = isForeign
      ? (item.remaining_refundable_nok ?? item.gross_total_nok ?? '')
      : (item.remaining_refundable ?? item.gross_total);
  }
  const foreignInput = ctx.dom.refundForm.querySelector<HTMLInputElement>(
    '[name="refund_settled_foreign"]',
  );
  if (foreignInput !== null) {
    foreignInput.value = isForeign ? (item.remaining_refundable ?? item.gross_total) : '';
  }
  updateRefundFxPreview(ctx);
  show(ctx.dom.refundCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.refundCard, wasCompact);
}

export async function submitRefund(ctx: FakturaContext): Promise<void> {
  const target = ctx.state.refunding;
  if (target === null || ctx.dom.refundSubmit.disabled) return;
  const isForeign = target.currency_code !== 'NOK';
  const data = new FormData(ctx.dom.refundForm);
  const refundedOn = String(data.get('refunded_on') ?? '');
  const amount = normaliseAmount(String(data.get('refund_amount') ?? ''));
  const foreignRaw = String(data.get('refund_settled_foreign') ?? '').trim();
  const settledForeign = foreignRaw === '' ? null : normaliseAmount(foreignRaw);
  if (refundedOn === '') {
    setStatus(
      ctx.dom.refundStatus,
      t('Skriv datoen pengene ble utbetalt.', 'Enter the date the refund was paid out.'),
    );
    return;
  }
  if (amount === null || amount.startsWith('-') || !/[1-9]/.test(amount)) {
    setStatus(
      ctx.dom.refundStatus,
      t(
        'Skriv beløpet som ble utbetalt, for eksempel 1 250,00.',
        'Enter the refunded amount, for example 1,250.00.',
      ),
    );
    return;
  }
  if (
    isForeign &&
    foreignRaw !== '' &&
    (settledForeign === null || settledForeign.startsWith('-') || !/[1-9]/.test(settledForeign))
  ) {
    setStatus(
      ctx.dom.refundStatus,
      t(
        `Skriv et gyldig beløp i ${target.currency_code}, eller la feltet stå tomt.`,
        `Enter a valid amount in ${target.currency_code}, or leave the field empty.`,
      ),
    );
    return;
  }
  const method = String(data.get('refund_payment_method')) === 'kontant' ? 'kontant' : 'bank';
  ctx.dom.refundSubmit.disabled = true;
  try {
    const updated = await registerCreditNoteRefund(
      ctx.state.company.id,
      target.id,
      isForeign
        ? {
            refunded_on: refundedOn,
            paid_nok: amount,
            settled_foreign_amount: settledForeign,
            payment_method: method,
          }
        : {
            refunded_on: refundedOn,
            amount,
            payment_method: method,
          },
    );
    if (ctx.state.refunding?.id === target.id) {
      ctx.state.refunding = updated;
      renderRefund(ctx, updated);
      const hasRemaining = decimalSign(updated.remaining_refundable) > 0;
      setStatus(
        ctx.dom.refundStatus,
        !hasRemaining
          ? t(
              `Kreditnota ${updated.document_number} er utbetalt i sin helhet.`,
              `Credit note ${updated.document_number} has been refunded in full.`,
            )
          : t(
              `Utbetalingen er registrert. Det gjenstår ${formatMoney(updated.remaining_refundable ?? '0', updated.currency_code)}.`,
              `Refund recorded. ${formatMoney(updated.remaining_refundable ?? '0', updated.currency_code)} remaining.`,
            ),
        'ok',
      );
    }
  } catch (error: unknown) {
    if (ctx.state.refunding?.id === target.id) {
      setStatus(
        ctx.dom.refundStatus,
        error instanceof ApiError
          ? error.message
          : t('Utbetalingen ble ikke registrert.', 'Could not record the refund.'),
      );
    }
    return;
  } finally {
    ctx.dom.refundSubmit.disabled = false;
  }
  await ctx.actions.refreshAfterPayment();
}

export async function undoRefund(ctx: FakturaContext, 
  item: Faktura,
  voucherId: number,
  statusTarget: HTMLParagraphElement = ctx.dom.refundStatus,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  const entry = (item.refunds ?? []).find((each) => each.voucher_id === voucherId);
  if (entry === undefined) return;
  const confirmed = window.confirm(
    t(
      `Reversere utbetalingen på ${formatMoney(entry.amount, item.currency_code)} fra ${isoDate(entry.refunded_on)}?\n\n` +
        'Bilaget blir stående, og det føres et bilag som nuller det ut slik at kreditnotaen kan utbetales på nytt.',
      `Reverse the payout of ${formatMoney(entry.amount, item.currency_code)} from ${isoDate(entry.refunded_on)}?\n\n` +
        'The original voucher remains in the ledger, and an offsetting voucher will be posted to zero it out so the credit note can be paid out again.',
    ),
  );
  if (!confirmed) return;
  const prevLabel = trigger?.textContent ?? '';
  if (trigger !== undefined) {
    trigger.disabled = true;
    trigger.textContent = t('Reverserer …', 'Reversing …');
  }
  const isStatusTargetActive = (): boolean => {
    if (statusTarget === ctx.dom.refundStatus) return ctx.state.refunding?.id === item.id;
    if (statusTarget === ctx.dom.detailStatus) return ctx.state.viewing?.id === item.id;
    return true;
  };
  try {
    await reverseCashFlow(ctx.state.company.id, voucherId);
  } catch (error: unknown) {
    if (isStatusTargetActive()) {
      setStatus(
        statusTarget,
        error instanceof ApiError
          ? error.message
          : t('Reverseringen feilet.', 'Reversal failed.'),
      );
    }
    if (trigger !== undefined) {
      trigger.disabled = false;
      trigger.textContent = prevLabel;
    }
    return;
  }
  await ctx.actions.refreshAfterPayment();
  const updated =
    ctx.state.documents.find((each) => each.id === item.id) ??
    ctx.state.serverSearchDocs?.find((each) => each.id === item.id) ??
    null;
  if (updated !== null && ctx.state.refunding?.id === updated.id) {
    ctx.state.refunding = updated;
    renderRefund(ctx, updated);
  }
  if (updated !== null && ctx.state.viewing?.id === updated.id) {
    ctx.state.viewing = updated;
    ctx.actions.renderDetail(updated);
  }
  if (isStatusTargetActive()) {
    setStatus(statusTarget, t('Utbetalingen er reversert.', 'Payout reversed.'), 'ok');
  }
}

export function bindRefundsEvents(ctx: FakturaContext): void {
  ctx.dom.refundForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void submitRefund(ctx);
  });

  ctx.dom.refundForm
    .querySelector('[name="refund_amount"]')
    ?.addEventListener('input', () => updateRefundFxPreview(ctx));

  ctx.dom.refundForm
    .querySelector('[name="refund_settled_foreign"]')
    ?.addEventListener('input', () => updateRefundFxPreview(ctx));

  for (const close of document.querySelectorAll<HTMLButtonElement>('[data-refund-close]')) {
    close.addEventListener('click', () => closeRefund(ctx));
  }
}

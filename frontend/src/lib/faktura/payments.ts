/**
 * Invoice payment recording, FX settlement preview, payment reversal, and mark-unpaid flow.
 */
import { normaliseAmount } from '../amount';
import {
  ApiError,
  registerInvoicePayment,
  reverseAllInvoicePayments,
  reverseInvoicePayment,
  type Faktura,
} from '../api';
import { el, setStatus, show } from '../dom';
import { canMarkInvoiceUnpaid, isReversiblePayment } from '../faktura-detail';
import { isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import { computeFxSettlementPreview } from './decimal_math';
import { button } from './dom';
import {
  decimalSign,
  formatDecimal,
  formatMoney,
  owing,
  paymentEntrySummary,
  paymentLabel,
} from './labels';
import type { FakturaContext } from './state';

export function prefillPaymentForm(ctx: FakturaContext, item: Faktura): void {
  const today = todayIso();
  const date = ctx.dom.paymentForm.querySelector<HTMLInputElement>('[name="paid_on"]');
  if (date !== null) {
    date.value = today;
    // Ikke etter i dag: en innbetaling registreres når pengene har kommet.
    date.max = today;
  }
  const isForeign = item.currency_code !== 'NOK';
  const amount = ctx.dom.paymentForm.querySelector<HTMLInputElement>('[name="amount"]');
  if (amount !== null) {
    amount.value = isForeign
      ? (item.outstanding_nok ?? item.gross_total_nok ?? '')
      : (item.outstanding ?? '');
  }
  const foreignInput = ctx.dom.paymentForm.querySelector<HTMLInputElement>(
    '[name="settled_foreign_amount"]',
  );
  if (foreignInput !== null) {
    foreignInput.value = isForeign ? (item.outstanding ?? '') : '';
  }
  const overpayToggle = ctx.dom.paymentForm.querySelector<HTMLInputElement>('[name="allow_overpayment"]');
  if (overpayToggle !== null) overpayToggle.checked = false;
  updatePaymentFxPreview(ctx);
}

export function openPayment(ctx: FakturaContext, item: Faktura): void {
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  ctx.actions.closeDetail();
  ctx.actions.closeReminder();
  ctx.actions.closeWriteOff();
  ctx.actions.closeCredit();
  ctx.actions.closeRedate();
  ctx.actions.closeRefund();
  ctx.actions.closeAttachments();
  ctx.state.paying = item;
  show(ctx.dom.paymentStatus, false);
  renderPayment(ctx, item);
  prefillPaymentForm(ctx, item);
  show(ctx.dom.paymentCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.paymentCard, wasCompact);
}

export function closePayment(ctx: FakturaContext): void {
  ctx.state.paying = null;
  show(ctx.dom.paymentCard, false);
  ctx.actions.syncOpenRowState();
}

export function updatePaymentFxPreview(ctx: FakturaContext): void {
  const preview = el('#payment-fx-preview');
  if (ctx.state.paying === null || ctx.state.paying.currency_code === 'NOK') {
    preview.textContent = '';
    return;
  }
  const result = computeFxSettlementPreview({
    paidNokRaw: ctx.dom.paymentForm.querySelector<HTMLInputElement>('[name="amount"]')?.value ?? '',
    settledForeignRaw:
      ctx.dom.paymentForm.querySelector<HTMLInputElement>('[name="settled_foreign_amount"]')?.value ??
      '',
    remainingForeign: ctx.state.paying.outstanding ?? '0',
    remainingNok: ctx.state.paying.outstanding_nok ?? '0',
    exchangeRate: ctx.state.paying.exchange_rate ?? '0',
    direction: 'payment',
  });
  if (result === null) {
    preview.textContent = '';
    return;
  }
  if (result.sign > 0) {
    preview.textContent = t(
      `Beregnet valutagevinst (agio, konto 8060): ${kroner(result.diffAbs)} (bokført fordring 1500: ${kroner(result.carryingNok)}).`,
      `Estimated FX gain (account 8060): ${kroner(result.diffAbs)} (booked receivable 1500: ${kroner(result.carryingNok)}).`,
    );
  } else if (result.sign < 0) {
    preview.textContent = t(
      `Beregnet valutatap (disagio, konto 8160): ${kroner(result.diffAbs)} (bokført fordring 1500: ${kroner(result.carryingNok)}).`,
      `Estimated FX loss (account 8160): ${kroner(result.diffAbs)} (booked receivable 1500: ${kroner(result.carryingNok)}).`,
    );
  } else {
    preview.textContent = t(
      `Ingen kursdifferanse (0,00 kr mot bokført fordring ${kroner(result.carryingNok)}).`,
      `No FX difference (NOK 0.00 against booked receivable ${kroner(result.carryingNok)}).`,
    );
  }
}

export function renderPayment(ctx: FakturaContext, item: Faktura): void {
  const isForeign = item.currency_code !== 'NOK';
  el('#payment-title').textContent = t(
    `Innbetaling på faktura ${item.document_number ?? ''} til ${item.buyer_name}`,
    `Payment for invoice ${item.document_number ?? ''} to ${item.buyer_name}`,
  );
  const rows: [string, string, 'grand' | 'warn' | null][] = [
    [t('Å betale', 'Total due'), formatMoney(item.gross_total, item.currency_code), null],
    [t('Forfallsdato', 'Due date'), item.due_date === null ? '-' : isoDate(item.due_date), null],
    [t('Betalt', 'Paid'), formatMoney(item.paid_amount ?? '0', item.currency_code), null],
  ];
  if (item.payment_state === 'kreditert') {
    rows.push([t('Status', 'Status'), t('Kreditert', 'Credited'), null]);
  } else {
    rows.push([
      t('Står igjen', 'Remaining'),
      formatMoney(item.outstanding ?? '0', item.currency_code),
      item.overdue ? 'warn' : 'grand',
    ]);
    if (isForeign && item.outstanding_nok !== null && item.outstanding_nok !== undefined) {
      rows.push([
        t('Står igjen i NOK (1500)', 'Remaining in NOK (1500)'),
        kroner(item.outstanding_nok),
        null,
      ]);
    }
    if (isForeign && item.exchange_rate) {
      rows.push([
        t('Låst valutakurs', 'Locked exchange rate'),
        `1 ${item.currency_code} = ${formatDecimal(item.exchange_rate)} NOK`,
        null,
      ]);
    }
    if (item.payment_state !== null) {
      rows.push([t('Status', 'Status'), paymentLabel(item.payment_state, item.overdue), null]);
    }
  }
  const box = el<HTMLDListElement>('#payment-summary');
  box.replaceChildren();
  for (const [label, value, tone] of rows) {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    if (tone === 'grand') dd.className = 'grand';
    if (tone === 'warn') dd.dataset.tone = 'warn';
    box.append(dt, dd);
  }

  const list = el<HTMLUListElement>('#payment-list');
  list.replaceChildren();
  for (const payment of item.payments) {
    const li = document.createElement('li');
    const amount = document.createElement('span');
    amount.className = 'amount';
    amount.textContent = formatMoney(payment.amount, item.currency_code);
    li.append(amount, paymentEntrySummary(item, payment));
    if (ctx.state.mayWriteBooks && isReversiblePayment(payment)) {
      const revBtn = button(t('Reverser', 'Reverse'), () =>
        void undoPayment(ctx, item, payment.voucher_id, ctx.dom.paymentStatus, revBtn),
      );
      li.append(revBtn);
    }
    list.append(li);
  }
  show(el('#payment-history'), item.payments.length > 0);

  el('#payment-amount-label').textContent = isForeign
    ? t('Betalt i NOK', 'Paid in NOK')
    : t('Beløp', 'Amount');
  el('#payment-foreign-label').textContent = t(
    `Avregnet beløp i ${item.currency_code}`,
    `Settled amount in ${item.currency_code}`,
  );
  show(el('#payment-fx-row'), isForeign);

  const open = ctx.state.mayWriteBooks && owing(item);
  show(ctx.dom.paymentForm, open);
  show(el('#payment-closed'), !open);
  show(ctx.dom.paymentUnpayBtn, !open && canMarkInvoiceUnpaid(item, ctx.state.mayWriteBooks));
  if (item.payment_state === 'delvis_betalt' || item.payment_state === 'ubetalt') {
    el('#payment-amount-hint').textContent = isForeign
      ? t(
          `Faktisk beløp i norske kroner som kom inn på kontoen (bokført på 1500: ${kroner(item.outstanding_nok ?? '0')}).`,
          `Actual NOK amount received in the account (booked on 1500: ${kroner(item.outstanding_nok ?? '0')}).`,
        )
      : t(
          `Står igjen ${kroner(item.outstanding ?? '0')}. Mindre er en delbetaling, og resten står åpen.`,
          `Remaining ${kroner(item.outstanding ?? '0')}. A smaller amount is a partial payment, leaving the rest open.`,
        );
  } else {
    el('#payment-amount-hint').textContent = '';
  }
}

export async function submitPayment(ctx: FakturaContext): Promise<void> {
  const target = ctx.state.paying;
  if (target === null || ctx.dom.paymentSubmit.disabled) return;
  const isForeign = target.currency_code !== 'NOK';
  const data = new FormData(ctx.dom.paymentForm);
  const paidOn = String(data.get('paid_on') ?? '');
  const amount = normaliseAmount(String(data.get('amount') ?? ''));
  const settledForeignRaw = String(data.get('settled_foreign_amount') ?? '').trim();
  const settledForeign = settledForeignRaw === '' ? null : normaliseAmount(settledForeignRaw);
  const allowOverpayment =
    ctx.dom.paymentForm.querySelector<HTMLInputElement>('[name="allow_overpayment"]')?.checked ?? false;
  if (paidOn === '') {
    setStatus(ctx.dom.paymentStatus, t('Skriv datoen pengene kom.', 'Enter the date the payment arrived.'));
    return;
  }
  // Fortegn og null lest av teksten, ikke av et tall: lib/amount.ts gjør aldri
  // et flyttall av et beløp, og denne siden skal heller ikke. Er det mer enn
  // det som står igjen, sier serveren det, regnet med Decimal.
  if (amount === null || amount.startsWith('-') || !/[1-9]/.test(amount)) {
    setStatus(
      ctx.dom.paymentStatus,
      t(
        'Skriv beløpet i NOK som kom inn, for eksempel 1 250,00.',
        'Enter the received amount in NOK, for example 1,250.00.',
      ),
    );
    return;
  }
  if (
    isForeign &&
    settledForeignRaw !== '' &&
    (settledForeign === null || settledForeign.startsWith('-') || !/[1-9]/.test(settledForeign))
  ) {
    setStatus(
      ctx.dom.paymentStatus,
      t(
        `Skriv et gyldig avregnet beløp i ${target.currency_code}, eller la feltet stå tomt.`,
        `Enter a valid settled amount in ${target.currency_code}, or leave the field empty.`,
      ),
    );
    return;
  }
  const method = String(data.get('payment_method')) === 'kontant' ? 'kontant' : 'bank';
  ctx.dom.paymentSubmit.disabled = true;
  try {
    const updated = await registerInvoicePayment(
      ctx.state.company.id,
      target.id,
      isForeign
        ? {
            paid_on: paidOn,
            paid_nok: amount,
            settled_foreign_amount: settledForeign,
            allow_overpayment: allowOverpayment,
            payment_method: method,
          }
        : {
            paid_on: paidOn,
            amount,
            allow_overpayment: allowOverpayment,
            payment_method: method,
          },
    );
    if (ctx.state.paying?.id === target.id) {
      ctx.state.paying = updated;
      renderPayment(ctx, updated);
      const latest = updated.payments[updated.payments.length - 1];
      const overpayRaw = latest?.overpayment_amount;
      const overpayNote =
        decimalSign(overpayRaw) > 0 && overpayRaw !== undefined && overpayRaw !== null
          ? t(
              ` Overskytende ${kroner(overpayRaw)} er ført på konto 2900 Forskudd fra kunder.`,
              ` Excess ${kroner(overpayRaw)} has been posted to account 2900 Customer advances.`,
            )
          : '';
      setStatus(
        ctx.dom.paymentStatus,
        updated.payment_state === 'betalt'
          ? t(
              `Faktura ${updated.document_number} er betalt.${overpayNote}`,
              `Invoice ${updated.document_number} is paid.${overpayNote}`,
            )
          : t(
              `Innbetalingen er registrert. Det står ${formatMoney(updated.outstanding ?? '0', updated.currency_code)} igjen.`,
              `Payment recorded. ${formatMoney(updated.outstanding ?? '0', updated.currency_code)} remains open.`,
            ),
        'ok',
      );
    }
  } catch (error: unknown) {
    if (ctx.state.paying?.id === target.id) {
      setStatus(
        ctx.dom.paymentStatus,
        error instanceof ApiError
          ? error.message
          : t('Innbetalingen ble ikke registrert.', 'Could not record the payment.'),
      );
    }
    return;
  } finally {
    ctx.dom.paymentSubmit.disabled = false;
  }
  // Utenfor try-en: er innbetalingen ført, skal en liste som ikke lot seg
  // hente på nytt aldri få siden til å si at den ikke ble det.
  await refreshAfterPayment(ctx);
}

/** Listen på nytt etter en innbetaling eller reversering som allerede er ført. */
export async function refreshAfterPayment(ctx: FakturaContext): Promise<void> {
  try {
    await ctx.actions.refresh();
  } catch {
    setStatus(
      ctx.dom.pageStatus,
      t(
        'Det er ført, men listen ble ikke hentet på nytt. Last inn siden for å se den.',
        'The entry was posted, but the list could not be refreshed. Reload the page to see it.',
      ),
    );
  }
}

/**
 * Angre en innbetaling registrert ved en feil, ved å reversere bilaget.
 *
 * Den eneste måten: et ført bilag er historie (bokføringsloven), og
 * reverseringen tar med seg hvilken faktura den gjaldt, så fakturaen står
 * med beløpet igjen uten at noe her må si det.
 */
export async function undoPayment(ctx: FakturaContext, 
  item: Faktura,
  voucherId: number,
  statusTarget: HTMLParagraphElement = ctx.dom.paymentStatus,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  const payment = item.payments.find((each) => each.voucher_id === voucherId);
  if (payment === undefined) return;
  const confirmed = window.confirm(
    t(
      `Reversere innbetalingen på ${formatMoney(payment.amount, item.currency_code)} fra ${isoDate(payment.paid_on)}?\n\n` +
        'Bilaget blir stående, og det føres et bilag som nuller det ut. Fakturaen står da ' +
        'ubetalt med beløpet igjen, og den riktige innbetalingen registreres på nytt.',
      `Reverse the incoming payment of ${formatMoney(payment.amount, item.currency_code)} from ${isoDate(payment.paid_on)}?\n\n` +
        'The original voucher remains in the ledger, and an offsetting voucher will be posted to zero it out. The invoice will then ' +
        'remain unpaid for that amount, and you can record the correct payment again.',
    ),
  );
  if (!confirmed) return;
  const prevLabel = trigger?.textContent ?? '';
  if (trigger !== undefined) {
    trigger.disabled = true;
    trigger.textContent = t('Reverserer …', 'Reversing …');
  }
  const isStatusTargetActive = (): boolean => {
    if (statusTarget === ctx.dom.paymentStatus) return ctx.state.paying?.id === item.id;
    if (statusTarget === ctx.dom.detailStatus) return ctx.state.viewing?.id === item.id;
    return true;
  };
  let updated: Faktura;
  try {
    updated = await reverseInvoicePayment(ctx.state.company.id, item.id, voucherId);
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
  if (ctx.state.paying?.id === updated.id) {
    ctx.state.paying = updated;
    renderPayment(ctx, updated);
    prefillPaymentForm(ctx, updated);
  }
  if (ctx.state.viewing?.id === updated.id) {
    ctx.state.viewing = updated;
    ctx.actions.renderDetail(updated);
  }
  await refreshAfterPayment(ctx);
  if (isStatusTargetActive()) {
    const message =
      updated.payment_state === 'ubetalt'
        ? t(
            `Innbetalingen er reversert. Faktura ${updated.document_number ?? ''} er nå ubetalt.`,
            `Payment reversed. Invoice ${updated.document_number ?? ''} is now unpaid.`,
          )
        : updated.payment_state === 'delvis_betalt'
          ? t(
              `Innbetalingen er reversert. Det står ${formatMoney(updated.outstanding ?? '0', updated.currency_code)} igjen.`,
              `Payment reversed. ${formatMoney(updated.outstanding ?? '0', updated.currency_code)} remains open.`,
            )
          : t('Innbetalingen er reversert.', 'Payment reversed.');
    setStatus(statusTarget, message, 'ok');
  }
}

/**
 * Marker en betalt faktura som ubetalt ved å reversere alle stående
 * innbetalinger atomisk med motbilag (bokføringsloven § 9).
 */
export async function unpayInvoice(ctx: FakturaContext, 
  item: Faktura,
  statusTarget: HTMLParagraphElement,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled || !canMarkInvoiceUnpaid(item, ctx.state.mayWriteBooks)) return;
  const num = item.document_number ?? '';
  const prompt =
    item.payments.length === 1
      ? t(
          `Markere faktura ${num} som ubetalt?\n\n` +
            `Innbetalingen på ${formatMoney(item.payments[0].amount, item.currency_code)} fra ${isoDate(item.payments[0].paid_on)} ` +
            'blir stående i regnskapet, og det føres et motbilag som nuller den ut. ' +
            'Fakturaen står da som ubetalt igjen.',
          `Mark invoice ${num} as unpaid?\n\n` +
            `The payment of ${formatMoney(item.payments[0].amount, item.currency_code)} from ${isoDate(item.payments[0].paid_on)} ` +
            'remains in the ledger, and an offsetting voucher will be posted to zero it out. ' +
            'The invoice will then show as unpaid again.',
        )
      : t(
          `Markere faktura ${num} som ubetalt?\n\n` +
            `Alle ${item.payments.length} innbetalinger på totalt ${formatMoney(item.paid_amount ?? item.gross_total, item.currency_code)} ` +
            'blir stående i regnskapet, og det føres motbilag som nuller dem ut. ' +
            'Fakturaen står da som ubetalt igjen.',
          `Mark invoice ${num} as unpaid?\n\n` +
            `All ${item.payments.length} payments totalling ${formatMoney(item.paid_amount ?? item.gross_total, item.currency_code)} ` +
            'remain in the ledger, and offsetting vouchers will be posted to zero them out. ' +
            'The invoice will then show as unpaid again.',
        );
  if (!window.confirm(prompt)) return;
  const prevLabel = trigger?.textContent ?? '';
  if (trigger !== undefined) {
    trigger.disabled = true;
    trigger.textContent = t('Reverserer …', 'Reversing …');
  }
  const isStatusTargetActive = (): boolean => {
    if (statusTarget === ctx.dom.paymentStatus) return ctx.state.paying?.id === item.id;
    if (statusTarget === ctx.dom.detailStatus) return ctx.state.viewing?.id === item.id;
    return true;
  };
  let updated: Faktura;
  try {
    updated = await reverseAllInvoicePayments(ctx.state.company.id, item.id);
  } catch (error: unknown) {
    if (isStatusTargetActive()) {
      setStatus(
        statusTarget,
        error instanceof ApiError
          ? error.message
          : t(
              'Vi fikk ikke markert fakturaen som ubetalt.',
              'Could not mark the invoice as unpaid.',
            ),
      );
    }
    if (trigger !== undefined) {
      trigger.disabled = false;
      trigger.textContent = prevLabel;
    }
    return;
  }
  if (trigger !== undefined) {
    trigger.disabled = false;
    trigger.textContent = prevLabel;
  }
  if (ctx.state.paying?.id === updated.id) {
    ctx.state.paying = updated;
    renderPayment(ctx, updated);
    prefillPaymentForm(ctx, updated);
  }
  if (ctx.state.viewing?.id === updated.id) {
    ctx.state.viewing = updated;
    ctx.actions.renderDetail(updated);
  }
  await refreshAfterPayment(ctx);
  if (isStatusTargetActive()) {
    setStatus(
      statusTarget,
      t(
        `Faktura ${updated.document_number ?? ''} er markert som ubetalt.`,
        `Invoice ${updated.document_number ?? ''} has been marked as unpaid.`,
      ),
      'ok',
    );
  }
}

export function bindPaymentsEvents(ctx: FakturaContext): void {
  ctx.dom.paymentUnpayBtn.addEventListener('click', () => {
    if (ctx.state.paying !== null) void unpayInvoice(ctx, ctx.state.paying, ctx.dom.paymentStatus, ctx.dom.paymentUnpayBtn);
  });

  ctx.dom.paymentForm.addEventListener('submit', (event) => {
    event.preventDefault();
    void submitPayment(ctx);
  });

  ctx.dom.paymentForm.querySelector('[name="amount"]')?.addEventListener('input', () => updatePaymentFxPreview(ctx));

  ctx.dom.paymentForm
    .querySelector('[name="settled_foreign_amount"]')
    ?.addEventListener('input', () => updatePaymentFxPreview(ctx));

  for (const close of document.querySelectorAll<HTMLButtonElement>('[data-payment-close]')) {
    close.addEventListener('click', () => closePayment(ctx));
  }
}

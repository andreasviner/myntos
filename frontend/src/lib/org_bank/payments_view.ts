/**
 * Payment list rendering, staged basket/payroll views, FX countdowns, and row actions.
 */

import { ApiError } from '../api';
import {
  approvePsd2Payments,
  archivePsd2PaymentProofPdf,
  bookPsd2PaymentInstruction,
  cancelPsd2Payment,
  downloadPsd2PaymentProofPdf,
  getPsd2PaymentStatus,
  refreshPsd2FxQuote,
  type Psd2PaymentInstruction,
} from '../api_bank_payments';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from '../async_guards';
import {
  canDownloadPaymentProofPdf,
  formatCountdownMmSs,
  isPsd2Approvable,
  isPsd2Cancellable,
  psd2PaymentKindLabel,
  psd2PaymentStatusBadge,
  psd2StatusReasonLabel,
  remainingQuoteSeconds,
} from '../bank_payments';
import { clearStatus, el, setStatus, show, triggerBlobDownload } from '../dom';
import { formatExchangeRateValue, isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  clearQuoteCountdownTimer,
  errorMessage,
  formatAmount,
  keepDisabledWhileNavigating,
  makePill,
  openAdvancedSection,
  sanitizeDownloadSlug,
  setSummaryPill,
  showScaChallenge,
  type OrgBankContext,
} from './state';

export function renderBatchOptions(ctx: OrgBankContext): void {
  const sel = el<HTMLSelectElement>('#bank-batch-select');
  sel.replaceChildren();
  const eligible = ctx.state.cachedBatches.filter(
    (b) => b.status === 'godkjent' || b.status === 'eksportert',
  );
  if (eligible.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = 'Ingen godkjente betalingsbunter klare';
    sel.append(opt);
    return;
  }
  for (const b of eligible) {
    const opt = document.createElement('option');
    opt.value = String(b.id);
    opt.textContent = `${b.batch_reference} · ${b.item_count} linjer · ${formatAmount(b.total_amount, b.currency)} (${isoDate(b.execution_date)})`;
    sel.append(opt);
  }
}

export function renderStagedBasket(ctx: OrgBankContext): void {
  const ul = el<HTMLElement>('#bank-basket-list');
  ul.replaceChildren();
  show(ul, ctx.state.stagedBasket.length > 0);
  ctx.state.stagedBasket.forEach((line, idx) => {
    const li = document.createElement('li');
    li.className = 'org-bank-staged-item';
    const txt = document.createElement('span');
    const nameSpan = document.createElement('span');
    nameSpan.dataset.noTranslate = '';
    nameSpan.textContent = line.creditor_name;
    const ref = line.kid ? `KID ${line.kid}` : line.message || '';
    txt.append(
      nameSpan,
      ` (${line.creditor_account}, ${line.creditor_country || 'NO'}) · ${formatAmount(line.amount, line.currency || 'NOK')} · ${t('Forfall', 'Due')} ${line.due_date}${ref ? ` · ${ref}` : ''}`,
    );
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'btn btn-ghost btn-small';
    rm.textContent = 'Fjern';
    rm.addEventListener('click', () => {
      ctx.state.stagedBasket.splice(idx, 1);
      renderStagedBasket(ctx);
      ctx.actions.updatePayFeeEstimate();
    });
    li.append(txt, rm);
    ul.append(li);
  });
}

export function renderStagedPayroll(ctx: OrgBankContext): void {
  const ul = el<HTMLElement>('#bank-sal-list');
  ul.replaceChildren();
  show(ul, ctx.state.stagedPayroll.length > 0);
  ctx.state.stagedPayroll.forEach((rec, idx) => {
    const li = document.createElement('li');
    li.className = 'org-bank-staged-item';
    const txt = document.createElement('span');
    const nameSpan = document.createElement('span');
    nameSpan.dataset.noTranslate = '';
    nameSpan.textContent = rec.name;
    txt.append(
      nameSpan,
      ` (${rec.account}, ${rec.country || 'NO'}) · ${formatAmount(rec.amount, rec.currency || 'NOK')}`,
    );
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'btn btn-ghost btn-small';
    rm.textContent = 'Fjern';
    rm.addEventListener('click', () => {
      ctx.state.stagedPayroll.splice(idx, 1);
      renderStagedPayroll(ctx);
      ctx.actions.updatePayFeeEstimate();
    });
    li.append(txt, rm);
    ul.append(li);
  });
}

export function updateFxQuoteCountdowns(ctx: OrgBankContext): boolean {
  const nodes = document.querySelectorAll<HTMLElement>('[data-bank-quote-expires]');
  let anyActive = false;
  for (const node of nodes) {
    const exp = node.dataset.bankQuoteExpires;
    const secs = remainingQuoteSeconds(exp);
    if (secs === null) continue;
    if (secs <= 0) {
      node.textContent = 'Valutakurs utløpt – oppdater valutakurs før godkjenning';
      node.classList.add('org-bank-quote-expired');
    } else {
      anyActive = true;
      node.textContent = `Bindende kurs utløper om ${formatCountdownMmSs(secs)}`;
      node.classList.remove('org-bank-quote-expired');
    }
  }
  if (!anyActive) {
    clearQuoteCountdownTimer(ctx.state);
  }
  return anyActive;
}

export async function handleApprovePayments(
  ctx: OrgBankContext,
  instructionIds: number[],
  includesFx: boolean,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (
    company === null ||
    !ctx.mayManage() ||
    !ctx.state.latestStatus?.plan_allowed ||
    instructionIds.length === 0 ||
    btn.disabled
  ) {
    return;
  }
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-payments-status');
  clearStatus(statusNode);
  const fxTermsCheckbox = el<HTMLInputElement>('#bank-fx-terms-check');
  const fxAccepted = includesFx ? fxTermsCheckbox.checked : false;
  if (includesFx && !fxAccepted) {
    setStatus(
      statusNode,
      'Kryss av for at du inngår en bindende valutakursavtale (med kanselleringsgebyr ved avbrudd) før godkjenning.',
    );
    return;
  }
  btn.disabled = true;
  let navigating = false;
  try {
    const res = await approvePsd2Payments(companyId, {
      instruction_ids: instructionIds,
      callback_url: `${window.location.origin}/organisasjon/?bank_flow=approve`,
      fx_terms_accepted: fxAccepted,
    });
    if (ctx.currentCompany()?.id !== companyId) return;
    if (includesFx) fxTermsCheckbox.checked = false;
    navigating = showScaChallenge(res.sca, statusNode, 'Godkjenning startet.');
    if (navigating) {
      keepDisabledWhileNavigating(btn);
    } else {
      const okMsg = statusNode.textContent || 'Godkjenning startet.';
      await refreshSafely(
        () => ctx.actions.reload(false),
        () => {
          if (ctx.currentCompany()?.id !== companyId) return;
          setStatus(statusNode, refreshFailedNotice(okMsg), 'ok');
        },
      );
    }
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    if (error instanceof ApiError && error.code === 'open_banking_fee_agreement_required') {
      setStatus(statusNode, error.message);
      openAdvancedSection('bank-fee-panel', { collapseOthers: true, scroll: true });
      return;
    }
    setStatus(statusNode, errorMessage(error, 'Fikk ikke startet BankID-godkjenning.'));
  } finally {
    if (!navigating) btn.disabled = false;
  }
}

export async function handlePollPayment(
  ctx: OrgBankContext,
  instructionId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite() || btn.disabled) return;
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-payments-status');
  clearStatus(statusNode);
  btn.disabled = true;
  try {
    const updated = await getPsd2PaymentStatus(companyId, instructionId, true);
    if (ctx.currentCompany()?.id !== companyId) return;
    await refreshAfterWrite(
      () => ctx.actions.reload(false),
      statusNode,
      `Status fra banken: ${psd2PaymentStatusBadge(updated.status).label}.`,
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke hentet betalingsstatus fra banken.'));
  } finally {
    btn.disabled = false;
  }
}

export async function handleRefreshFxQuote(
  ctx: OrgBankContext,
  instructionId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayManage() || btn.disabled) return;
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-payments-status');
  clearStatus(statusNode);
  btn.disabled = true;
  try {
    await refreshPsd2FxQuote(companyId, instructionId);
    if (ctx.currentCompany()?.id !== companyId) return;
    await refreshAfterWrite(
      () => ctx.actions.reload(false),
      statusNode,
      'Ny valutakurs hentet. Godkjenn før nedtellingen utløper.',
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke hentet ny valutakurs.'));
  } finally {
    btn.disabled = false;
  }
}

export async function handleCancelPayment(
  ctx: OrgBankContext,
  instr: Psd2PaymentInstruction,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayManage() || btn.disabled) return;
  const companyId = company.id;
  const needsFeeConfirm =
    (instr.is_forward || (instr.kind === 'cross_border' && Boolean(instr.exchange_rate))) &&
    instr.status !== 'Unsigned';
  const confirmMsg = needsFeeConfirm
    ? t(
        'Advarsel: kansellering av en igangsatt termin- eller valutabetaling (FWD/FX) vil medføre kanselleringsgebyr. Ønsker du å fortsette?',
        'Warning: cancelling an initiated forward or FX payment (FWD/FX) will incur a cancellation fee. Do you want to continue?',
      )
    : t(
        `Avbryte betalingen til ${instr.creditor_name}?`,
        `Cancel the payment to ${instr.creditor_name}?`,
      );
  if (!window.confirm(confirmMsg)) return;
  if (ctx.currentCompany()?.id !== companyId || btn.disabled) return;

  const statusNode = el<HTMLElement>('#bank-payments-status');
  clearStatus(statusNode);
  btn.disabled = true;
  let navigating = false;
  try {
    const res = await cancelPsd2Payment(companyId, instr.id, {
      callback_url: `${window.location.origin}/organisasjon/?bank_flow=cancel`,
      confirm_fx_cancellation_fee: needsFeeConfirm,
    });
    if (ctx.currentCompany()?.id !== companyId) return;
    if (res.cancellation_request_status === 'AUTHORIZATION_REQUIRED' && res.sca) {
      navigating = showScaChallenge(
        res.sca,
        statusNode,
        'Banken krever BankID for å bekrefte kanselleringen.',
      );
    } else {
      setStatus(
        statusNode,
        `Kansellering behandlet (${res.cancellation_request_status}). Status: ${psd2PaymentStatusBadge(res.instruction.status).label}.`,
        'ok',
      );
    }
    if (navigating) {
      keepDisabledWhileNavigating(btn);
    } else {
      const okMsg = statusNode.textContent || '';
      await refreshSafely(
        () => ctx.actions.reload(false),
        () => {
          if (ctx.currentCompany()?.id !== companyId) return;
          setStatus(statusNode, refreshFailedNotice(okMsg), 'ok');
        },
      );
    }
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke kansellert betalingen.'));
  } finally {
    if (!navigating) btn.disabled = false;
  }
}

export async function handleBookPayment(
  ctx: OrgBankContext,
  instr: Psd2PaymentInstruction,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite() || btn.disabled) return;
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-payments-status');
  clearStatus(statusNode);
  btn.disabled = true;
  btn.textContent = 'Bokfører …';
  try {
    const res = await bookPsd2PaymentInstruction(companyId, instr.id, {});
    if (ctx.currentCompany()?.id !== companyId) return;
    let msg = `Bokførte betalingen som bilag ${res.voucher_no}.`;
    if (res.linked_bank_line_id !== null) {
      msg += ' Banklinjen ble avstemt automatisk.';
    }
    btn.textContent = t('Bokført', 'Booked');
    await refreshAfterWrite(() => ctx.actions.reload(false), statusNode, msg);
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke bokført betalingen.'));
    btn.disabled = false;
    btn.textContent = 'Bokfør betaling';
  }
}

export async function handleDownloadPaymentProof(
  ctx: OrgBankContext,
  instr: Psd2PaymentInstruction,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || btn.disabled) return;
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-payments-status');
  clearStatus(statusNode);
  btn.disabled = true;
  btn.textContent = 'Laster ned PDF …';
  try {
    const blob = await downloadPsd2PaymentProofPdf(companyId, instr.id);
    if (ctx.currentCompany()?.id !== companyId) return;
    const mimeType = blob.type.split(';')[0]?.trim().toLowerCase() ?? '';
    if (mimeType !== 'application/pdf') {
      setStatus(
        statusNode,
        t(
          'Serveren returnerte ikke en gyldig PDF-fil.',
          'The server did not return a valid PDF file.',
        ),
      );
      return;
    }
    triggerBlobDownload(
      blob,
      `betalingsbevis-${sanitizeDownloadSlug(instr.end_to_end_id)}.pdf`,
      10_000,
    );
    setStatus(statusNode, 'Betalingsbevis (PDF) lastet ned.', 'ok');
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke lastet ned betalingsbeviset (PDF).'));
  } finally {
    btn.disabled = false;
    btn.textContent = 'Last ned betalingsbevis (PDF)';
  }
}

export async function handleArchivePaymentProof(
  ctx: OrgBankContext,
  instructionId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite() || btn.disabled) return;
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-payments-status');
  clearStatus(statusNode);
  btn.disabled = true;
  btn.textContent = 'Arkiverer …';
  try {
    const res = await archivePsd2PaymentProofPdf(companyId, instructionId);
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, `Betalingsbevis arkivert i dokumentarkivet (${res.filename}).`, 'ok');
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(
      statusNode,
      errorMessage(error, 'Fikk ikke arkivert betalingsbeviset i dokumentarkivet.'),
    );
  } finally {
    btn.disabled = false;
    btn.textContent = 'Arkiver i dokumentarkiv';
  }
}

export function renderPayments(
  ctx: OrgBankContext,
  payments: Psd2PaymentInstruction[],
  planAllowed: boolean,
  isAisOnlyActive: boolean,
): void {
  const list = el<HTMLElement>('#bank-payments-list');
  list.replaceChildren();
  show(el<HTMLElement>('#bank-payments-empty'), payments.length === 0);

  const approvable = payments.filter((p) => isPsd2Approvable(p.status, p.status_reason));
  if (isAisOnlyActive) {
    setSummaryPill('bank-payments-summary-pill', 'Kun lesetilgang', 'neutral');
  } else if (approvable.length > 0) {
    setSummaryPill('bank-payments-summary-pill', `${approvable.length} til godkjenning`, 'warn');
  } else if (payments.length > 0) {
    setSummaryPill(
      'bank-payments-summary-pill',
      payments.length === 1 ? '1 betaling' : `${payments.length} betalinger`,
      'ok',
    );
  } else {
    setSummaryPill('bank-payments-summary-pill', 'Ingen ventende', 'neutral');
  }
  show(el<HTMLElement>('#bank-approve-bar'), ctx.mayManage() && planAllowed && approvable.length > 0);
  const anyFxApprovable = approvable.some((p) => p.kind === 'cross_border');
  show(el<HTMLElement>('#bank-fx-terms-wrap'), anyFxApprovable);
  if (!anyFxApprovable) {
    el<HTMLInputElement>('#bank-fx-terms-check').checked = false;
  }

  clearQuoteCountdownTimer(ctx.state);

  for (const p of payments) {
    const item = document.createElement('article');
    item.className = 'org-bank-item';

    const head = document.createElement('div');
    head.className = 'org-bank-item-head';
    const left = document.createElement('div');
    left.className = 'org-bank-pay-left';

    if (ctx.mayManage() && planAllowed && isPsd2Approvable(p.status, p.status_reason)) {
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.className = 'org-bank-approve-cb';
      cb.value = String(p.id);
      cb.dataset.kind = p.kind;
      cb.setAttribute('aria-label', `Velg betaling til ${p.creditor_name} for godkjenning`);
      left.append(cb);
    }

    const info = document.createElement('div');
    const title = document.createElement('strong');
    const kindSpan = document.createElement('span');
    kindSpan.textContent = psd2PaymentKindLabel(p.kind);
    const creditorSpan = document.createElement('span');
    creditorSpan.dataset.noTranslate = '';
    creditorSpan.textContent = p.creditor_name;
    title.append(kindSpan, ' · ', creditorSpan, ` · ${formatAmount(p.amount, p.currency)}`);
    const meta = document.createElement('p');
    meta.className = 'org-bank-item-meta org-bank-mono';
    const bits = [
      `Til ${p.creditor_account} (${p.creditor_country})`,
      `Forfall ${isoDate(p.due_date)}`,
      p.kid ? `KID ${p.kid}` : p.message ? p.message : null,
      p.basket_group_id ? `Kurv ${p.basket_group_id}` : null,
    ].filter(Boolean);
    meta.textContent = bits.join(' · ');
    info.append(title, meta);
    left.append(info);

    const badge = psd2PaymentStatusBadge(p.status);
    head.append(left, makePill(badge.label, badge.tone));
    item.append(head);

    if (p.kind === 'cross_border' && (p.exchange_rate || p.cost_amount)) {
      const fxRow = document.createElement('p');
      fxRow.className = 'org-bank-small org-bank-mono';
      const fxParts = [
        p.is_forward ? 'Termin (FWD)' : 'SPOT',
        p.exchange_rate ? `Kurs: ${formatExchangeRateValue(p.exchange_rate)}` : null,
        p.cost_amount
          ? `Belastning: ${formatAmount(p.cost_amount, p.cost_currency || p.source_currency)}`
          : null,
      ].filter(Boolean);
      fxRow.textContent = fxParts.join(' · ');
      item.append(fxRow);

      if (p.quote_expires_at && p.status === 'Unsigned') {
        const timerEl = document.createElement('p');
        timerEl.className = 'org-bank-small org-bank-mono org-bank-quote-timer';
        timerEl.dataset.bankQuoteExpires = p.quote_expires_at;
        item.append(timerEl);
      }
    }

    const reasonLabel = psd2StatusReasonLabel(p.status_reason);
    if (reasonLabel) {
      const rEl = document.createElement('p');
      rEl.className = 'org-bank-small';
      rEl.textContent = reasonLabel;
      item.append(rEl);
    }
    if (p.insufficient_balance_warned) {
      const wEl = document.createElement('p');
      wEl.className = 'org-bank-small org-bank-quote-expired';
      wEl.textContent = 'Advarsel: beløpet overstiger disponibel saldo på konto.';
      item.append(wEl);
    }
    if (p.error_detail) {
      const errEl = document.createElement('p');
      errEl.className = 'org-bank-small org-bank-quote-expired';
      errEl.textContent = p.error_detail;
      item.append(errEl);
    }
    if (p.payroll_transactions && p.payroll_transactions.length > 0) {
      const subList = document.createElement('ul');
      subList.className = 'org-bank-staged-list';
      for (const tx of p.payroll_transactions) {
        const li = document.createElement('li');
        li.className = 'org-bank-staged-item';
        const txBadge = psd2PaymentStatusBadge(tx.status || 'Unsigned');
        const span = document.createElement('span');
        const empSpan = document.createElement('span');
        empSpan.dataset.noTranslate = '';
        empSpan.textContent = tx.name || tx.endToEndId || t('Ansatt', 'Employee');
        span.append(empSpan, tx.amount ? ` · ${kroner(tx.amount)}` : '');
        li.append(span, makePill(txBadge.label, txBadge.tone));
        subList.append(li);
      }
      item.append(subList);
    }

    const actions = document.createElement('div');
    actions.className = 'org-bank-item-actions';

    if (p.settled_transaction_pk !== null && p.settled_transaction_pk !== undefined) {
      const bookedLink = document.createElement('a');
      bookedLink.className = 'org-bank-pill org-bank-pill-ok org-bank-booked-link';
      bookedLink.href = '/bilag/';
      bookedLink.textContent = 'Bokført';
      actions.append(bookedLink);
    } else if (
      p.status === 'Completed' &&
      ctx.mayWrite() &&
      (p.supplier_invoice_id !== null ||
        p.mva_filing_id !== null ||
        p.payroll_run_id !== null ||
        p.kind === 'payroll')
    ) {
      const bookBtn = document.createElement('button');
      bookBtn.type = 'button';
      bookBtn.className = 'btn btn-primary btn-small';
      bookBtn.textContent = 'Bokfør betaling';
      bookBtn.addEventListener('click', () => void handleBookPayment(ctx, p, bookBtn));
      actions.append(bookBtn);
    }

    if (ctx.mayManage() && planAllowed && isPsd2Approvable(p.status, p.status_reason)) {
      const secs = remainingQuoteSeconds(p.quote_expires_at);
      if (p.kind === 'cross_border' && secs !== null && secs <= 0) {
        const refreshQuoteBtn = document.createElement('button');
        refreshQuoteBtn.type = 'button';
        refreshQuoteBtn.className = 'btn btn-primary btn-small';
        refreshQuoteBtn.textContent = 'Oppdater valutakurs';
        refreshQuoteBtn.addEventListener('click', () =>
          void handleRefreshFxQuote(ctx, p.id, refreshQuoteBtn),
        );
        actions.append(refreshQuoteBtn);
      } else {
        const approveBtn = document.createElement('button');
        approveBtn.type = 'button';
        approveBtn.className = 'btn btn-primary btn-small';
        approveBtn.textContent =
          p.status_reason === 'PartlySigned'
            ? '2. godkjenning i bank (BankID)'
            : 'Godkjenn i bank (BankID)';
        approveBtn.addEventListener('click', () =>
          void handleApprovePayments(ctx, [p.id], p.kind === 'cross_border', approveBtn),
        );
        actions.append(approveBtn);
      }
    }

    if (p.external_payment_id && planAllowed && ctx.mayWrite()) {
      const pollBtn = document.createElement('button');
      pollBtn.type = 'button';
      pollBtn.className = 'btn btn-ghost btn-small';
      pollBtn.textContent = 'Oppdater status';
      pollBtn.addEventListener('click', () => void handlePollPayment(ctx, p.id, pollBtn));
      actions.append(pollBtn);
    }

    if (canDownloadPaymentProofPdf(p)) {
      const pdfBtn = document.createElement('button');
      pdfBtn.type = 'button';
      pdfBtn.className = 'btn btn-ghost btn-small';
      pdfBtn.textContent = 'Last ned betalingsbevis (PDF)';
      pdfBtn.addEventListener('click', () => void handleDownloadPaymentProof(ctx, p, pdfBtn));
      actions.append(pdfBtn);

      if (ctx.mayWrite()) {
        const archiveBtn = document.createElement('button');
        archiveBtn.type = 'button';
        archiveBtn.className = 'btn btn-ghost btn-small';
        archiveBtn.textContent = 'Arkiver i dokumentarkiv';
        archiveBtn.addEventListener('click', () =>
          void handleArchivePaymentProof(ctx, p.id, archiveBtn),
        );
        actions.append(archiveBtn);
      }
    }

    if (ctx.mayManage() && planAllowed && p.external_payment_id && isPsd2Cancellable(p.status)) {
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'btn btn-ghost btn-small';
      cancelBtn.textContent = 'Avbryt betaling';
      cancelBtn.addEventListener('click', () => void handleCancelPayment(ctx, p, cancelBtn));
      actions.append(cancelBtn);
    }

    if (actions.childElementCount > 0) {
      item.append(actions);
    }
    list.append(item);
  }

  if (updateFxQuoteCountdowns(ctx)) {
    ctx.state.quoteCountdownTimer = window.setInterval(() => updateFxQuoteCountdowns(ctx), 1000);
  }
}

export function bindPaymentListEvents(ctx: OrgBankContext): void {
  el<HTMLButtonElement>('#bank-approve-selected-btn').addEventListener('click', () => {
    const checked = Array.from(
      document.querySelectorAll<HTMLInputElement>('.org-bank-approve-cb:checked'),
    );
    const statusNode = el<HTMLElement>('#bank-payments-status');
    if (checked.length === 0) {
      setStatus(statusNode, 'Velg minst en betaling i listen over først.');
      return;
    }
    const ids = checked
      .map((c) => Number(c.value))
      .filter((id) => Number.isInteger(id) && id > 0);
    if (ids.length === 0) {
      setStatus(statusNode, 'Velg minst en betaling i listen over først.');
      return;
    }
    const includesFx = checked.some((c) => c.dataset.kind === 'cross_border');
    void handleApprovePayments(
      ctx,
      ids,
      includesFx,
      el<HTMLButtonElement>('#bank-approve-selected-btn'),
    );
  });
}

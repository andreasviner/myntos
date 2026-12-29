/**
 * Direct payment, cross-border FX, payroll, and payment-batch creation forms.
 */

import { normaliseAmount, parseOreBigInt } from '../amount';
import { ApiError } from '../api';
import {
  getCrossBorderRequirements,
  initiatePsd2Payments,
  initiatePsd2Payroll,
  type Psd2PaymentLinePayload,
} from '../api_bank_payments';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from '../async_guards';
import { clearStatus, el, setStatus, show } from '../dom';
import { todayIso } from '../format';
import {
  errorMessage,
  openAdvancedSection,
  type OrgBankContext,
  type OrgBankPayMode,
} from './state';

export function activatePayMode(ctx: OrgBankContext, mode: OrgBankPayMode): void {
  ctx.state.activePayMode = mode;
  for (const btn of document.querySelectorAll<HTMLButtonElement>('.org-bank-mode-btn')) {
    btn.setAttribute('aria-pressed', btn.dataset.bankPayMode === mode ? 'true' : 'false');
  }
  show(el<HTMLElement>('#bank-domestic-form'), mode === 'domestic');
  show(el<HTMLElement>('#bank-intl-form'), mode === 'cross_border');
  show(el<HTMLElement>('#bank-payroll-form'), mode === 'payroll');
  show(el<HTMLElement>('#bank-batch-form'), mode === 'batch');
  ctx.actions.updatePayFeeEstimate();

  const company = ctx.currentCompany();
  if (mode === 'cross_border' && !ctx.state.fxMetaLoaded && company !== null) {
    ctx.state.fxMetaLoaded = true;
    void getCrossBorderRequirements(company.id)
      .then((meta) => {
        if (ctx.currentCompany()?.id !== company.id) return;
        if (meta.countries.length > 0) {
          const cSel = el<HTMLSelectElement>('#bank-intl-country');
          const prevCountry = cSel.value;
          cSel.replaceChildren();
          for (const c of meta.countries) {
            const opt = document.createElement('option');
            opt.value = c.country_code;
            opt.textContent = `${c.country_name} (${c.country_code})`;
            cSel.append(opt);
          }
          if (prevCountry && meta.countries.some((c) => c.country_code === prevCountry)) {
            cSel.value = prevCountry;
          } else if (meta.countries.some((c) => c.country_code === 'SE')) {
            cSel.value = 'SE';
          } else if (meta.countries.some((c) => c.country_code === 'DE')) {
            cSel.value = 'DE';
          }
        }
        if (meta.currencies.length > 0) {
          const curSel = el<HTMLSelectElement>('#bank-intl-currency');
          const prevCurrency = curSel.value;
          curSel.replaceChildren();
          for (const c of meta.currencies) {
            const opt = document.createElement('option');
            opt.value = c.code;
            opt.textContent = `${c.code} · ${c.currency_name}`;
            curSel.append(opt);
          }
          if (prevCurrency && meta.currencies.some((c) => c.code === prevCurrency)) {
            curSel.value = prevCurrency;
          } else if (meta.currencies.some((c) => c.code === 'EUR')) {
            curSel.value = 'EUR';
          }
        }
      })
      .catch(() => {
        ctx.state.fxMetaLoaded = false;
      });
  }
}

function showWarnings(warnings: string[]): void {
  const ul = el<HTMLElement>('#bank-pay-warnings');
  ul.replaceChildren();
  show(ul, warnings.length > 0);
  for (const w of warnings) {
    const li = document.createElement('li');
    li.textContent = w;
    ul.append(li);
  }
}

function ensureFeeAgreementBeforePayment(ctx: OrgBankContext, statusNode: HTMLElement): boolean {
  const fee = ctx.state.latestFeeStatus;
  if (fee && fee.fee_agreement_required && !fee.accepted) {
    setStatus(
      statusNode,
      'Du må godta prisene for bankbetalinger i «Priser og gebyravtale for bankbetalinger» før du kan sende utgående betalinger.',
    );
    openAdvancedSection('bank-fee-panel', { collapseOthers: true, scroll: true });
    return false;
  }
  return true;
}

function readDomesticFormLine(): Psd2PaymentLinePayload | null {
  const name = el<HTMLInputElement>('#bank-dom-name').value.trim();
  const account = el<HTMLInputElement>('#bank-dom-account').value.trim();
  const amountInput = el<HTMLInputElement>('#bank-dom-amount').value.trim();
  const amountRaw = amountInput ? normaliseAmount(amountInput) : null;
  const dueDate = el<HTMLInputElement>('#bank-dom-due').value || todayIso();
  const kid = el<HTMLInputElement>('#bank-dom-kid').value.trim() || null;
  const msg = el<HTMLInputElement>('#bank-dom-msg').value.trim() || null;
  if (!name && !account && !amountInput) return null;
  return {
    creditor_name: name,
    creditor_account: account,
    amount: amountRaw || '0',
    due_date: dueDate,
    currency: 'NOK',
    creditor_country: 'NO',
    kid,
    message: msg,
    purpose_code: 'SUPP',
  };
}

function readIntlFormLine(): Psd2PaymentLinePayload | null {
  const name = el<HTMLInputElement>('#bank-intl-name').value.trim();
  const account = el<HTMLInputElement>('#bank-intl-account').value.trim();
  const amountInput = el<HTMLInputElement>('#bank-intl-amount').value.trim();
  const amountRaw = amountInput ? normaliseAmount(amountInput) : null;
  const dueDate = el<HTMLInputElement>('#bank-intl-due').value || todayIso();
  const country = el<HTMLSelectElement>('#bank-intl-country').value || 'SE';
  const currency = el<HTMLSelectElement>('#bank-intl-currency').value || 'EUR';
  const bic = el<HTMLInputElement>('#bank-intl-bic').value.trim() || null;
  const msg = el<HTMLInputElement>('#bank-intl-msg').value.trim() || 'Invoice';
  const street = el<HTMLInputElement>('#bank-intl-street').value.trim() || null;
  const cityRaw = el<HTMLInputElement>('#bank-intl-city').value.trim();
  const [postCode, ...cityRest] = cityRaw.split(/\s+/);
  if (!name && !account && !amountInput) return null;
  return {
    creditor_name: name,
    creditor_account: account,
    creditor_bic: bic,
    amount: amountRaw || '0',
    due_date: dueDate,
    currency,
    creditor_country: country,
    message: msg,
    creditor_street: street,
    creditor_post_code: cityRest.length > 0 ? postCode : null,
    creditor_city: cityRest.length > 0 ? cityRest.join(' ') : cityRaw || null,
    purpose_code: 'SUPP',
  };
}

function clearInlinePaymentInputs(mode: 'domestic' | 'cross_border'): void {
  if (mode === 'domestic') {
    el<HTMLInputElement>('#bank-dom-name').value = '';
    el<HTMLInputElement>('#bank-dom-account').value = '';
    el<HTMLInputElement>('#bank-dom-amount').value = '';
    el<HTMLInputElement>('#bank-dom-kid').value = '';
    el<HTMLInputElement>('#bank-dom-msg').value = '';
  } else {
    el<HTMLInputElement>('#bank-intl-name').value = '';
    el<HTMLInputElement>('#bank-intl-account').value = '';
    el<HTMLInputElement>('#bank-intl-amount').value = '';
    el<HTMLInputElement>('#bank-intl-bic').value = '';
    el<HTMLInputElement>('#bank-intl-msg').value = '';
    el<HTMLInputElement>('#bank-intl-street').value = '';
    el<HTMLInputElement>('#bank-intl-city').value = '';
  }
}

function handlePaymentInitError(
  ctx: OrgBankContext,
  error: unknown,
  statusNode: HTMLElement,
  fallback: string,
): void {
  if (error instanceof ApiError && error.code === 'open_banking_fee_agreement_required') {
    setStatus(statusNode, error.message);
    openAdvancedSection('bank-fee-panel', { collapseOthers: true, scroll: true });
    return;
  }
  if (error instanceof ApiError && error.code === 'open_banking_consent_required') {
    setStatus(
      statusNode,
      `${error.message} Koble til bank med BankID før du sender betalinger.`,
    );
    ctx.actions.openConsentForm();
    return;
  }
  setStatus(statusNode, errorMessage(error, fallback));
}

async function submitPaymentLines(
  ctx: OrgBankContext,
  items: Psd2PaymentLinePayload[],
  btn: HTMLButtonElement,
  sourceMode: 'domestic' | 'cross_border',
): Promise<void> {
  const company = ctx.currentCompany();
  if (
    company === null ||
    !ctx.mayManage() ||
    !ctx.state.latestStatus?.plan_allowed ||
    ctx.state.paymentSubmitInFlight ||
    btn.disabled
  ) {
    return;
  }
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-pay-create-status');
  clearStatus(statusNode);
  showWarnings([]);
  if (!ensureFeeAgreementBeforePayment(ctx, statusNode)) return;
  if (items.length === 0) {
    setStatus(statusNode, 'Legg inn minst en betaling.');
    return;
  }
  const srcVal = el<HTMLSelectElement>('#bank-pay-source-account').value;
  ctx.state.paymentSubmitInFlight = true;
  btn.disabled = true;
  try {
    const res = await initiatePsd2Payments(companyId, {
      connected_account_id: srcVal ? Number(srcVal) : null,
      items,
    });
    if (ctx.currentCompany()?.id !== companyId) return;
    if (res.succeeded_count > 0) {
      ctx.state.stagedBasket = [];
      ctx.actions.renderStagedBasket();
      clearInlinePaymentInputs(sourceMode);
      ctx.actions.updatePayFeeEstimate();
    }
    showWarnings(res.warnings);
    const summary =
      res.failed_count > 0
        ? `${res.succeeded_count} betaling(er) opprettet og klare for BankID-godkjenning; ${res.failed_count} feilet (se detaljer under).`
        : `${res.succeeded_count} betaling(er) opprettet i banken og klare for BankID-godkjenning under.`;
    const tone = res.failed_count > 0 ? undefined : 'ok';
    setStatus(statusNode, summary, tone);
    await refreshSafely(
      () => ctx.actions.reload(false),
      () => {
        if (ctx.currentCompany()?.id !== companyId) return;
        setStatus(statusNode, refreshFailedNotice(summary), tone);
      },
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    handlePaymentInitError(ctx, error, statusNode, 'Fikk ikke opprettet betalingen i banken.');
  } finally {
    ctx.state.paymentSubmitInFlight = false;
    btn.disabled = false;
  }
}

export function bindPaymentFormEvents(ctx: OrgBankContext): void {
  for (const btn of document.querySelectorAll<HTMLButtonElement>('.org-bank-mode-btn')) {
    btn.addEventListener('click', () => {
      const m = btn.dataset.bankPayMode as OrgBankPayMode | undefined;
      if (m) activatePayMode(ctx, m);
    });
  }

  el<HTMLButtonElement>('#bank-dom-add-basket').addEventListener('click', () => {
    const statusNode = el<HTMLElement>('#bank-pay-create-status');
    clearStatus(statusNode);
    const line = readDomesticFormLine();
    if (!line || !line.creditor_name || !line.creditor_account || !(parseOreBigInt(line.amount) > 0n)) {
      setStatus(statusNode, 'Fyll inn mottaker, kontonummer og beløp før du legger til i kurven.');
      return;
    }
    ctx.state.stagedBasket.push(line);
    ctx.actions.renderStagedBasket();
    ctx.actions.updatePayFeeEstimate();
    clearInlinePaymentInputs('domestic');
  });

  el<HTMLButtonElement>('#bank-intl-add-basket').addEventListener('click', () => {
    const statusNode = el<HTMLElement>('#bank-pay-create-status');
    clearStatus(statusNode);
    const line = readIntlFormLine();
    if (!line || !line.creditor_name || !line.creditor_account || !(parseOreBigInt(line.amount) > 0n)) {
      setStatus(statusNode, 'Fyll inn mottaker, IBAN/konto og beløp før du legger til i kurven.');
      return;
    }
    ctx.state.stagedBasket.push(line);
    ctx.actions.renderStagedBasket();
    ctx.actions.updatePayFeeEstimate();
    clearInlinePaymentInputs('cross_border');
    activatePayMode(ctx, 'domestic');
  });

  el<HTMLFormElement>('#bank-domestic-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const cur = readDomesticFormLine();
    const lines = cur ? [...ctx.state.stagedBasket, cur] : [...ctx.state.stagedBasket];
    void submitPaymentLines(ctx, lines, el<HTMLButtonElement>('#bank-dom-submit'), 'domestic');
  });

  el<HTMLFormElement>('#bank-intl-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const cur = readIntlFormLine();
    const lines = cur ? [...ctx.state.stagedBasket, cur] : [...ctx.state.stagedBasket];
    void submitPaymentLines(ctx, lines, el<HTMLButtonElement>('#bank-intl-submit'), 'cross_border');
  });

  el<HTMLButtonElement>('#bank-sal-add-recipient').addEventListener('click', () => {
    const name = el<HTMLInputElement>('#bank-pay-sal-name').value.trim();
    const account = el<HTMLInputElement>('#bank-pay-sal-acct').value.trim();
    const amountInput = el<HTMLInputElement>('#bank-pay-sal-amount').value.trim();
    const amountRaw = amountInput ? normaliseAmount(amountInput) : null;
    const country = el<HTMLSelectElement>('#bank-pay-sal-country').value || 'NO';
    const currency = el<HTMLSelectElement>('#bank-pay-sal-currency').value || 'NOK';
    const statusNode = el<HTMLElement>('#bank-pay-create-status');
    clearStatus(statusNode);
    if (!name || !account || !amountRaw || !(parseOreBigInt(amountRaw) > 0n)) {
      setStatus(statusNode, 'Fyll inn navn, kontonummer og beløp for den ansatte.');
      return;
    }
    ctx.state.stagedPayroll.push({ name, account, amount: amountRaw, country, currency });
    ctx.actions.renderStagedPayroll();
    ctx.actions.updatePayFeeEstimate();
    el<HTMLInputElement>('#bank-pay-sal-name').value = '';
    el<HTMLInputElement>('#bank-pay-sal-acct').value = '';
    el<HTMLInputElement>('#bank-pay-sal-amount').value = '';
  });

  el<HTMLFormElement>('#bank-payroll-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const company = ctx.currentCompany();
    const btn = el<HTMLButtonElement>('#bank-sal-submit');
    if (
      company === null ||
      !ctx.mayManage() ||
      !ctx.state.latestStatus?.plan_allowed ||
      ctx.state.paymentSubmitInFlight ||
      btn.disabled
    ) {
      return;
    }
    const companyId = company.id;
    const statusNode = el<HTMLElement>('#bank-pay-create-status');
    clearStatus(statusNode);
    showWarnings([]);
    if (!ensureFeeAgreementBeforePayment(ctx, statusNode)) return;

    const dueDate = el<HTMLInputElement>('#bank-pay-sal-due').value || todayIso();
    const inlineName = el<HTMLInputElement>('#bank-pay-sal-name').value.trim();
    const inlineAcct = el<HTMLInputElement>('#bank-pay-sal-acct').value.trim();
    const inlineAmtInput = el<HTMLInputElement>('#bank-pay-sal-amount').value.trim();
    const inlineAmt = inlineAmtInput ? normaliseAmount(inlineAmtInput) : null;
    const recipients = [...ctx.state.stagedPayroll];
    if (inlineName || inlineAcct || inlineAmtInput) {
      if (!inlineName || !inlineAcct || !inlineAmt || !(parseOreBigInt(inlineAmt) > 0n)) {
        setStatus(statusNode, 'Fyll inn navn, kontonummer og beløp for den ansatte.');
        return;
      }
      recipients.push({
        name: inlineName,
        account: inlineAcct,
        amount: inlineAmt,
        country: el<HTMLSelectElement>('#bank-pay-sal-country').value || 'NO',
        currency: el<HTMLSelectElement>('#bank-pay-sal-currency').value || 'NOK',
      });
    }
    if (recipients.length === 0) {
      setStatus(statusNode, 'Legg til minst en ansatt før du oppretter lønnsutbetaling.');
      return;
    }
    const srcVal = el<HTMLSelectElement>('#bank-pay-source-account').value;
    ctx.state.paymentSubmitInFlight = true;
    btn.disabled = true;
    try {
      const res = await initiatePsd2Payroll(companyId, {
        connected_account_id: srcVal ? Number(srcVal) : null,
        due_date: dueDate,
        recipients,
      });
      if (ctx.currentCompany()?.id !== companyId) return;
      ctx.state.stagedPayroll = [];
      ctx.actions.renderStagedPayroll();
      el<HTMLInputElement>('#bank-pay-sal-name').value = '';
      el<HTMLInputElement>('#bank-pay-sal-acct').value = '';
      el<HTMLInputElement>('#bank-pay-sal-amount').value = '';
      ctx.actions.updatePayFeeEstimate();
      showWarnings(res.warnings);
      await refreshAfterWrite(
        () => ctx.actions.reload(false),
        statusNode,
        res.timing_note || 'Lønnsutbetaling opprettet og klar for BankID-godkjenning under.',
      );
    } catch (error) {
      if (ctx.currentCompany()?.id !== companyId) return;
      handlePaymentInitError(ctx, error, statusNode, 'Fikk ikke opprettet lønnsutbetaling.');
    } finally {
      ctx.state.paymentSubmitInFlight = false;
      btn.disabled = false;
    }
  });

  el<HTMLFormElement>('#bank-batch-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const company = ctx.currentCompany();
    const btn = el<HTMLButtonElement>('#bank-batch-submit');
    if (
      company === null ||
      !ctx.mayManage() ||
      !ctx.state.latestStatus?.plan_allowed ||
      ctx.state.paymentSubmitInFlight ||
      btn.disabled
    ) {
      return;
    }
    const companyId = company.id;
    const statusNode = el<HTMLElement>('#bank-pay-create-status');
    clearStatus(statusNode);
    showWarnings([]);
    if (!ensureFeeAgreementBeforePayment(ctx, statusNode)) return;
    const batchVal = el<HTMLSelectElement>('#bank-batch-select').value;
    if (!batchVal) {
      setStatus(statusNode, 'Velg en godkjent betalingsbunt først.');
      return;
    }
    const srcVal = el<HTMLSelectElement>('#bank-pay-source-account').value;
    ctx.state.paymentSubmitInFlight = true;
    btn.disabled = true;
    try {
      const res = await initiatePsd2Payments(companyId, {
        connected_account_id: srcVal ? Number(srcVal) : null,
        payment_batch_id: Number(batchVal),
      });
      if (ctx.currentCompany()?.id !== companyId) return;
      showWarnings(res.warnings);
      await refreshAfterWrite(
        () => ctx.actions.reload(false),
        statusNode,
        `${res.succeeded_count} betaling(er) fra bunten sendt til banken og klare for BankID-godkjenning.`,
      );
    } catch (error) {
      if (ctx.currentCompany()?.id !== companyId) return;
      handlePaymentInitError(ctx, error, statusNode, 'Fikk ikke sendt betalingsbunten til banken.');
    } finally {
      ctx.state.paymentSubmitInFlight = false;
      btn.disabled = false;
    }
  });
}

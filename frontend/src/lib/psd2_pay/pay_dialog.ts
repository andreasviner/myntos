/**
 * Shared native `<dialog>` PSD2 payment review & initiation controller
 * (Step 1 review form, OCR fallback, and hand-off to Step 2 BankID SCA).
 */

import {
  acceptPsd2FeeAgreement,
  initiatePsd2MvaFiling,
  initiatePsd2PayrollRun,
  initiatePsd2SupplierInvoices,
  initiatePsd2TaxClaim,
  type ConnectedBankAccount,
  type InitiatePsd2PaymentsResponse,
  type InitiatePsd2PayrollRunResponse,
  type Psd2PaymentInstruction,
} from '../api_bank_payments';
import { isValidBic, isValidKid } from '../bank_payments';
import { validatePaymentAccountInput } from '../betalinger_page/labels';
import { kroner } from '../format';
import { t } from '../i18n';
import { parseOre, sumDecimalStrings } from '../meldinger';
import { activeCompanyId } from '../tenant';
import { confirmPsd2PaymentEntry } from './gate_dialog';
import {
  buildPsd2FeeScheduleLine,
  buildTargetHeading,
  createEl,
  defaultDueDateIso,
  defaultSupplierFallbackMessage,
  DIALOG_ID,
  estimatePsd2TargetFee,
  formatApiError,
  formatConnectedAccountOption,
  formatMoneyWithCurrency,
  formatPsd2FeeRate,
  isAmountExceedingBalance,
  isOcrNotSupportedError,
  PSD2_FEE_AGREEMENT_HREF,
  summarizeTargetForGate,
  todayLocalIso,
  type OpenPsd2PayDialogOptions,
  type Psd2PaymentReadiness,
  type Psd2PayTarget,
} from './helpers';
import { renderScaStepContent } from './sca_step';
import { buildTargetSummaryCard } from './summary_card';

let openSeq = 0;
let dialogGen = 0;
let initiationInFlight = false;

function isTargetCompanyActive(companyId: number): boolean {
  const active = activeCompanyId();
  return active === null || active === companyId;
}

function getOrCreateDialog(): HTMLDialogElement {
  const existing = document.getElementById(DIALOG_ID);
  if (existing instanceof HTMLDialogElement) return existing;
  const dlg = document.createElement('dialog');
  dlg.id = DIALOG_ID;
  dlg.className = 'psd2-pay-dialog';
  dlg.setAttribute('aria-labelledby', `${DIALOG_ID}-title`);
  document.body.appendChild(dlg);
  return dlg;
}

/**
 * Open the shared native `<dialog>` PSD2 payment flow for any of the four
 * workflow targets (supplier invoices, posted payroll run, filed MVA return,
 * or Skatteetaten tax claim).
 *
 * Unless `options.skipEntryGate` is set, runs `confirmPsd2PaymentEntry()` first
 * (showing either the fee-agreement link popup or the per-payment confirmation
 * popup with "Ikke vis denne igjen").
 */
export function openPsd2PayDialog(
  target: Psd2PayTarget,
  readiness: Psd2PaymentReadiness,
  options?: OpenPsd2PayDialogOptions,
): void {
  if (initiationInFlight) return;
  const myOpenSeq = ++openSeq;
  if (!isTargetCompanyActive(target.companyId)) return;
  if (options?.skipEntryGate) {
    renderAndShowPsd2PayDialog(target, readiness);
    return;
  }
  void (async () => {
    const gateSummary = summarizeTargetForGate(target, readiness.feeStatus);
    const proceed = await confirmPsd2PaymentEntry({
      amountDisplay: gateSummary.amountDisplay,
      feeExclVat: gateSummary.estimate.totalExclVat,
      feeExclVatOre: gateSummary.estimate.totalExclVatOre,
      breakdownNote: gateSummary.breakdownNote,
      readiness,
    });
    if (
      !proceed ||
      initiationInFlight ||
      myOpenSeq !== openSeq ||
      !isTargetCompanyActive(target.companyId)
    ) {
      return;
    }
    renderAndShowPsd2PayDialog(target, readiness);
  })();
}

function renderAndShowPsd2PayDialog(
  target: Psd2PayTarget,
  readiness: Psd2PaymentReadiness,
): void {
  const dialog = getOrCreateDialog();
  const myGen = ++dialogGen;
  const isCurrentDialog = (): boolean =>
    myGen === dialogGen && dialog.open && isTargetCompanyActive(target.companyId);

  let fxTimer: number | null = null;
  const clearFxTimer = () => {
    if (fxTimer !== null) {
      window.clearInterval(fxTimer);
      fxTimer = null;
    }
  };
  const setFxTimer = (timerId: number | null) => {
    clearFxTimer();
    fxTimer = timerId;
  };

  let submitting = false;

  dialog.oncancel = (event) => {
    if (submitting) event.preventDefault();
  };
  dialog.onclose = () => {
    if (myGen === dialogGen) dialogGen += 1;
    clearFxTimer();
  };

  dialog.replaceChildren();

  const { title, subtitle } = buildTargetHeading(target);

  // Header (no eyebrow: clean heading + subtitle + close button)
  const head = createEl('div', 'psd2-pay-head');
  const headText = createEl('div');
  const h2 = createEl('h2', 'psd2-pay-title', title);
  h2.id = `${DIALOG_ID}-title`;
  const subP = createEl('p', 'psd2-pay-subtitle', subtitle);
  headText.append(h2, subP);

  const closeBtn = createEl('button', 'btn btn-ghost btn-small', 'Lukk');
  closeBtn.type = 'button';
  closeBtn.addEventListener('click', () => {
    if (!submitting) dialog.close();
  });
  head.append(headText, closeBtn);

  const body = createEl('div', 'psd2-pay-body');
  const errorBox = createEl('p', 'psd2-pay-notice psd2-pay-notice--err');
  errorBox.setAttribute('role', 'alert');
  errorBox.hidden = true;
  body.appendChild(errorBox);

  const setError = (msg: string | null) => {
    if (!msg) {
      errorBox.textContent = '';
      errorBox.hidden = true;
    } else {
      errorBox.textContent = msg;
      errorBox.hidden = false;
    }
  };

  // --- Step 1: Review --------------------------------------------------------
  const reviewStep = createEl('form');
  reviewStep.className = 'psd2-pay-step';
  reviewStep.noValidate = true;

  // Summary card
  const summaryBuilt = buildTargetSummaryCard(target);
  const { summaryCard, reviewTotalCurrency } = summaryBuilt;
  let { reviewTotalAmount } = summaryBuilt;
  const missingAccountInputs = new Map<
    number,
    { accountInput: HTMLInputElement; bicInput: HTMLInputElement }
  >();
  const ocrFallbackInputs = new Map<number, HTMLInputElement>();

  reviewStep.appendChild(summaryCard);

  // Transaction fee summary & explicit billing consent gate (when required)
  const feeBox = createEl('div', 'psd2-pay-fee-box');
  const feeMainLine = createEl('p', 'psd2-pay-fee-line');
  const feeSubLine = createEl('p', 'psd2-pay-fee-sub');
  feeBox.append(feeMainLine, feeSubLine);

  const refreshFeeSummary = (includeTax: boolean) => {
    const fs = readiness.feeStatus;
    const est = estimatePsd2TargetFee(target, fs, includeTax);
    feeMainLine.textContent = est.summaryText;
    feeSubLine.textContent = buildPsd2FeeScheduleLine(fs);
  };
  refreshFeeSummary(true);

  let feeConsentCheckbox: HTMLInputElement | null = null;
  let blockedByMissingBillingRole = false;
  let blockedByMissingFeeStatus = false;
  const feeRequired = Boolean(
    readiness.feeStatus?.fee_agreement_required ?? readiness.feeAgreementRequired ?? false,
  );
  const feeAccepted = Boolean(
    readiness.feeStatus?.accepted ?? readiness.feeAgreementAccepted ?? false,
  );
  const needsFeeConsent = feeRequired && !feeAccepted;
  if (needsFeeConsent && readiness.feeStatus) {
    if (readiness.canManageBilling) {
      const consentLbl = createEl('label', 'psd2-pay-check psd2-pay-fee-consent');
      feeConsentCheckbox = createEl('input');
      feeConsentCheckbox.type = 'checkbox';
      const domLbl = formatPsd2FeeRate(readiness.feeStatus.domestic_fee_nok);
      const payLbl = formatPsd2FeeRate(readiness.feeStatus.payroll_fee_nok);
      const intlLbl = formatPsd2FeeRate(readiness.feeStatus.international_fee_nok);
      const thrLbl = kroner(readiness.feeStatus.billing_threshold_nok);
      consentLbl.append(
        feeConsentCheckbox,
        createEl(
          'span',
          undefined,
          `Jeg har fullmakt og godtar betalingsgebyrer for PSD2-betalinger: ${domLbl} per innenlands betaling, ` +
            `${payLbl} per innenlands lønnstransaksjon og ${intlLbl} for utenlandsbetaling (eks. mva), ` +
            `fakturert månedlig når samlet beløp når ${thrLbl}.`,
        ),
      );
      feeBox.appendChild(consentLbl);
    } else {
      blockedByMissingBillingRole = true;
      const roleNote = createEl(
        'p',
        'psd2-pay-notice psd2-pay-notice--warn',
        'Selskapets eier må godta prisene for bankbetalinger under Innstillinger -> Tilkoblinger -> Bankintegrasjon før utgående PSD2-betalinger kan opprettes.',
      );
      feeBox.appendChild(roleNote);
    }
  } else if (needsFeeConsent && !readiness.feeStatus) {
    blockedByMissingFeeStatus = true;
    const missingNote = createEl('p', 'psd2-pay-notice psd2-pay-notice--warn');
    missingNote.append(
      document.createTextNode(
        t(
          'Kunne ikke hente gjeldende gebyravtale akkurat nå. Åpne ',
          'Could not load the active fee agreement right now. Open ',
        ),
      ),
    );
    const feeLink = createEl(
      'a',
      'psd2-gate-link',
      t('gebyravtalen for bankbetalinger', 'the bank payment fee agreement'),
    );
    feeLink.href = PSD2_FEE_AGREEMENT_HREF;
    missingNote.append(
      feeLink,
      document.createTextNode(
        t(' eller prøv igjen før du oppretter betalingen.', ' or try again before creating the payment.'),
      ),
    );
    feeBox.appendChild(missingNote);
  }
  reviewStep.appendChild(feeBox);

  // Missing supplier bank account inputs (e.g. foreign IBAN / FX bills)
  if (target.kind === 'supplier_invoices') {
    const missing = target.invoices.filter((i) => !i.supplier_bank_account);
    if (missing.length > 0) {
      const box = createEl('div', 'psd2-pay-missing-accts');
      box.appendChild(
        createEl(
          'p',
          undefined,
          'Følgende fakturaer mangler registrert kontonummer. Oppgi kontonummer eller IBAN (og eventuelt BIC for utland):',
        ),
      );
      for (const inv of missing) {
        const row = createEl('div', 'psd2-pay-field-grid');
        const acctField = createEl('div', 'psd2-pay-field');
        const acctId = `${DIALOG_ID}-acct-${inv.id}`;
        const acctLbl = createEl('label', undefined, `Kontonummer / IBAN (${inv.invoice_number})`);
        acctLbl.htmlFor = acctId;
        const acctInput = createEl('input');
        acctInput.id = acctId;
        acctInput.type = 'text';
        acctInput.required = true;
        acctInput.placeholder = inv.currency.toUpperCase() === 'NOK' ? '11 sifre' : 'IBAN';
        acctField.append(acctLbl, acctInput);

        const bicField = createEl('div', 'psd2-pay-field');
        const bicId = `${DIALOG_ID}-bic-${inv.id}`;
        const bicLbl = createEl('label', undefined, 'BIC / SWIFT (valgfritt)');
        bicLbl.htmlFor = bicId;
        const bicInput = createEl('input');
        bicInput.id = bicId;
        bicInput.type = 'text';
        bicInput.placeholder = 'F.eks. DEUTDEFF';
        bicField.append(bicLbl, bicInput);

        row.append(acctField, bicField);
        box.appendChild(row);
        missingAccountInputs.set(inv.id, { accountInput: acctInput, bicInput });
      }
      reviewStep.appendChild(box);
    }
  }

  // Inline OCR-rejection recovery box (shown only if the bank rejects KID/OCR on a supplier invoice)
  const ocrFallbackBox = createEl('div', 'psd2-pay-missing-accts');
  ocrFallbackBox.hidden = true;
  if (target.kind === 'supplier_invoices') {
    reviewStep.appendChild(ocrFallbackBox);
  }

  // Source connected account select
  const accountField = createEl('div', 'psd2-pay-field');
  const acctSelId = `${DIALOG_ID}-source-account`;
  const acctSelLabel = createEl('label', undefined, 'Fra bankkonto');
  acctSelLabel.htmlFor = acctSelId;
  const acctSelect = createEl('select');
  acctSelect.id = acctSelId;
  for (const acct of readiness.accounts) {
    const opt = document.createElement('option');
    opt.value = String(acct.id);
    opt.textContent = formatConnectedAccountOption(acct);
    if (readiness.defaultAccountId === acct.id) opt.selected = true;
    acctSelect.appendChild(opt);
  }
  accountField.append(acctSelLabel, acctSelect);
  reviewStep.appendChild(accountField);

  // Insufficient balance warning banner
  const balanceWarn = createEl('p', 'psd2-pay-notice psd2-pay-notice--warn');
  balanceWarn.setAttribute('role', 'status');
  balanceWarn.hidden = true;
  reviewStep.appendChild(balanceWarn);

  const selectedAccount = (): ConnectedBankAccount | undefined =>
    readiness.accounts.find((a) => String(a.id) === acctSelect.value);

  const refreshBalanceWarning = () => {
    const acct = selectedAccount();
    if (
      acct &&
      isAmountExceedingBalance(
        reviewTotalAmount,
        acct.available_balance,
        reviewTotalCurrency,
        acct.balance_currency || acct.currency,
      )
    ) {
      balanceWarn.textContent =
        `Samlet beløp (${formatMoneyWithCurrency(reviewTotalAmount, reviewTotalCurrency)}) ` +
        `overstiger disponibel saldo på valgt konto (${formatMoneyWithCurrency(acct.available_balance ?? '0.00', acct.balance_currency || acct.currency)}).`;
      balanceWarn.hidden = false;
    } else {
      balanceWarn.textContent = '';
      balanceWarn.hidden = true;
    }
  };
  acctSelect.addEventListener('change', refreshBalanceWarning);

  // Due date + SCA method row
  const optionsRow = createEl('div', 'psd2-pay-field-grid');

  const dueField = createEl('div', 'psd2-pay-field');
  const dueId = `${DIALOG_ID}-due-date`;
  const dueLabel = createEl(
    'label',
    undefined,
    target.kind === 'supplier_invoices' && target.invoices.length > 1
      ? 'Felles forfallsdato (valgfritt)'
      : 'Forfallsdato',
  );
  dueLabel.htmlFor = dueId;
  const dueInput = createEl('input');
  dueInput.id = dueId;
  dueInput.type = 'date';
  dueInput.min = todayLocalIso();
  if (target.kind === 'supplier_invoices') {
    dueInput.value =
      target.invoices.length === 1 ? defaultDueDateIso(target.invoices[0].due_date) : '';
  } else if (target.kind === 'payroll_run') {
    dueInput.value = defaultDueDateIso(target.payday);
  } else {
    dueInput.value = defaultDueDateIso(target.dueDate);
  }
  dueField.append(dueLabel, dueInput);

  const scaField = createEl('div', 'psd2-pay-field');
  const scaId = `${DIALOG_ID}-sca-method`;
  const scaLabel = createEl('label', undefined, 'BankID-metode');
  scaLabel.htmlFor = scaId;
  const scaSelect = createEl('select');
  scaSelect.id = scaId;
  const optRedirect = document.createElement('option');
  optRedirect.value = 'Redirect';
  optRedirect.textContent = 'BankID i nettleser';
  const optQr = document.createElement('option');
  optQr.value = 'Qr';
  optQr.textContent = 'QR-kode i mobilbank';
  scaSelect.append(optRedirect, optQr);
  scaField.append(scaLabel, scaSelect);

  optionsRow.append(dueField, scaField);
  reviewStep.appendChild(optionsRow);

  // Payroll-only forskuddstrekk options
  let taxCheckbox: HTMLInputElement | null = null;
  let taxKidInput: HTMLInputElement | null = null;
  if (target.kind === 'payroll_run' && parseOre(target.totalForskuddstrekk) > 0n) {
    const taxBox = createEl('div', 'psd2-pay-missing-accts');
    const checkLbl = createEl('label', 'psd2-pay-check');
    taxCheckbox = createEl('input');
    taxCheckbox.type = 'checkbox';
    taxCheckbox.checked = true;
    const checkSpan = createEl(
      'span',
      undefined,
      `Inkluder forskuddstrekk til Skatteetaten (${formatMoneyWithCurrency(target.totalForskuddstrekk)})`,
    );
    checkLbl.append(taxCheckbox, checkSpan);
    taxBox.appendChild(checkLbl);

    const kidField = createEl('div', 'psd2-pay-field');
    const kidId = `${DIALOG_ID}-tax-kid`;
    const kidLbl = createEl('label', undefined, 'KID for forskuddstrekk (valgfritt)');
    kidLbl.htmlFor = kidId;
    taxKidInput = createEl('input');
    taxKidInput.id = kidId;
    taxKidInput.type = 'text';
    taxKidInput.inputMode = 'numeric';
    taxKidInput.placeholder = 'Hentes fra skatteetaten.no ved behov';
    const kidHint = createEl(
      'small',
      undefined,
      'Forfallsdato for forskuddstrekk settes automatisk til neste norske virkedag etter lønnsutbetaling.',
    );
    kidField.append(kidLbl, taxKidInput, kidHint);
    taxBox.appendChild(kidField);

    taxCheckbox.addEventListener('change', () => {
      const checked = Boolean(taxCheckbox?.checked);
      kidField.hidden = !checked;
      const taxRowEl = summaryCard.querySelector<HTMLElement>('[data-role="payroll-tax-row"]');
      if (taxRowEl) taxRowEl.hidden = !checked;
      reviewTotalAmount = checked
        ? sumDecimalStrings([target.totalNet, target.totalForskuddstrekk])
        : target.totalNet;
      const totalAmtEl = summaryCard.querySelector<HTMLElement>(
        '[data-role="payroll-total-amount"]',
      );
      if (totalAmtEl) totalAmtEl.textContent = formatMoneyWithCurrency(reviewTotalAmount);
      refreshFeeSummary(checked);
      refreshBalanceWarning();
    });

    reviewStep.appendChild(taxBox);
  }

  refreshBalanceWarning();

  // Review action buttons
  const reviewActions = createEl('div', 'psd2-pay-actions');
  const cancelBtn = createEl('button', 'btn btn-ghost', 'Avbryt');
  cancelBtn.type = 'button';
  cancelBtn.addEventListener('click', () => {
    if (!submitting) dialog.close();
  });
  const initiateBtn = createEl('button', 'btn btn-primary', 'Opprett betaling i banken');
  initiateBtn.type = 'submit';
  if (blockedByMissingBillingRole || blockedByMissingFeeStatus) {
    initiateBtn.disabled = true;
  }
  reviewActions.append(cancelBtn, initiateBtn);
  reviewStep.appendChild(reviewActions);

  // --- Step 2: Initiation & BankID SCA ---------------------------------------
  const scaStep = createEl('div', 'psd2-pay-step');
  scaStep.hidden = true;

  const renderScaStep = (
    instructions: Psd2PaymentInstruction[],
    warnings: string[],
    timingNote: string | null,
    requiresSeparateSca: boolean,
  ) => {
    renderScaStepContent({
      dialog,
      reviewStep,
      scaStep,
      target,
      scaSelect,
      instructions,
      warnings,
      timingNote,
      requiresSeparateSca,
      setError,
      setFxTimer,
      clearFxTimer,
      isCurrent: isCurrentDialog,
    });
  };

  let ocrRetryBtn: HTMLButtonElement | null = null;

  const notifyInitiatedSafely = () => {
    if (!isTargetCompanyActive(target.companyId)) return;
    try {
      target.onInitiated?.();
    } catch {
      // Non-fatal: the payment instruction is already created in the bank.
    }
  };

  const submitReview = async (forceMessageFallback: boolean) => {
    if (submitting || initiationInFlight) return;
    setError(null);

    if (!isTargetCompanyActive(target.companyId)) {
      setError(
        t(
          'Aktivt selskap er endret. Last siden på nytt før du oppretter betalingen.',
          'The active company changed. Reload the page before creating the payment.',
        ),
      );
      return;
    }

    if (target.kind === 'supplier_invoices' && target.invoices.length === 0) {
      setError(t('Ingen leverandørfakturaer valgt for betaling.', 'No supplier invoices selected for payment.'));
      return;
    }

    const acct = selectedAccount();
    if (!acct) {
      setError('Velg en aktiv tilkoblet bankkonto først.');
      return;
    }

    const chosenDueDate = dueInput.value.trim() || null;

    // Validate required missing supplier bank account fields up front
    const creditorAccounts: Record<string, string> = {};
    const creditorBics: Record<string, string> = {};
    const invoiceById =
      target.kind === 'supplier_invoices'
        ? new Map(target.invoices.map((inv) => [inv.id, inv]))
        : null;
    for (const [invId, inputs] of missingAccountInputs.entries()) {
      const val = inputs.accountInput.value.trim();
      if (!val) {
        setError('Fyll inn manglende kontonummer eller IBAN før du oppretter betalingen.');
        inputs.accountInput.focus();
        return;
      }
      const invCountry = (invoiceById?.get(invId)?.country || 'NO').toUpperCase();
      const acctErr = validatePaymentAccountInput(val, invCountry);
      if (acctErr !== null) {
        setError(acctErr);
        inputs.accountInput.focus();
        return;
      }
      creditorAccounts[String(invId)] = val;
      const bicVal = inputs.bicInput.value.trim();
      if (bicVal) {
        if (!isValidBic(bicVal)) {
          setError(
            t(
              'BIC/SWIFT-koden må være 8 eller 11 tegn (f.eks. COBADEFFXXX).',
              'The BIC/SWIFT code must be 8 or 11 characters (e.g. COBADEFFXXX).',
            ),
          );
          inputs.bicInput.focus();
          return;
        }
        creditorBics[String(invId)] = bicVal.replace(/[\s.-]+/g, '').toUpperCase();
      }
    }

    if (target.kind === 'payroll_run' && taxCheckbox?.checked) {
      const rawTaxKid = taxKidInput?.value.trim() ?? '';
      if (rawTaxKid && !isValidKid(rawTaxKid)) {
        setError(
          t(
            'KID-nummeret har feil kontrollsiffer (MOD10/MOD11).',
            'The KID number has an invalid check digit (MOD10/MOD11).',
          ),
        );
        taxKidInput?.focus();
        return;
      }
    }

    const fallbackMessages: Record<string, string> = {};
    const fallbackInvoiceIds: number[] = [];
    if (forceMessageFallback && target.kind === 'supplier_invoices') {
      for (const [invId, msgInput] of ocrFallbackInputs.entries()) {
        const msgVal = msgInput.value.trim();
        if (!msgVal) {
          setError('Fyll inn betalingsmelding for hver faktura før du prøver igjen.');
          msgInput.focus();
          return;
        }
        fallbackMessages[String(invId)] = msgVal;
        fallbackInvoiceIds.push(invId);
      }
    }

    if (blockedByMissingBillingRole) {
      setError('Selskapets eier må godta betalingsgebyrene før utgående betalinger kan opprettes.');
      return;
    }

    if (blockedByMissingFeeStatus) {
      setError(
        t(
          'Gebyravtalen må hentes og godtas før utgående betalinger kan opprettes.',
          'The fee agreement must be loaded and accepted before creating outgoing payments.',
        ),
      );
      return;
    }

    if (feeConsentCheckbox && !feeConsentCheckbox.checked && !readiness.feeAgreementAccepted) {
      setError('Du må godta prisene for bankbetalinger før du kan opprette betalingen.');
      feeConsentCheckbox.focus();
      return;
    }

    submitting = true;
    initiationInFlight = true;
    initiateBtn.disabled = true;
    closeBtn.disabled = true;
    cancelBtn.disabled = true;
    initiateBtn.textContent = 'Oppretter betaling…';
    if (ocrRetryBtn) ocrRetryBtn.disabled = true;

    try {
      if (
        feeConsentCheckbox &&
        feeConsentCheckbox.checked &&
        readiness.feeStatus &&
        !readiness.feeAgreementAccepted
      ) {
        const updatedFeeStatus = await acceptPsd2FeeAgreement(
          target.companyId,
          readiness.feeStatus.terms_version,
        );
        readiness.feeStatus = updatedFeeStatus;
        readiness.feeAgreementAccepted = updatedFeeStatus.accepted;
      }

      if (target.kind === 'supplier_invoices') {
        const res: InitiatePsd2PaymentsResponse = await initiatePsd2SupplierInvoices(
          target.companyId,
          {
            supplier_invoice_ids: target.invoices.map((i) => i.id),
            creditor_accounts:
              Object.keys(creditorAccounts).length > 0 ? creditorAccounts : undefined,
            creditor_bics: Object.keys(creditorBics).length > 0 ? creditorBics : undefined,
            messages: Object.keys(fallbackMessages).length > 0 ? fallbackMessages : undefined,
            use_message_instead_of_kid:
              fallbackInvoiceIds.length > 0 ? fallbackInvoiceIds : undefined,
            due_date: chosenDueDate,
            connected_account_id: acct.id,
          },
        );
        notifyInitiatedSafely();
        if (!isCurrentDialog()) return;
        ocrFallbackBox.hidden = true;
        renderScaStep(res.instructions, res.warnings, null, false);
      } else if (target.kind === 'payroll_run') {
        const includeTax = taxCheckbox ? taxCheckbox.checked : false;
        const taxKid = includeTax ? taxKidInput?.value.trim() || null : null;
        const res: InitiatePsd2PayrollRunResponse = await initiatePsd2PayrollRun(
          target.companyId,
          target.runId,
          {
            due_date: chosenDueDate,
            include_forskuddstrekk: includeTax,
            forskuddstrekk_kid: taxKid,
            connected_account_id: acct.id,
          },
        );
        const created: Psd2PaymentInstruction[] = [];
        if (res.payroll_instruction) created.push(res.payroll_instruction);
        created.push(...res.international_instructions);
        if (res.forskuddstrekk_instruction) created.push(res.forskuddstrekk_instruction);
        notifyInitiatedSafely();
        if (!isCurrentDialog()) return;
        renderScaStep(created, res.warnings, res.timing_note, res.requires_separate_sca);
      } else if (target.kind === 'mva_filing') {
        const res: InitiatePsd2PaymentsResponse = await initiatePsd2MvaFiling(
          target.companyId,
          target.filingId,
          {
            due_date: chosenDueDate,
            connected_account_id: acct.id,
          },
        );
        notifyInitiatedSafely();
        if (!isCurrentDialog()) return;
        renderScaStep(res.instructions, res.warnings, null, false);
      } else {
        const res: InitiatePsd2PaymentsResponse = await initiatePsd2TaxClaim(target.companyId, {
          creditor_account: target.account,
          amount: target.amount,
          due_date: chosenDueDate || todayLocalIso(),
          kid: target.kid,
          description: target.title,
          purpose_code: target.purposeCode,
          connected_account_id: acct.id,
        });
        notifyInitiatedSafely();
        if (!isCurrentDialog()) return;
        renderScaStep(res.instructions, res.warnings, null, false);
      }
    } catch (err) {
      if (!isCurrentDialog()) return;
      setError(formatApiError(err));
      if (target.kind === 'supplier_invoices' && isOcrNotSupportedError(err)) {
        const refInvoices = target.invoices.filter((i) => Boolean(i.payment_reference?.trim()));
        const candidates = refInvoices.length > 0 ? refInvoices : target.invoices;
        ocrFallbackInputs.clear();
        ocrFallbackBox.replaceChildren();
        ocrFallbackBox.appendChild(
          createEl(
            'p',
            undefined,
            'Mottakerkontoen godtok ikke KID. Du kan sende betalingen med vanlig betalingsmelding i stedet:',
          ),
        );
        for (const inv of candidates) {
          const msgField = createEl('div', 'psd2-pay-field');
          const msgId = `${DIALOG_ID}-fallback-msg-${inv.id}`;
          const msgLbl = createEl('label', undefined, `Betalingsmelding (${inv.invoice_number})`);
          msgLbl.htmlFor = msgId;
          const msgInput = createEl('input');
          msgInput.id = msgId;
          msgInput.type = 'text';
          msgInput.maxLength = 140;
          msgInput.value = defaultSupplierFallbackMessage(inv.invoice_number);
          msgField.append(msgLbl, msgInput);
          ocrFallbackBox.appendChild(msgField);
          ocrFallbackInputs.set(inv.id, msgInput);
        }
        const retryBtn = createEl('button', 'btn btn-primary', 'Opprett med betalingsmelding i stedet');
        retryBtn.type = 'button';
        retryBtn.addEventListener('click', () => void submitReview(true));
        ocrRetryBtn = retryBtn;
        ocrFallbackBox.appendChild(retryBtn);
        ocrFallbackBox.hidden = false;
      }
    } finally {
      submitting = false;
      initiationInFlight = false;
      if (myGen === dialogGen) {
        initiateBtn.disabled = blockedByMissingBillingRole || blockedByMissingFeeStatus;
        closeBtn.disabled = false;
        cancelBtn.disabled = false;
        initiateBtn.textContent = 'Opprett betaling i banken';
        if (ocrRetryBtn) ocrRetryBtn.disabled = false;
      }
    }
  };

  // Submit Step 1 -> call matching workflow initiation endpoint
  reviewStep.addEventListener('submit', (event) => {
    event.preventDefault();
    void submitReview(false);
  });

  body.append(reviewStep, scaStep);
  dialog.append(head, body);

  if (!dialog.open) {
    dialog.showModal();
  }
}

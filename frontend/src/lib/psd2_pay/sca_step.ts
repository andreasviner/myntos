/**
 * Step 2 of the PSD2 payment modal: created instructions review, cross-border
 * FX countdown & binding terms, and BankID SCA approval launch.
 */

import {
  approvePsd2Payments,
  type ApprovePsd2PaymentsResponse,
  type Psd2PaymentInstruction,
} from '../api_bank_payments';
import { formatExchangeRateValue, isoDate } from '../format';
import { isSafeExternalUrl } from '../meldinger';
import {
  createEl,
  formatApiError,
  formatFxQuoteCountdown,
  formatMoneyWithCurrency,
  groupApprovalBatches,
  normalizePositiveIds,
  safeQrImageSrc,
  type Psd2PayTarget,
} from './helpers';
import { buildPsd2WorkflowCallbackUrl, savePsd2ReturnContext } from './return_state';

export interface RenderScaStepParams {
  dialog: HTMLDialogElement;
  reviewStep: HTMLElement;
  scaStep: HTMLElement;
  target: Psd2PayTarget;
  scaSelect: HTMLSelectElement;
  instructions: Psd2PaymentInstruction[];
  warnings: string[];
  timingNote: string | null;
  requiresSeparateSca: boolean;
  setError: (msg: string | null) => void;
  setFxTimer: (timerId: number | null) => void;
  clearFxTimer: () => void;
}

export function renderScaStepContent(params: RenderScaStepParams): void {
  const {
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
  } = params;

  clearFxTimer();
  scaStep.replaceChildren();
  setError(null);

  if (timingNote) {
    scaStep.appendChild(createEl('p', 'psd2-pay-notice psd2-pay-notice--info', timingNote));
  }

  for (const warn of warnings) {
    scaStep.appendChild(createEl('p', 'psd2-pay-notice psd2-pay-notice--warn', warn));
  }

  // Created instructions summary
  const createdCard = createEl('div', 'psd2-pay-summary');
  const createdList = createEl('ul', 'psd2-pay-summary-list');
  let earliestQuoteExpiry: string | null = null;

  for (const instr of instructions) {
    const li = createEl('li', 'psd2-pay-summary-item');
    const main = createEl('div', 'psd2-pay-summary-main');
    main.appendChild(createEl('strong', undefined, instr.creditor_name));
    const detailParts = [`Forfall ${isoDate(instr.due_date)}`, `Ref ${instr.end_to_end_id}`];
    if (instr.kid) {
      detailParts.push(`KID ${instr.kid}`);
    } else if (instr.message) {
      detailParts.push(`Melding: ${instr.message}`);
    }
    if (instr.kind === 'cross_border' && instr.exchange_rate) {
      detailParts.push(`Kurs ${formatExchangeRateValue(instr.exchange_rate)}`);
      if (instr.cost_amount) {
        detailParts.push(
          `Belastes ${formatMoneyWithCurrency(instr.cost_amount, instr.cost_currency || 'NOK')}`,
        );
      }
    }
    if (instr.status === 'Failed' && instr.error_detail) {
      detailParts.push(`Feil: ${instr.error_detail}`);
    }
    main.appendChild(createEl('small', undefined, detailParts.join(' · ')));
    li.append(
      main,
      createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(instr.amount, instr.currency)),
    );
    createdList.appendChild(li);

    if (instr.kind === 'cross_border' && instr.quote_expires_at) {
      if (!earliestQuoteExpiry || instr.quote_expires_at < earliestQuoteExpiry) {
        earliestQuoteExpiry = instr.quote_expires_at;
      }
    }
  }
  createdCard.appendChild(createdList);
  scaStep.appendChild(createdCard);

  const groups = groupApprovalBatches(instructions);
  let fxTermsCheckbox: HTMLInputElement | null = null;

  if (groups.hasCrossBorder) {
    const fxBox = createEl('div', 'psd2-pay-sca-box');
    if (earliestQuoteExpiry) {
      const countdownEl = createEl('p', 'psd2-pay-notice psd2-pay-notice--info');
      const updateCountdown = () => {
        const cd = formatFxQuoteCountdown(earliestQuoteExpiry);
        countdownEl.textContent = cd.label;
        if (cd.expired) {
          countdownEl.className = 'psd2-pay-notice psd2-pay-notice--err';
          clearFxTimer();
        }
      };
      updateCountdown();
      setFxTimer(window.setInterval(updateCountdown, 1000));
      fxBox.appendChild(countdownEl);
    }

    const fxLbl = createEl('label', 'psd2-pay-check');
    fxTermsCheckbox = createEl('input');
    fxTermsCheckbox.type = 'checkbox';
    fxLbl.append(
      fxTermsCheckbox,
      createEl(
        'span',
        undefined,
        'Jeg bekrefter at jeg inngår en bindende valutakursavtale med banken (kansellering kan medføre kursgebyr).',
      ),
    );
    fxBox.appendChild(fxLbl);
    scaStep.appendChild(fxBox);
  }

  const scaResultContainer = createEl('div', 'psd2-pay-sca-box');
  scaResultContainer.hidden = true;
  scaStep.appendChild(scaResultContainer);

  const preferredMethod = (scaSelect.value === 'Qr' ? 'Qr' : 'Redirect') as 'Redirect' | 'Qr';
  const allCreatedIds = normalizePositiveIds(
    instructions.filter((i) => i.status !== 'Failed').map((i) => i.id),
  );

  const triggerApproval = async (
    ids: number[],
    btn: HTMLButtonElement,
    originalLabel: string,
  ) => {
    setError(null);
    if (groups.hasCrossBorder && fxTermsCheckbox && !fxTermsCheckbox.checked) {
      setError('Bekreft den bindende valutakursavtalen før du godkjenner med BankID.');
      return;
    }
    btn.disabled = true;
    btn.textContent = 'Starter BankID…';
    try {
      const callbackUrl = buildPsd2WorkflowCallbackUrl(window.location.href, ids);
      const siblingIds = allCreatedIds.filter((id) => !ids.includes(id));
      const approved: ApprovePsd2PaymentsResponse = await approvePsd2Payments(target.companyId, {
        instruction_ids: ids,
        callback_url: callbackUrl,
        preferred_sca_method: preferredMethod,
        fx_terms_accepted: Boolean(fxTermsCheckbox?.checked),
      });
      scaResultContainer.replaceChildren();
      scaResultContainer.hidden = false;

      const qrSrc = safeQrImageSrc(approved.sca?.qr_image);
      const safeUrl =
        approved.sca?.url && isSafeExternalUrl(approved.sca.url) ? approved.sca.url : null;

      if (qrSrc) {
        scaResultContainer.appendChild(
          createEl(
            'p',
            'psd2-pay-notice psd2-pay-notice--info',
            'Skann QR-koden med bankappen for å godkjenne betalingen.',
          ),
        );
        const img = createEl('img', 'psd2-pay-qr');
        img.src = qrSrc;
        img.alt = 'QR-kode for BankID-godkjenning';
        scaResultContainer.appendChild(img);
      }

      if (safeUrl) {
        savePsd2ReturnContext(target.companyId, ids, siblingIds);
        scaResultContainer.appendChild(
          createEl(
            'p',
            'psd2-pay-notice psd2-pay-notice--info',
            'Sender deg videre til BankID-godkjenning. Hvis siden ikke åpner seg automatisk, bruk knappen under.',
          ),
        );
        const link = createEl('a', 'btn btn-primary', 'Åpne BankID-godkjenning');
        link.href = safeUrl;
        scaResultContainer.appendChild(link);
        // Same-tab navigation avoids async popup blockers on Chrome, Safari, and mobile;
        // callbackUrl returns the user back to this workflow page with a confirmation dialog.
        window.location.assign(safeUrl);
      } else if (!qrSrc) {
        scaResultContainer.appendChild(
          createEl(
            'p',
            'psd2-pay-notice psd2-pay-notice--info',
            'Betalingen er sendt til banken for godkjenning. Følg status under Bankintegrasjon.',
          ),
        );
      }
      btn.textContent = 'Start BankID på nytt';
    } catch (err) {
      setError(formatApiError(err));
      btn.textContent = originalLabel;
    } finally {
      btn.disabled = false;
    }
  };

  const actions = createEl('div', 'psd2-pay-actions');
  const trackLink = createEl(
    'a',
    'psd2-pay-footer-link',
    'Følg status og bokfør under Bankintegrasjon',
  );
  trackLink.href = '/organisasjon/#bankintegrasjon';
  actions.appendChild(trackLink);

  if (requiresSeparateSca && groups.payrollIds.length > 0 && groups.otherIds.length > 0) {
    const payrollBtn = createEl('button', 'btn btn-primary', 'Godkjenn lønn med BankID');
    payrollBtn.type = 'button';
    payrollBtn.addEventListener('click', () =>
      void triggerApproval(groups.payrollIds, payrollBtn, 'Godkjenn lønn med BankID'),
    );

    const otherLabel =
      target.kind === 'payroll_run'
        ? 'Godkjenn forskuddstrekk / utland med BankID'
        : 'Godkjenn øvrige betalinger med BankID';
    const otherBtn = createEl('button', 'btn btn-ghost', otherLabel);
    otherBtn.type = 'button';
    otherBtn.addEventListener('click', () =>
      void triggerApproval(groups.otherIds, otherBtn, otherLabel),
    );
    actions.append(payrollBtn, otherBtn);
  } else {
    const allIds = [...groups.payrollIds, ...groups.otherIds];
    if (allIds.length > 0) {
      const approveBtn = createEl('button', 'btn btn-primary', 'Godkjenn med BankID');
      approveBtn.type = 'button';
      approveBtn.addEventListener('click', () =>
        void triggerApproval(allIds, approveBtn, 'Godkjenn med BankID'),
      );
      actions.appendChild(approveBtn);
    }
  }

  const doneBtn = createEl('button', 'btn btn-ghost', 'Lukk');
  doneBtn.type = 'button';
  doneBtn.addEventListener('click', () => dialog.close());
  actions.appendChild(doneBtn);
  scaStep.appendChild(actions);

  reviewStep.hidden = true;
  scaStep.hidden = false;
}

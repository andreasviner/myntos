/**
 * Pre-payment fee-agreement gate and per-payment cost confirmation `<dialog>`.
 */

import { kroner } from '../format';
import { loadSession } from '../session';
import {
  buildPsd2FeeConfirmMessage,
  createEl,
  formatPsd2FeeRate,
  GATE_DIALOG_ID,
  isPsd2FeeConfirmHidden,
  persistPsd2FeeConfirmHidden,
  PSD2_FEE_AGREEMENT_HREF,
  type Psd2EntryGateOptions,
} from './helpers';

let gateSeq = 0;
let activeGateCancel: (() => void) | null = null;

function cancelActiveGate(): void {
  const cancel = activeGateCancel;
  activeGateCancel = null;
  cancel?.();
}

function getOrCreateGateDialog(): HTMLDialogElement {
  const existing = document.getElementById(GATE_DIALOG_ID);
  if (existing instanceof HTMLDialogElement) return existing;
  const dlg = document.createElement('dialog');
  dlg.id = GATE_DIALOG_ID;
  dlg.className = 'psd2-pay-dialog psd2-gate-dialog';
  dlg.setAttribute('aria-labelledby', `${GATE_DIALOG_ID}-title`);
  document.body.appendChild(dlg);
  return dlg;
}

/**
 * Shared pre-payment gate & cost-confirmation dialog shown when initiating a
 * direct PSD2 payment (from `/innkommende/` or any other workflow page):
 *
 * 1. If the company has NOT accepted the PSD2 payment fee agreement yet (and
 *    one is required), displays a modal explaining that paying through Myntos
 *    carries a per-transaction fee (live `.env` rates) with a direct link to
 *    `/organisasjon/#bankgebyr`, and resolves `false`.
 * 2. If the fee agreement IS accepted (or not required in sandbox), checks the
 *    user's "Ikke vis denne igjen" preference. Unless hidden, displays the
 *    confirmation popup showing `{amount} + {fee}` with `"Ja"`, `"Avbryt"`,
 *    and `"Ikke vis denne igjen"`.
 */
export async function confirmPsd2PaymentEntry(
  options: Psd2EntryGateOptions,
): Promise<boolean> {
  const mySeq = ++gateSeq;
  cancelActiveGate();

  const { readiness } = options;
  const feeStatus = readiness.feeStatus;
  const feeRequired = Boolean(
    feeStatus?.fee_agreement_required ?? readiness.feeAgreementRequired ?? false,
  );
  const feeAccepted = Boolean(
    feeStatus?.accepted ?? readiness.feeAgreementAccepted ?? false,
  );

  // Branch 1: Fee agreement is required but not accepted -> show link popup and stop.
  if (feeRequired && !feeAccepted) {
    return await new Promise<boolean>((resolve) => {
      const dialog = getOrCreateGateDialog();
      let settled = false;
      const finish = (value: boolean) => {
        if (settled) return;
        settled = true;
        if (activeGateCancel === cancelThis) activeGateCancel = null;
        resolve(value);
      };
      const cancelThis = () => {
        finish(false);
        if (dialog.open) dialog.close();
      };
      activeGateCancel = cancelThis;

      dialog.onclose = () => finish(false);
      dialog.onclick = (event) => {
        if (event.target === dialog) dialog.close();
      };
      dialog.replaceChildren();

      const head = createEl('div', 'psd2-pay-head');
      const headText = createEl('div');
      const h2 = createEl(
        'h2',
        'psd2-pay-title',
        'Betaling via Myntos krever gebyravtale',
      );
      h2.id = `${GATE_DIALOG_ID}-title`;
      headText.append(h2);

      const closeBtn = createEl('button', 'btn btn-ghost btn-small', 'Lukk');
      closeBtn.type = 'button';
      closeBtn.addEventListener('click', () => dialog.close());
      head.append(headText, closeBtn);

      const body = createEl('div', 'psd2-pay-body');

      const lead = createEl('p', 'psd2-gate-lead');
      lead.append(
        document.createTextNode(
          'Å betale direkte gjennom Myntos koster et transaksjonsgebyr per gjennomført betaling. Du må først godta ',
        ),
      );
      const inlineLink = createEl('a', 'psd2-gate-link', 'gebyravtalen for bankbetalinger');
      inlineLink.href = PSD2_FEE_AGREEMENT_HREF;
      lead.append(
        inlineLink,
        document.createTextNode(' før du kan betale direkte fra Myntos.'),
      );
      body.appendChild(lead);

      const feeBox = createEl('div', 'psd2-pay-fee-box');
      const domStr = formatPsd2FeeRate(feeStatus?.domestic_fee_nok ?? '2.50');
      const payStr = formatPsd2FeeRate(feeStatus?.payroll_fee_nok ?? '5.00');
      const intlStr = formatPsd2FeeRate(feeStatus?.international_fee_nok ?? '0.00');
      const thrStr = kroner(feeStatus?.billing_threshold_nok ?? '100.00');

      const rateList = createEl('ul', 'psd2-gate-rates');
      const addRate = (label: string, value: string) => {
        const li = createEl('li');
        li.append(createEl('span', undefined, label), createEl('strong', 'psd2-pay-amount', value));
        rateList.appendChild(li);
      };
      addRate('Innenlands betaling (eks. mva)', domStr);
      addRate('Innenlands lønn per ansatt (eks. mva)', payStr);
      addRate('Utenlandsbetaling', intlStr);
      feeBox.append(
        rateList,
        createEl(
          'p',
          'psd2-pay-fee-sub',
          `Påløpte gebyrer samles opp og faktureres månedlig først når samlet beløp når ${thrStr} eks. mva.`,
        ),
      );
      body.appendChild(feeBox);

      if (readiness.canManageBilling === false) {
        body.appendChild(
          createEl(
            'p',
            'psd2-pay-notice psd2-pay-notice--warn',
            'Bare selskapets eier kan godta gebyravtalen under Innstillinger -> Tilkoblinger -> Bankintegrasjon.',
          ),
        );
      }

      const actions = createEl('div', 'psd2-pay-actions');
      const dismissBtn = createEl('button', 'btn btn-ghost', 'Lukk');
      dismissBtn.type = 'button';
      dismissBtn.addEventListener('click', () => dialog.close());

      const goLink = createEl('a', 'btn btn-primary', 'Gå til gebyravtale');
      goLink.href = PSD2_FEE_AGREEMENT_HREF;
      actions.append(dismissBtn, goLink);
      body.appendChild(actions);

      dialog.append(head, body);
      if (!dialog.open) dialog.showModal();
    });
  }

  // Branch 2: Fee agreement is accepted (or not required) -> check user's "don't show again" pref.
  const sessionUser = readiness.user ?? (await loadSession().catch(() => null))?.user ?? null;
  if (mySeq !== gateSeq) {
    return false;
  }
  if (isPsd2FeeConfirmHidden(sessionUser)) {
    return true;
  }

  return await new Promise<boolean>((resolve) => {
    const dialog = getOrCreateGateDialog();
    let settled = false;
    const finish = (value: boolean) => {
      if (settled) return;
      settled = true;
      if (activeGateCancel === cancelThis) activeGateCancel = null;
      resolve(value);
    };
    const cancelThis = () => {
      finish(false);
      if (dialog.open) dialog.close();
    };
    activeGateCancel = cancelThis;

    dialog.onclose = () => finish(false);
    dialog.onclick = (event) => {
      if (event.target === dialog) dialog.close();
    };
    dialog.replaceChildren();

    const head = createEl('div', 'psd2-pay-head');
    const headText = createEl('div');
    const h2 = createEl('h2', 'psd2-pay-title', 'Bekreft betaling via Myntos');
    h2.id = `${GATE_DIALOG_ID}-title`;
    headText.append(h2);

    const closeBtn = createEl('button', 'btn btn-ghost btn-small', 'Lukk');
    closeBtn.type = 'button';
    closeBtn.addEventListener('click', () => dialog.close());
    head.append(headText, closeBtn);

    const body = createEl('div', 'psd2-pay-body');
    const lead = createEl(
      'p',
      'psd2-gate-lead',
      buildPsd2FeeConfirmMessage(
        options.amountDisplay,
        options.feeExclVat,
        options.feeExclVatOre,
      ),
    );
    body.appendChild(lead);

    if (options.breakdownNote) {
      body.appendChild(createEl('p', 'psd2-pay-fee-sub', options.breakdownNote));
    }

    const dontShowLbl = createEl('label', 'psd2-pay-check');
    const dontShowInput = createEl('input');
    dontShowInput.type = 'checkbox';
    dontShowInput.id = `${GATE_DIALOG_ID}-dont-show`;
    dontShowLbl.append(dontShowInput, createEl('span', undefined, 'Ikke vis denne igjen'));
    body.appendChild(dontShowLbl);

    const actions = createEl('div', 'psd2-pay-actions');
    const cancelBtn = createEl('button', 'btn btn-ghost', 'Avbryt');
    cancelBtn.type = 'button';
    cancelBtn.addEventListener('click', () => dialog.close());

    const yesBtn = createEl('button', 'btn btn-primary', options.confirmLabel ?? 'Ja');
    yesBtn.type = 'button';
    yesBtn.addEventListener('click', () => {
      if (dontShowInput.checked) {
        persistPsd2FeeConfirmHidden(sessionUser, readiness);
      }
      finish(true);
      dialog.close();
    });

    actions.append(cancelBtn, yesBtn);
    body.appendChild(actions);

    dialog.append(head, body);
    if (!dialog.open) dialog.showModal();
  });
}

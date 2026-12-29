/**
 * Native `<dialog>` confirmation modal for posting a payroll run
 * («Bokfør lønnskjøring») and deleting an unposted draft («Slett utkast»).
 *
 * Replaces immediate 1-click actions with a calm summary displaying period,
 * net pay, and withholding tax before executing the mutation.
 */

import { ApiError } from '../api';
import type { ExtendedPayrollRun } from '../api_hr';
import { el, setStatus, show } from '../dom';
import { kroner } from '../format';
import { isEnglish, t } from '../i18n';
import { formatPeriodLabel, formatPeriodLabelEn } from '../lonn';

export type PayrollRunConfirmAction = 'post' | 'delete';

export interface PayrollRunConfirmDetails {
  title: string;
  lead: string;
  confirmLabel: string;
  busyLabel: string;
  isDestructive: boolean;
  periodLabel: string;
  netPayDisplay: string;
  withholdingDisplay: string;
}

export function buildRunConfirmDetails(
  action: PayrollRunConfirmAction,
  run: Pick<ExtendedPayrollRun, 'year' | 'month' | 'total_net' | 'total_forskuddstrekk'>,
  english = isEnglish(),
): PayrollRunConfirmDetails {
  const periodLabel = english
    ? formatPeriodLabelEn(run.year, run.month)
    : formatPeriodLabel(run.year, run.month);
  const netPayDisplay = kroner(run.total_net);
  const withholdingDisplay = kroner(run.total_forskuddstrekk);
  if (action === 'post') {
    return {
      title: english ? 'Post payroll run' : 'Bokfør lønnskjøring',
      lead: english
        ? 'A posted payroll run cannot be edited or deleted, only reversed with a written reason. Verify the amounts before posting.'
        : 'En bokført lønnskjøring kan ikke endres eller slettes, bare reverseres med skriftlig begrunnelse. Kontroller beløpene før du bokfører.',
      confirmLabel: english ? 'Post payroll run' : 'Bokfør lønnskjøring',
      busyLabel: english ? 'Posting …' : 'Bokfører …',
      isDestructive: false,
      periodLabel,
      netPayDisplay,
      withholdingDisplay,
    };
  }
  return {
    title: english ? 'Delete payroll draft' : 'Slett utkast til lønnskjøring',
    lead: english
      ? 'The draft will be deleted and any linked travel claims will be released. The general ledger is not affected.'
      : 'Utkastet slettes, og eventuelle tilknyttede reiseregninger frigjøres. Regnskapet påvirkes ikke.',
    confirmLabel: english ? 'Delete draft' : 'Slett utkast',
    busyLabel: english ? 'Deleting …' : 'Sletter …',
    isDestructive: true,
    periodLabel,
    netPayDisplay,
    withholdingDisplay,
  };
}

export interface RunConfirmDialogController {
  open(
    action: PayrollRunConfirmAction,
    run: ExtendedPayrollRun,
    onConfirm: () => Promise<void>,
  ): void;
}

export function createRunConfirmDialog(): RunConfirmDialogController {
  const dialog = el<HTMLDialogElement>('#payroll-run-confirm-dialog');
  const titleEl = el<HTMLHeadingElement>('#run-confirm-title');
  const leadEl = el<HTMLParagraphElement>('#run-confirm-lead');
  const periodEl = el<HTMLElement>('#run-confirm-period');
  const netEl = el<HTMLElement>('#run-confirm-net');
  const taxEl = el<HTMLElement>('#run-confirm-tax');
  const statusEl = el<HTMLParagraphElement>('#run-confirm-status');
  const closeBtn = el<HTMLButtonElement>('#run-confirm-close');
  const cancelBtn = el<HTMLButtonElement>('#run-confirm-cancel');
  const submitBtn = el<HTMLButtonElement>('#run-confirm-submit');

  let pendingHandler: (() => Promise<void>) | null = null;
  let pendingDetails: PayrollRunConfirmDetails | null = null;
  let busy = false;

  function resetState(): void {
    pendingHandler = null;
    pendingDetails = null;
    busy = false;
    submitBtn.disabled = false;
    cancelBtn.disabled = false;
    closeBtn.disabled = false;
    setStatus(statusEl, '');
  }

  dialog.addEventListener('close', resetState);
  dialog.addEventListener('cancel', (ev) => {
    if (busy) ev.preventDefault();
  });

  closeBtn.addEventListener('click', () => {
    if (!busy) dialog.close();
  });
  cancelBtn.addEventListener('click', () => {
    if (!busy) dialog.close();
  });

  submitBtn.addEventListener('click', () => {
    if (busy || !pendingHandler || !pendingDetails) return;
    const handler = pendingHandler;
    const details = pendingDetails;
    busy = true;
    submitBtn.disabled = true;
    cancelBtn.disabled = true;
    closeBtn.disabled = true;
    submitBtn.textContent = details.busyLabel;
    setStatus(statusEl, '');
    void handler()
      .then(() => {
        busy = false;
        dialog.close();
      })
      .catch((err: unknown) => {
        busy = false;
        submitBtn.disabled = false;
        cancelBtn.disabled = false;
        closeBtn.disabled = false;
        submitBtn.textContent = details.confirmLabel;
        setStatus(
          statusEl,
          err instanceof ApiError
            ? err.message
            : t(
                'Klarte ikke å fullføre handlingen. Prøv igjen.',
                'Could not complete the action. Please try again.',
              ),
        );
      });
  });

  return {
    open(
      action: PayrollRunConfirmAction,
      run: ExtendedPayrollRun,
      onConfirm: () => Promise<void>,
    ): void {
      if (busy) return;
      resetState();
      const details = buildRunConfirmDetails(action, run);
      pendingHandler = onConfirm;
      pendingDetails = details;
      titleEl.textContent = details.title;
      leadEl.textContent = details.lead;
      periodEl.textContent = details.periodLabel;
      netEl.textContent = details.netPayDisplay;
      taxEl.textContent = details.withholdingDisplay;
      submitBtn.textContent = details.confirmLabel;
      submitBtn.className = details.isDestructive
        ? 'btn btn-fare btn-small'
        : 'btn btn-primary btn-small';
      setStatus(statusEl, '');
      show(statusEl, false);
      if (!dialog.open) {
        dialog.showModal();
      }
      cancelBtn.focus();
    },
  };
}

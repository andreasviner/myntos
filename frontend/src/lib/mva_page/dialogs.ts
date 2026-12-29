/**
 * Native `<dialog>` controllers for `/mva/`:
 * - Undoing a «Sendt fra et annet program» mark (including optional settlement
 *   voucher reversal so the user is never surprised by a leftover 2740 entry).
 * - Confirming bulk «Merk som sendt fra annet program» actions without
 *   `window.confirm()`.
 */

import { el, show } from '../dom';
import { t } from '../i18n';

export interface WithdrawElsewhereDialogInput {
  periodLabel: string;
  hasActiveSettlement: boolean;
  settlementVoucherNo: string | null;
  yearClosed: boolean;
}

export interface WithdrawElsewhereDialogResult {
  confirmed: boolean;
  reverseSettlement: boolean;
}

export interface MarkElsewhereDialogInput {
  title: string;
  body: string;
  confirmLabel: string;
}

/**
 * Opens the native `<dialog id="elsewhere-withdraw-dialog">` for undoing a
 * «filed elsewhere» mark and resolves with the user's choice.
 */
export function openWithdrawElsewhereDialog(
  input: WithdrawElsewhereDialogInput,
): Promise<WithdrawElsewhereDialogResult> {
  const dialog = el<HTMLDialogElement>('#elsewhere-withdraw-dialog');
  const periodEl = el<HTMLElement>('#withdraw-elsewhere-period');
  const introEl = el<HTMLParagraphElement>('#withdraw-elsewhere-intro');
  const settlementBox = el<HTMLElement>('#withdraw-elsewhere-settlement-box');
  const settlementText = el<HTMLParagraphElement>('#withdraw-elsewhere-settlement-text');
  const reverseWrap = el<HTMLLabelElement>('#withdraw-elsewhere-reverse-wrap');
  const reverseBox = el<HTMLInputElement>('#withdraw-elsewhere-reverse');
  const closedNote = el<HTMLParagraphElement>('#withdraw-elsewhere-closed-note');
  const closeBtn = el<HTMLButtonElement>('#withdraw-elsewhere-close');
  const cancelBtn = el<HTMLButtonElement>('#withdraw-elsewhere-cancel');
  const confirmBtn = el<HTMLButtonElement>('#withdraw-elsewhere-confirm');

  periodEl.textContent = input.periodLabel;
  introEl.textContent = t(
    'Merkingen som sendt fra annet program fjernes, slik at terminen kan kontrolleres og sendes fra Myntos.',
    'The "filed from another program" mark will be removed so the period can be validated and submitted from Myntos.',
  );

  reverseBox.checked = false;
  show(settlementBox, input.hasActiveSettlement);
  if (input.hasActiveSettlement) {
    settlementText.textContent = input.settlementVoucherNo
      ? t(
          `Oppgjørsbilag ${input.settlementVoucherNo} er bokført i regnskapet for denne terminen. Hvis du bare angrer merkingen, blir oppgjørsbilaget stående på konto 2740.`,
          `Settlement voucher ${input.settlementVoucherNo} is posted in the ledger for this period. If you only undo the mark, the settlement voucher remains on account 2740.`,
        )
      : t(
          'Et mva-oppgjørsbilag er bokført i regnskapet for denne terminen. Hvis du bare angrer merkingen, blir oppgjørsbilaget stående på konto 2740.',
          'A VAT settlement voucher is posted in the ledger for this period. If you only undo the mark, the settlement voucher remains on account 2740.',
        );
    show(reverseWrap, !input.yearClosed);
    show(closedNote, input.yearClosed);
    if (input.yearClosed) {
      closedNote.textContent = t(
        'Regnskapsåret er avsluttet, så oppgjørsbilaget kan ikke reverseres her og blir stående slik det er bokført.',
        'This financial year is closed, so the settlement voucher cannot be reversed here and will remain as posted.',
      );
    }
  } else {
    show(reverseWrap, false);
    show(closedNote, false);
  }

  if (dialog.open) dialog.close();

  return new Promise<WithdrawElsewhereDialogResult>((resolve) => {
    let settled = false;

    const finish = (confirmed: boolean): void => {
      if (settled) return;
      settled = true;
      const reverseSettlement = confirmed && input.hasActiveSettlement && !input.yearClosed && reverseBox.checked;
      cleanup();
      if (dialog.open) dialog.close();
      resolve({ confirmed, reverseSettlement });
    };

    const onConfirm = (): void => finish(true);
    const onCancel = (): void => finish(false);
    const onNativeCancel = (event: Event): void => {
      event.preventDefault();
      finish(false);
    };
    const onNativeClose = (): void => finish(false);
    const onBackdrop = (event: MouseEvent): void => {
      if (event.target === dialog) finish(false);
    };

    const cleanup = (): void => {
      confirmBtn.removeEventListener('click', onConfirm);
      cancelBtn.removeEventListener('click', onCancel);
      closeBtn.removeEventListener('click', onCancel);
      dialog.removeEventListener('cancel', onNativeCancel);
      dialog.removeEventListener('close', onNativeClose);
      dialog.removeEventListener('click', onBackdrop);
    };

    confirmBtn.addEventListener('click', onConfirm);
    cancelBtn.addEventListener('click', onCancel);
    closeBtn.addEventListener('click', onCancel);
    dialog.addEventListener('cancel', onNativeCancel);
    dialog.addEventListener('close', onNativeClose);
    dialog.addEventListener('click', onBackdrop);

    dialog.showModal();
    if (input.hasActiveSettlement && !input.yearClosed) {
      reverseBox.focus();
    } else {
      confirmBtn.focus();
    }
  });
}

/**
 * Opens the native `<dialog id="mva-mark-elsewhere-dialog">` used to confirm
 * bulk «Merk som sendt fra annet program» actions without `window.confirm()`.
 */
export function openMarkElsewhereDialog(input: MarkElsewhereDialogInput): Promise<boolean> {
  const dialog = el<HTMLDialogElement>('#mva-mark-elsewhere-dialog');
  const titleEl = el<HTMLElement>('#mark-elsewhere-dialog-title');
  const bodyEl = el<HTMLParagraphElement>('#mark-elsewhere-dialog-body');
  const closeBtn = el<HTMLButtonElement>('#mark-elsewhere-dialog-close');
  const cancelBtn = el<HTMLButtonElement>('#mark-elsewhere-dialog-cancel');
  const confirmBtn = el<HTMLButtonElement>('#mark-elsewhere-dialog-confirm');

  titleEl.textContent = input.title;
  bodyEl.textContent = input.body;
  confirmBtn.textContent = input.confirmLabel;

  if (dialog.open) dialog.close();

  return new Promise<boolean>((resolve) => {
    let settled = false;

    const finish = (confirmed: boolean): void => {
      if (settled) return;
      settled = true;
      cleanup();
      if (dialog.open) dialog.close();
      resolve(confirmed);
    };

    const onConfirm = (): void => finish(true);
    const onCancel = (): void => finish(false);
    const onNativeCancel = (event: Event): void => {
      event.preventDefault();
      finish(false);
    };
    const onNativeClose = (): void => finish(false);
    const onBackdrop = (event: MouseEvent): void => {
      if (event.target === dialog) finish(false);
    };

    const cleanup = (): void => {
      confirmBtn.removeEventListener('click', onConfirm);
      cancelBtn.removeEventListener('click', onCancel);
      closeBtn.removeEventListener('click', onCancel);
      dialog.removeEventListener('cancel', onNativeCancel);
      dialog.removeEventListener('close', onNativeClose);
      dialog.removeEventListener('click', onBackdrop);
    };

    confirmBtn.addEventListener('click', onConfirm);
    cancelBtn.addEventListener('click', onCancel);
    closeBtn.addEventListener('click', onCancel);
    dialog.addEventListener('cancel', onNativeCancel);
    dialog.addEventListener('close', onNativeClose);
    dialog.addEventListener('click', onBackdrop);

    dialog.showModal();
    confirmBtn.focus();
  });
}

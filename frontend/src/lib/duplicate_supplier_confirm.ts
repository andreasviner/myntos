/**
 * Native `<dialog>` confirmation helper for `409 duplicate_supplier_invoice`.
 *
 * Shared across `/innkommende/` (e-mail and EHF supplier invoices) and
 * `/leverandorfaktura/` so users who hit the duplicate-invoice-number guard on
 * account 2400 can explicitly confirm (`allow_duplicate: true`) or cancel
 * without silently double-booking or losing their entered form state.
 *
 * Uses the globally styled `.psd2-pay-dialog.psd2-gate-dialog` rules from
 * `src/styles/feedback-dialog.css` and writes strictly via `textContent`.
 */

import { ApiError } from './api';
import { t } from './i18n';

const DIALOG_ID = 'duplicate-supplier-confirm-dialog';

/** True when an error is the backend's 409 `duplicate_supplier_invoice` guard. */
export function isDuplicateSupplierInvoiceError(error: unknown): error is ApiError {
  return error instanceof ApiError && error.code === 'duplicate_supplier_invoice';
}

function getOrCreateDialog(): HTMLDialogElement {
  const existing = document.getElementById(DIALOG_ID);
  if (existing instanceof HTMLDialogElement) return existing;
  const dlg = document.createElement('dialog');
  dlg.id = DIALOG_ID;
  dlg.className = 'psd2-pay-dialog psd2-gate-dialog';
  dlg.setAttribute('aria-labelledby', `${DIALOG_ID}-title`);
  document.body.appendChild(dlg);
  return dlg;
}

/**
 * Ask the user whether to post a supplier invoice or credit note whose invoice
 * number is already active on the same supplier (`allow_duplicate: true`).
 *
 * Resolves `true` only when the user explicitly clicks «Bokfør likevel»;
 * Escape, backdrop click, «Lukk», and «Avbryt» all resolve `false`.
 */
export async function confirmDuplicateSupplierInvoice(detailMessage: string): Promise<boolean> {
  return await new Promise<boolean>((resolve) => {
    const dialog = getOrCreateDialog();
    // If a previous confirmation dialog is still open (e.g. rapid multi-action),
    // close it first so its existing `onclose` handler settles its caller to
    // `false` before we overwrite handlers and mount the new prompt.
    if (dialog.open) {
      dialog.close();
    }
    let settled = false;
    const cleanup = (): void => {
      dialog.onclose = null;
      dialog.onclick = null;
      dialog.replaceChildren();
    };
    const finish = (confirmed: boolean): void => {
      if (settled) return;
      settled = true;
      resolve(confirmed);
    };

    dialog.onclose = () => {
      cleanup();
      finish(false);
    };
    dialog.onclick = (event) => {
      if (event.target === dialog) dialog.close();
    };
    dialog.replaceChildren();

    const head = document.createElement('div');
    head.className = 'psd2-pay-head';

    const title = document.createElement('h2');
    title.className = 'psd2-pay-title';
    title.id = `${DIALOG_ID}-title`;
    title.textContent = t(
      'Fakturanummeret er allerede registrert',
      'This invoice number is already registered',
    );

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'btn btn-ghost btn-small';
    closeBtn.textContent = t('Lukk', 'Close');
    closeBtn.addEventListener('click', () => dialog.close());
    head.append(title, closeBtn);

    const body = document.createElement('div');
    body.className = 'psd2-pay-body';

    const notice = document.createElement('p');
    notice.className = 'psd2-pay-notice psd2-pay-notice--warn';
    notice.setAttribute('data-no-translate', '');
    notice.textContent = detailMessage;

    const hint = document.createElement('p');
    hint.className = 'psd2-gate-lead';
    hint.textContent = t(
      'Kontroller at du ikke bokfører den samme fakturaen to ganger. Bekreft bare hvis leverandøren faktisk har brukt samme fakturanummer på et annet bilag.',
      'Check that you are not posting the same invoice twice. Only confirm if the supplier actually reused the same invoice number on a separate bill.',
    );

    const actions = document.createElement('div');
    actions.className = 'psd2-pay-actions';

    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'btn btn-ghost';
    cancelBtn.textContent = t('Avbryt', 'Cancel');
    cancelBtn.addEventListener('click', () => dialog.close());

    const confirmBtn = document.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'btn btn-primary';
    confirmBtn.textContent = t('Bokfør likevel', 'Post anyway');
    confirmBtn.addEventListener('click', () => {
      finish(true);
      if (dialog.open) dialog.close();
      else cleanup();
    });

    actions.append(cancelBtn, confirmBtn);
    body.append(notice, hint, actions);
    dialog.append(head, body);

    if (!dialog.open) dialog.showModal();
    cancelBtn.focus();
  });
}

export type DuplicateConfirmedResult<T> =
  | { status: 'posted'; value: T }
  | { status: 'cancelled' };

/**
 * Run a supplier-invoice posting request; if the backend refuses with
 * `409 duplicate_supplier_invoice`, prompt the user and retry once with
 * `allow_duplicate: true` only after explicit confirmation.
 */
export async function postWithDuplicateConfirm<T>(
  post: (allowDuplicate: boolean) => Promise<T>,
  confirm: (detailMessage: string) => Promise<boolean> = confirmDuplicateSupplierInvoice,
): Promise<DuplicateConfirmedResult<T>> {
  try {
    return { status: 'posted', value: await post(false) };
  } catch (error: unknown) {
    if (!isDuplicateSupplierInvoiceError(error)) throw error;
    const confirmed = await confirm(error.message);
    if (!confirmed) return { status: 'cancelled' };
    return { status: 'posted', value: await post(true) };
  }
}

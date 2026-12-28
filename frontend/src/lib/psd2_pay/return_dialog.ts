/**
 * Post-BankID approval return confirmation `<dialog>` shown over any workflow
 * page after `?bank_flow=approve` returns from the bank.
 */

import {
  approvePsd2Payments,
  bookPsd2PaymentInstruction,
  getPsd2PaymentStatus,
  listPsd2Payments,
  type Psd2PaymentInstruction,
} from '../api_bank_payments';
import {
  isPsd2Approvable,
  psd2PaymentStatusBadge,
  psd2StatusReasonLabel,
} from '../bank_payments';
import { isoDate } from '../format';
import { t } from '../i18n';
import { isSafeExternalUrl } from '../meldinger';
import {
  createEl,
  formatApiError,
  formatFxQuoteCountdown,
  formatMoneyWithCurrency,
  groupApprovalBatches,
  normalizePositiveIds,
  PSD2_RETURN_CTX_MAX_AGE_MS,
  RETURN_DIALOG_ID,
  type Psd2PaymentReturnOptions,
} from './helpers';
import {
  buildPsd2WorkflowCallbackUrl,
  canBookPsd2Instruction,
  classifyPsd2ReturnOutcome,
  parsePsd2PaymentReturnParams,
  readPsd2ReturnContext,
  savePsd2ReturnContext,
  stripPsd2CallbackParams,
} from './return_state';

function getOrCreateReturnDialog(): HTMLDialogElement {
  const existing = document.getElementById(RETURN_DIALOG_ID);
  if (existing instanceof HTMLDialogElement) return existing;
  const dlg = document.createElement('dialog');
  dlg.id = RETURN_DIALOG_ID;
  dlg.className = 'psd2-pay-dialog';
  dlg.setAttribute('aria-labelledby', `${RETURN_DIALOG_ID}-title`);
  document.body.appendChild(dlg);
  return dlg;
}

function makeReturnPill(label: string, tone: 'ok' | 'warn' | 'error' | 'neutral'): HTMLElement {
  const pill = createEl('span', `psd2-return-pill psd2-return-pill--${tone}`, label);
  return pill;
}

/**
 * Handle returning from a BankID PSD2 approval redirect on any workflow page
 * (`/innkommende/`, `/leverandorfaktura/`, `/lonn/`, `/mva/`, `/meldinger/`).
 *
 * When `?bank_flow=approve` is present, strips transient callback params while
 * keeping the page's own query/hash (e.g. `?ehf=2`), polls ZTL for the live
 * payment status, and shows a calm confirmation modal right over the workflow
 * page instead of sending the user away to `/organisasjon/#bankintegrasjon`.
 */
export async function handlePsd2PaymentReturn(
  companyId: number,
  options: Psd2PaymentReturnOptions = {},
): Promise<boolean> {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false;
  const ret = parsePsd2PaymentReturnParams(window.location.search);
  if (ret === null) return false;

  const ctx = readPsd2ReturnContext(companyId, true);
  const targetIds =
    ret.instructionIds.length > 0 ? ret.instructionIds : (ctx?.instructionIds ?? []);
  const siblingIds = (ctx?.siblingIds ?? []).filter((id) => !targetIds.includes(id));
  const restoredHash =
    ctx !== null && ctx.pathname === window.location.pathname && ctx.hash ? ctx.hash : null;

  // Strip transient callback query parameters while staying on this exact page/item.
  const cleanUrl = stripPsd2CallbackParams(window.location.href, restoredHash);
  window.history.replaceState({}, '', cleanUrl);

  const dialog = getOrCreateReturnDialog();
  dialog.onclick = (event) => {
    if (event.target === dialog) dialog.close();
  };

  let loadedInstructions: Psd2PaymentInstruction[] = [];
  let loadedSiblings: Psd2PaymentInstruction[] = [];
  const bookedVoucherById = new Map<number, string>();

  const renderLoading = () => {
    dialog.replaceChildren();
    const head = createEl('div', 'psd2-pay-head');
    const headText = createEl('div');
    const h2 = createEl(
      'h2',
      'psd2-pay-title',
      t('Tilbake fra banken', 'Back from the bank'),
    );
    h2.id = `${RETURN_DIALOG_ID}-title`;
    const sub = createEl(
      'p',
      'psd2-pay-subtitle',
      t('Henter oppdatert betalingsstatus fra banken …', 'Fetching updated payment status from the bank …'),
    );
    headText.append(h2, sub);

    const closeBtn = createEl('button', 'btn btn-ghost btn-small', t('Lukk', 'Close'));
    closeBtn.type = 'button';
    closeBtn.addEventListener('click', () => dialog.close());
    head.append(headText, closeBtn);

    const body = createEl('div', 'psd2-pay-body');
    body.appendChild(
      createEl(
        'p',
        'psd2-pay-notice psd2-pay-notice--info',
        t(
          'Kontrollerer status etter BankID-godkjenning …',
          'Checking status after BankID approval …',
        ),
      ),
    );
    dialog.append(head, body);
    if (!dialog.open) dialog.showModal();
  };

  const loadLatest = async (refreshFromBank: boolean): Promise<void> => {
    let idsToFetch = targetIds;
    if (idsToFetch.length === 0) {
      try {
        const recent = await listPsd2Payments(companyId, 10);
        const cutoffMs = Date.now() - PSD2_RETURN_CTX_MAX_AGE_MS;
        const fresh = recent.filter((p) => {
          const updatedMs = Date.parse(p.updated_at || p.created_at);
          return !Number.isNaN(updatedMs) && updatedMs >= cutoffMs;
        });
        idsToFetch = normalizePositiveIds(
          (fresh.length > 0 ? fresh : recent.slice(0, 1)).map((p) => p.id),
          5,
        );
      } catch {
        idsToFetch = [];
      }
    }

    const fetched = await Promise.all(
      idsToFetch
        .slice(0, 10)
        .map((id) => getPsd2PaymentStatus(companyId, id, refreshFromBank).catch(() => null)),
    );
    loadedInstructions = fetched.filter(
      (item): item is Psd2PaymentInstruction => item !== null,
    );

    if (siblingIds.length > 0) {
      const sibFetched = await Promise.all(
        siblingIds
          .slice(0, 5)
          .map((id) => getPsd2PaymentStatus(companyId, id, false).catch(() => null)),
      );
      loadedSiblings = sibFetched.filter(
        (item): item is Psd2PaymentInstruction =>
          item !== null && isPsd2Approvable(item.status, item.status_reason),
      );
    } else {
      loadedSiblings = [];
    }
  };

  const renderResult = (errorMessage: string | null = null) => {
    dialog.replaceChildren();
    const outcome = classifyPsd2ReturnOutcome(loadedInstructions, ret.callbackStatus);

    const head = createEl('div', 'psd2-pay-head');
    const headText = createEl('div');
    const h2 = createEl('h2', 'psd2-pay-title', t(outcome.titleNb, outcome.titleEn));
    h2.id = `${RETURN_DIALOG_ID}-title`;
    const subtitleText =
      loadedInstructions.length === 1
        ? `${loadedInstructions[0].creditor_name} · ${formatMoneyWithCurrency(
            loadedInstructions[0].amount,
            loadedInstructions[0].currency,
          )}`
        : loadedInstructions.length > 1
          ? t(
              `${loadedInstructions.length} betalinger oppdatert fra banken.`,
              `${loadedInstructions.length} payments updated from the bank.`,
            )
          : t('Betalingsbekreftelse fra banken.', 'Payment confirmation from the bank.');
    const sub = createEl('p', 'psd2-pay-subtitle', subtitleText);
    headText.append(h2, sub);

    const closeBtn = createEl('button', 'btn btn-ghost btn-small', t('Lukk', 'Close'));
    closeBtn.type = 'button';
    closeBtn.addEventListener('click', () => dialog.close());
    head.append(headText, closeBtn);

    const body = createEl('div', 'psd2-pay-body');

    const errorBox = createEl('p', 'psd2-pay-notice psd2-pay-notice--err');
    errorBox.setAttribute('role', 'alert');
    errorBox.hidden = !errorMessage;
    if (errorMessage) errorBox.textContent = errorMessage;
    body.appendChild(errorBox);

    const setInlineError = (msg: string | null) => {
      errorBox.textContent = msg ?? '';
      errorBox.hidden = !msg;
    };

    const notice = createEl(
      'p',
      `psd2-pay-notice psd2-pay-notice--${outcome.tone}`,
      t(outcome.messageNb, outcome.messageEn),
    );
    body.appendChild(notice);

    if (loadedInstructions.length > 0) {
      const card = createEl('div', 'psd2-pay-summary');
      const list = createEl('ul', 'psd2-pay-summary-list');

      for (const instr of loadedInstructions) {
        const li = createEl('li', 'psd2-pay-summary-item psd2-return-item');
        const main = createEl('div', 'psd2-pay-summary-main');

        const titleRow = createEl('div', 'psd2-return-item-head');
        titleRow.appendChild(createEl('strong', undefined, instr.creditor_name));
        const badge = psd2PaymentStatusBadge(instr.status);
        titleRow.appendChild(makeReturnPill(badge.label, badge.tone));
        main.appendChild(titleRow);

        const detailParts = [
          t(`Forfall ${isoDate(instr.due_date)}`, `Due ${isoDate(instr.due_date)}`),
          `Ref ${instr.end_to_end_id}`,
        ];
        if (instr.kid) {
          detailParts.push(`KID ${instr.kid}`);
        } else if (instr.message) {
          detailParts.push(t(`Melding: ${instr.message}`, `Message: ${instr.message}`));
        }
        main.appendChild(createEl('small', undefined, detailParts.join(' · ')));

        const reasonText =
          psd2StatusReasonLabel(instr.status_reason) ||
          instr.status_reason_text ||
          instr.error_detail;
        if (reasonText) {
          main.appendChild(createEl('small', 'psd2-return-reason', reasonText));
        }

        const bookedNo = bookedVoucherById.get(instr.id);
        if (bookedNo) {
          const bookedRow = createEl('div', 'psd2-return-item-actions');
          const bookedLink = createEl(
            'a',
            'psd2-return-pill psd2-return-pill--ok psd2-return-booked-link',
            t(`Bokført (${bookedNo})`, `Booked (${bookedNo})`),
          );
          bookedLink.href = '/bilag/';
          bookedRow.appendChild(bookedLink);
          main.appendChild(bookedRow);
        } else if (instr.settled_transaction_pk !== null && instr.settled_transaction_pk !== undefined) {
          const bookedRow = createEl('div', 'psd2-return-item-actions');
          const bookedLink = createEl(
            'a',
            'psd2-return-pill psd2-return-pill--ok psd2-return-booked-link',
            t('Bokført', 'Booked'),
          );
          bookedLink.href = '/bilag/';
          bookedRow.appendChild(bookedLink);
          main.appendChild(bookedRow);
        } else if (options.canWrite && canBookPsd2Instruction(instr)) {
          const rowActions = createEl('div', 'psd2-return-item-actions');
          const bookBtn = createEl(
            'button',
            'btn btn-primary btn-small',
            t('Bokfør betaling', 'Book payment'),
          );
          bookBtn.type = 'button';
          bookBtn.addEventListener('click', () => {
            setInlineError(null);
            bookBtn.disabled = true;
            bookBtn.textContent = t('Bokfører …', 'Booking …');
            void bookPsd2PaymentInstruction(companyId, instr.id)
              .then(async (booked) => {
                bookedVoucherById.set(instr.id, booked.voucher_no);
                loadedInstructions = loadedInstructions.map((item) =>
                  item.id === instr.id ? booked.instruction : item,
                );
                await options.onBooked?.();
                renderResult();
              })
              .catch((err: unknown) => {
                setInlineError(formatApiError(err));
                bookBtn.disabled = false;
                bookBtn.textContent = t('Bokfør betaling', 'Book payment');
              });
          });
          rowActions.appendChild(bookBtn);
          main.appendChild(rowActions);
        }

        li.append(
          main,
          createEl(
            'span',
            'psd2-pay-amount',
            formatMoneyWithCurrency(instr.amount, instr.currency),
          ),
        );
        list.appendChild(li);
      }

      card.appendChild(list);
      body.appendChild(card);
    }

    const startBankIdForIds = (ids: number[], btn: HTMLButtonElement, fallbackLabel: string) => {
      setInlineError(null);
      btn.disabled = true;
      btn.textContent = t('Starter BankID…', 'Starting BankID…');
      const callbackUrl = buildPsd2WorkflowCallbackUrl(window.location.href, ids);
      const remainingSiblings = loadedSiblings
        .map((s) => s.id)
        .filter((id) => !ids.includes(id));
      void approvePsd2Payments(companyId, {
        instruction_ids: ids,
        callback_url: callbackUrl,
        preferred_sca_method: 'Redirect',
        fx_terms_accepted: loadedInstructions.some(
          (i) => ids.includes(i.id) && i.fx_terms_accepted,
        ),
      })
        .then((approved) => {
          const safeUrl =
            approved.sca?.url && isSafeExternalUrl(approved.sca.url) ? approved.sca.url : null;
          if (safeUrl) {
            savePsd2ReturnContext(companyId, ids, remainingSiblings);
            window.location.assign(safeUrl);
            return;
          }
          setInlineError(
            t(
              'Banken returnerte ingen ny BankID-lenke. Fortsett under Bankintegrasjon.',
              'The bank did not return a new BankID link. Continue under Bank integration.',
            ),
          );
          btn.disabled = false;
          btn.textContent = fallbackLabel;
        })
        .catch((err: unknown) => {
          setInlineError(formatApiError(err));
          btn.disabled = false;
          btn.textContent = fallbackLabel;
        });
    };

    // Remaining sibling instructions from a split SCA batch (e.g. forskuddstrekk after payroll).
    if (loadedSiblings.length > 0) {
      const siblingBox = createEl('div', 'psd2-pay-sca-box');
      siblingBox.appendChild(
        createEl(
          'p',
          'psd2-pay-notice psd2-pay-notice--warn',
          t(
            'Det gjenstår en separat betaling fra samme opprettelse som også må godkjennes med BankID.',
            'A separate payment from the same initiation still needs its own BankID approval.',
          ),
        ),
      );
      const sibSummary = loadedSiblings
        .map((s) => `${s.creditor_name} (${formatMoneyWithCurrency(s.amount, s.currency)})`)
        .join(', ');
      siblingBox.appendChild(createEl('small', 'psd2-return-reason', sibSummary));
      const sibGroups = groupApprovalBatches(loadedSiblings);
      const nextSibIds =
        sibGroups.payrollIds.length > 0 ? sibGroups.payrollIds : sibGroups.otherIds;
      if (Boolean(options.canWrite) && nextSibIds.length > 0) {
        const sibBtnLabel = t('Godkjenn gjenstående med BankID', 'Approve remaining with BankID');
        const sibBtn = createEl('button', 'btn btn-primary btn-small', sibBtnLabel);
        sibBtn.type = 'button';
        sibBtn.addEventListener('click', () => startBankIdForIds(nextSibIds, sibBtn, sibBtnLabel));
        siblingBox.appendChild(sibBtn);
      }
      body.appendChild(siblingBox);
    }

    const actions = createEl('div', 'psd2-pay-actions');
    const bankLink = createEl(
      'a',
      'psd2-pay-footer-link',
      t('Se under Bankintegrasjon', 'View under Bank integration'),
    );
    bankLink.href = '/organisasjon/#bankintegrasjon';
    actions.appendChild(bankLink);

    const retryable = loadedInstructions.filter((i) =>
      i.status === 'Unsigned' &&
      isPsd2Approvable(i.status, i.status_reason) &&
      !(i.kind === 'cross_border' && formatFxQuoteCountdown(i.quote_expires_at).expired),
    );
    const hasNonFinal = loadedInstructions.some(
      (i) =>
        i.status !== 'Completed' &&
        i.status !== 'PartiallyFailed' &&
        i.status !== 'Cancelled' &&
        i.status !== 'Rejected' &&
        i.status !== 'Failed',
    );

    if (Boolean(options.canWrite) && hasNonFinal) {
      const refreshBtn = createEl('button', 'btn btn-ghost', t('Oppdater status', 'Refresh status'));
      refreshBtn.type = 'button';
      refreshBtn.addEventListener('click', () => {
        setInlineError(null);
        refreshBtn.disabled = true;
        refreshBtn.textContent = t('Oppdaterer …', 'Refreshing …');
        void loadLatest(true)
          .then(() => {
            renderResult();
          })
          .catch((err: unknown) => {
            renderResult(formatApiError(err));
          });
      });
      actions.appendChild(refreshBtn);
    }

    const retryGroups = groupApprovalBatches(retryable);
    const retryIds =
      retryGroups.payrollIds.length > 0 ? retryGroups.payrollIds : retryGroups.otherIds;
    const showRetryPrimary = Boolean(options.canWrite) && retryIds.length > 0;

    if (showRetryPrimary) {
      const retryLabel = t('Prøv BankID på nytt', 'Try BankID again');
      const retryBtn = createEl('button', 'btn btn-primary', retryLabel);
      retryBtn.type = 'button';
      retryBtn.addEventListener('click', () => startBankIdForIds(retryIds, retryBtn, retryLabel));
      actions.appendChild(retryBtn);
    }

    const doneBtn = createEl(
      'button',
      showRetryPrimary ? 'btn btn-ghost' : 'btn btn-primary',
      t('Ferdig', 'Done'),
    );
    doneBtn.type = 'button';
    doneBtn.addEventListener('click', () => dialog.close());
    actions.appendChild(doneBtn);

    body.appendChild(actions);
    dialog.append(head, body);
    if (!dialog.open) dialog.showModal();
  };

  renderLoading();
  try {
    await loadLatest(Boolean(options.canWrite));
    renderResult();
  } catch (err: unknown) {
    renderResult(formatApiError(err));
  }
  return true;
}

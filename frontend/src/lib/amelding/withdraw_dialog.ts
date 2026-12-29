/**
 * Native `<dialog>` confirmation flow for «Angre merking» on `/amelding/`.
 *
 * Skatteetaten adds multiple original A-meldinger for the same month together
 * unless the replacement links `erstatterMeldingsId`, so the backend requires
 * either `replacement_meldings_id` (when previously sent to Skatteetaten) or
 * `confirm_not_filed_at_skatteetaten: true` (when marked by mistake and never
 * sent). This dialog asks the user calmly in plain language before calling
 * `POST .../amelding/innsendinger/{id}/angre`.
 */

import {
  ApiError,
  withdrawAmeldingFiledElsewhere,
  type AmeldingSubmission,
  type WithdrawAmeldingElsewherePayload,
} from '../api';
import { el, setStatus, show } from '../dom';
import { isEnglish, t } from '../i18n';
import { formatPeriodLabel, formatPeriodLabelEn } from '../lonn';

export type WithdrawElsewhereChoice = 'sent' | 'not_sent' | '';

export type WithdrawPayloadResult =
  | { ok: true; payload: WithdrawAmeldingElsewherePayload }
  | { ok: false; error: string };

const MELDINGS_ID_RE = /^[0-9a-zA-Z_.-]{1,128}$/;

/**
 * Pure validator & payload builder for `POST .../amelding/innsendinger/{id}/angre`.
 */
export function buildWithdrawElsewherePayload(
  choice: WithdrawElsewhereChoice,
  rawMeldingsId: string,
  english = false,
): WithdrawPayloadResult {
  if (choice === 'not_sent') {
    return {
      ok: true,
      payload: { confirm_not_filed_at_skatteetaten: true },
    };
  }
  if (choice === 'sent') {
    const cleaned = rawMeldingsId.trim();
    if (!cleaned) {
      return {
        ok: false,
        error: english
          ? 'Enter the meldings-ID from Skatteetaten (found in A07 or Altinn) so a replacement from Myntos does not double-report the month.'
          : 'Oppgi meldings-ID fra Skatteetaten (fra A07 eller Altinn), slik at en ny melding fra Myntos erstatter den tidligere og ikke teller dobbelt.',
      };
    }
    if (!MELDINGS_ID_RE.test(cleaned)) {
      return {
        ok: false,
        error: english
          ? 'Meldings-ID may only contain letters (A-Z), digits, dots, hyphens, and underscores (max 128 characters).'
          : 'Meldings-ID kan bare inneholde bokstaver (A-Z), tall, punktum, bindestrek og understrek (maks 128 tegn).',
      };
    }
    return {
      ok: true,
      payload: { replacement_meldings_id: cleaned },
    };
  }
  return {
    ok: false,
    error: english
      ? 'Choose whether this A-melding was sent to Skatteetaten before continuing.'
      : 'Velg om denne a-meldingen ble sendt til Skatteetaten før du går videre.',
  };
}

export interface WithdrawDialogController {
  open(companyId: number, sub: AmeldingSubmission, onWithdrawn: () => Promise<void>): void;
}

export function createWithdrawElsewhereDialog(): WithdrawDialogController {
  const dialog = el<HTMLDialogElement>('#amelding-withdraw-dialog');
  const form = el<HTMLFormElement>('#withdraw-elsewhere-form');
  const periodEl = el<HTMLElement>('#withdraw-period-label');
  const radioSent = el<HTMLInputElement>('#withdraw-choice-sent');
  const radioNotSent = el<HTMLInputElement>('#withdraw-choice-not-sent');
  const meldingsWrap = el<HTMLElement>('#withdraw-meldings-id-wrap');
  const meldingsInput = el<HTMLInputElement>('#withdraw-meldings-id');
  const storedHint = el<HTMLElement>('#withdraw-stored-id-hint');
  const notSentHint = el<HTMLElement>('#withdraw-not-sent-hint');
  const statusEl = el<HTMLParagraphElement>('#withdraw-dialog-status');
  const closeBtn = el<HTMLButtonElement>('#withdraw-dialog-close');
  const cancelBtn = el<HTMLButtonElement>('#withdraw-dialog-cancel');
  const submitBtn = el<HTMLButtonElement>('#withdraw-dialog-submit');

  let activeCompanyId: number | null = null;
  let activeSub: AmeldingSubmission | null = null;
  let onWithdrawnCallback: (() => Promise<void>) | null = null;
  let busy = false;

  function selectedChoice(): WithdrawElsewhereChoice {
    if (radioSent.checked) return 'sent';
    if (radioNotSent.checked) return 'not_sent';
    return '';
  }

  function syncChoiceVisibility(): void {
    const choice = selectedChoice();
    show(meldingsWrap, choice === 'sent');
    show(notSentHint, choice === 'not_sent');
    show(storedHint, choice === 'sent' && Boolean(activeSub?.forsendelses_id));
    setStatus(statusEl, '');
  }

  function resetDialog(): void {
    activeCompanyId = null;
    activeSub = null;
    onWithdrawnCallback = null;
    busy = false;
    radioSent.checked = false;
    radioNotSent.checked = false;
    meldingsInput.value = '';
    submitBtn.disabled = false;
    cancelBtn.disabled = false;
    closeBtn.disabled = false;
    submitBtn.textContent = t('Angre merking', 'Undo marking');
    show(meldingsWrap, false);
    show(storedHint, false);
    show(notSentHint, false);
    setStatus(statusEl, '');
  }

  dialog.addEventListener('close', resetDialog);
  dialog.addEventListener('cancel', (ev) => {
    if (busy) ev.preventDefault();
  });

  closeBtn.addEventListener('click', () => {
    if (!busy) dialog.close();
  });
  cancelBtn.addEventListener('click', () => {
    if (!busy) dialog.close();
  });

  radioSent.addEventListener('change', () => {
    syncChoiceVisibility();
    if (radioSent.checked) meldingsInput.focus();
  });
  radioNotSent.addEventListener('change', syncChoiceVisibility);

  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (busy || activeCompanyId === null || activeSub === null) return;
    const built = buildWithdrawElsewherePayload(
      selectedChoice(),
      meldingsInput.value,
      isEnglish(),
    );
    if (!built.ok) {
      setStatus(statusEl, built.error);
      return;
    }
    const companyId = activeCompanyId;
    const subId = activeSub.id;
    const doneCb = onWithdrawnCallback;
    busy = true;
    submitBtn.disabled = true;
    cancelBtn.disabled = true;
    closeBtn.disabled = true;
    submitBtn.textContent = t('Angrer merking …', 'Undoing marking …');
    setStatus(statusEl, '');
    void withdrawAmeldingFiledElsewhere(companyId, subId, built.payload)
      .then(async () => {
        busy = false;
        dialog.close();
        if (doneCb) await doneCb();
      })
      .catch((err: unknown) => {
        busy = false;
        submitBtn.disabled = false;
        cancelBtn.disabled = false;
        closeBtn.disabled = false;
        submitBtn.textContent = t('Angre merking', 'Undo marking');
        setStatus(
          statusEl,
          err instanceof ApiError
            ? err.message
            : t('Klarte ikke å angre merkingen.', 'Could not undo the marking.'),
        );
      });
  });

  return {
    open(companyId: number, sub: AmeldingSubmission, onWithdrawn: () => Promise<void>): void {
      if (busy) return;
      resetDialog();
      activeCompanyId = companyId;
      activeSub = sub;
      onWithdrawnCallback = onWithdrawn;
      periodEl.textContent = isEnglish()
        ? formatPeriodLabelEn(sub.year, sub.month)
        : formatPeriodLabel(sub.year, sub.month);
      if (sub.forsendelses_id) {
        radioSent.checked = true;
        meldingsInput.value = sub.forsendelses_id;
      }
      syncChoiceVisibility();
      if (!dialog.open) {
        dialog.showModal();
      }
      if (sub.forsendelses_id) {
        meldingsInput.focus();
      } else {
        radioSent.focus();
      }
    },
  };
}

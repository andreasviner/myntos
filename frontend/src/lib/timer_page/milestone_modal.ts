/**
 * Controller for the fixed-price a-konto milestone `<dialog>` on `/timer/`.
 *
 * Extracted from `timer.astro` so dialog state and submission stay modular.
 */

import { ApiError } from '../api';
import {
  billFixedPriceMilestone,
  type BillMilestoneResult,
  type ExtendedTimeProject,
} from '../api_timelister';
import { normaliseAmount } from '../amount';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, kroner } from '../format';
import { t } from '../i18n';
import { parseNorwegianAmount } from '../number_parse';

export interface MilestoneModalController {
  open: (project: ExtendedTimeProject) => void;
}

export interface MilestoneModalOptions {
  getCompanyId: () => number;
  canWrite?: () => boolean;
  onCreated: (result: BillMilestoneResult) => Promise<void>;
}

/** Wire up `#milestone-dialog` on `/timer/`. */
export function createMilestoneModalController(
  options: MilestoneModalOptions,
): MilestoneModalController {
  const milestoneDialog = el<HTMLDialogElement>('#milestone-dialog');
  const milestoneForm = el<HTMLFormElement>('#milestone-form');
  const milestoneDialogDesc = el<HTMLParagraphElement>('#milestone-dialog-desc');
  const milestoneStatus = el<HTMLParagraphElement>('#milestone-status');
  const milestoneModeSelect = el<HTMLSelectElement>('#milestone-mode');
  const milestonePercentField = el<HTMLLabelElement>('#milestone-percent-field');
  const milestoneAmountField = el<HTMLLabelElement>('#milestone-amount-field');
  const milestonePercentInput = el<HTMLInputElement>('#milestone-percent');
  const milestoneAmountInput = el<HTMLInputElement>('#milestone-amount');
  const milestoneDescInput = el<HTMLInputElement>('#milestone-description');
  const milestoneUpdateProgress = el<HTMLInputElement>('#milestone-update-progress');
  const milestoneAllowExceed = el<HTMLInputElement>('#milestone-allow-exceed');
  const milestoneSubmit = el<HTMLButtonElement>('#milestone-submit');
  const milestoneCancel = el<HTMLButtonElement>('#milestone-cancel');

  let milestoneProject: ExtendedTimeProject | null = null;
  let isSubmitting = false;

  function syncModeFields(): void {
    const isPercent = milestoneModeSelect.value === 'percent';
    show(milestonePercentField, isPercent);
    show(milestoneAmountField, !isPercent);
  }

  milestoneModeSelect.addEventListener('change', syncModeFields);
  milestoneCancel.addEventListener('click', () => {
    if (isSubmitting) return;
    milestoneDialog.close();
  });
  milestoneDialog.addEventListener('cancel', (event) => {
    if (isSubmitting) event.preventDefault();
  });
  milestoneDialog.addEventListener('close', () => {
    milestoneProject = null;
    isSubmitting = false;
  });

  const mayWrite = (): boolean => (options.canWrite ? options.canWrite() : true);

  milestoneForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!mayWrite() || !milestoneProject || isSubmitting) return;
    setStatus(milestoneStatus, '');
    const isPercent = milestoneModeSelect.value === 'percent';
    let percent: string | null = null;
    let amountNok: string | null = null;
    if (isPercent) {
      percent = parseNorwegianAmount(milestonePercentInput.value.trim(), {
        decimals: 2,
        emptyAsZero: false,
        allowThousandsDot: false,
        stripCurrency: false,
      });
      if (
        percent === null ||
        percent.startsWith('-') ||
        Number(percent) <= 0 ||
        Number(percent) > 100
      ) {
        setStatus(
          milestoneStatus,
          t(
            'Skriv en gyldig prosentandel mellom 0 og 100.',
            'Enter a valid percentage between 0 and 100.',
          ),
        );
        return;
      }
    } else {
      amountNok = normaliseAmount(milestoneAmountInput.value.trim());
      if (amountNok === null || amountNok.startsWith('-') || Number(amountNok) <= 0) {
        setStatus(
          milestoneStatus,
          t(
            'Skriv et gyldig beløp eks. mva større enn 0.',
            'Enter a valid amount excl. VAT greater than 0.',
          ),
        );
        return;
      }
    }

    const targetId = milestoneProject.id;
    isSubmitting = true;
    milestoneSubmit.disabled = true;
    milestoneCancel.disabled = true;
    void billFixedPriceMilestone(options.getCompanyId(), targetId, {
      percent,
      amount_nok: amountNok,
      description: milestoneDescInput.value.trim() || null,
      update_progress: milestoneUpdateProgress.checked,
      allow_exceed_contract: milestoneAllowExceed.checked,
    })
      .then(async (res) => {
        isSubmitting = false;
        milestoneSubmit.disabled = false;
        milestoneCancel.disabled = false;
        milestoneDialog.close();
        await options.onCreated(res);
      })
      .catch((error: unknown) => {
        isSubmitting = false;
        milestoneSubmit.disabled = false;
        milestoneCancel.disabled = false;
        setStatus(
          milestoneStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Kunne ikke opprette a-konto fakturautkast.',
                'Could not create the on-account invoice draft.',
              ),
        );
      });
  });

  return {
    open(proj: ExtendedTimeProject): void {
      if (!mayWrite()) return;
      milestoneProject = proj;
      isSubmitting = false;
      milestoneSubmit.disabled = false;
      milestoneCancel.disabled = false;
      milestoneForm.reset();
      milestoneModeSelect.value = 'percent';
      milestoneUpdateProgress.checked = true;
      milestoneAllowExceed.checked = false;
      syncModeFields();
      setStatus(milestoneStatus, '');
      const contractText = proj.fixed_price_amount
        ? t(
            `Fastpris ${kroner(proj.fixed_price_amount)} · Fremdrift ${formatDecimalInput(proj.progress_percent)} %`,
            `Fixed price ${kroner(proj.fixed_price_amount)} · Progress ${formatDecimalInput(proj.progress_percent)}%`,
          )
        : t('Mangler fastprisbeløp', 'Missing fixed price amount');
      const projSpan = document.createElement('span');
      projSpan.dataset.noTranslate = '';
      projSpan.textContent = `${proj.code} ${proj.name}`;
      milestoneDialogDesc.replaceChildren(projSpan, document.createTextNode(` · ${contractText}`));
      milestoneDialog.showModal();
    },
  };
}

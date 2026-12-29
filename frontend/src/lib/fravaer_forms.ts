/**
 * DOM form-reading, validation, sensitive blob download, and NAV Inntektsmelding
 * review/send panel helpers extracted from `fravaer.astro`.
 *
 * Ensures invalid non-empty decimal strings (like `"abc"` or `"12 500 eur"`)
 * and blank integer quota inputs produce an immediate validation error, revokes
 * sensitive medical/FNR blob URLs on `pagehide`, and guards live Maskinporten
 * submissions against double-submits.
 */

import { ApiError, type Company } from './api';
import {
  sendInntektsmeldingToNav,
  type AarsakInnsending,
  type AbsenceKind,
  type CreateAbsencePayload,
  type CreateInntektsmeldingPayload,
  type InntektsmeldingDraft,
  type InntektsmeldingYtelse,
  type NavAinntektComparison,
  type NavEndringAarsakItem,
  type UpsertVacationEntitlementPayload,
} from './api_fravaer';
import { el, setStatus, triggerBlobDownload } from './dom';
import { sanitizeDownloadFilename } from './faktura/downloads';
import { kroner } from './format';
import {
  NAV_ENDRING_AARSAK_OPTIONS,
  hasNonZeroDecimalDifference,
  inntektsmeldingStatusMeta,
  parseAbsenceNumericFields,
  parseInntektsmeldingNumericFields,
  parseVacationEntitlementFields,
} from './fravaer';
import { t, translateText } from './i18n';

/** Download a sensitive health/FNR blob with sanitized filename and `pagehide`-safe revocation. */
export function triggerSensitiveBlobDownload(blob: Blob, filename: string): void {
  triggerBlobDownload(blob, sanitizeDownloadFilename(filename, 'fravaer-dokument'), 4000);
}

/** Disable or re-enable every action button inside a row wrapper during an in-flight write. */
export function setActionGroupDisabled(container: ParentNode, disabled: boolean): void {
  for (const btn of container.querySelectorAll<HTMLButtonElement>('button')) {
    btn.disabled = disabled;
  }
}

export function readVacationFormFromDom(
  selectedYear: number,
): { ok: true; payload: UpsertVacationEntitlementPayload } | { ok: false; error: string } {
  const empId = Number(el<HTMLInputElement>('#vac-emp-id').value);
  if (!Number.isInteger(empId) || empId <= 0) {
    return {
      ok: false,
      error: t('Velg en ansatt først.', 'Select an employee first.'),
    };
  }
  const nums = parseVacationEntitlementFields({
    statutoryRaw: el<HTMLInputElement>('#vac-statutory').value,
    transferredRaw: el<HTMLInputElement>('#vac-transferred').value,
    extraRaw: el<HTMLInputElement>('#vac-extra').value,
  });
  if (!nums.ok) return nums;
  return {
    ok: true,
    payload: {
      employee_id: empId,
      year: selectedYear,
      statutory_days: nums.statutory_days,
      transferred_days: nums.transferred_days,
      extra_days: nums.extra_days,
    },
  };
}

export function readAbsenceFormFromDom():
  | { ok: true; payload: CreateAbsencePayload }
  | { ok: false; error: string } {
  const empRaw = el<HTMLSelectElement>('#abs-emp').value;
  const startDate = el<HTMLInputElement>('#abs-start').value;
  const endDate = el<HTMLInputElement>('#abs-end').value;
  const empId = Number(empRaw);
  if (!Number.isSafeInteger(empId) || empId <= 0 || !startDate || !endDate) {
    return {
      ok: false,
      error: t(
        'Velg ansatt og fyll ut fra- og til-dato.',
        'Select an employee and fill in from and to dates.',
      ),
    };
  }
  const nums = parseAbsenceNumericFields({
    degreeRaw: el<HTMLInputElement>('#abs-degree').value,
    workdaysRaw: el<HTMLInputElement>('#abs-workdays').value,
  });
  if (!nums.ok) return nums;
  return {
    ok: true,
    payload: {
      employee_id: empId,
      kind: el<HTMLSelectElement>('#abs-kind').value as AbsenceKind,
      start_date: startDate,
      end_date: endDate,
      status: el<HTMLSelectElement>('#abs-status').value as 'utkast' | 'sokt',
      degree_percent: nums.degree_percent,
      workdays: nums.workdays,
      notes: el<HTMLInputElement>('#abs-notes').value.trim() || null,
    },
  };
}

export function readInntektsmeldingFormFromDom():
  | { ok: true; payload: CreateInntektsmeldingPayload }
  | { ok: false; error: string } {
  const empRaw = el<HTMLSelectElement>('#im-emp').value;
  const firstDay = el<HTMLInputElement>('#im-first-day').value;
  const absLinkRaw = el<HTMLSelectElement>('#im-absence').value;
  const empId = Number(empRaw);
  if (!Number.isSafeInteger(empId) || empId <= 0 || (!firstDay && !absLinkRaw)) {
    return {
      ok: false,
      error: t(
        'Velg ansatt og oppgi første fraværsdag eller knytt til et fravær.',
        'Select an employee and enter the first absence day or link to an absence.',
      ),
    };
  }
  const absLinkId = absLinkRaw ? Number(absLinkRaw) : null;
  if (absLinkId !== null && (!Number.isSafeInteger(absLinkId) || absLinkId <= 0)) {
    return {
      ok: false,
      error: t('Ugyldig fraværskobling.', 'Invalid absence link.'),
    };
  }
  const nums = parseInntektsmeldingNumericFields({
    overrideIncomeRaw: el<HTMLInputElement>('#im-override-income').value,
    refundAmtRaw: el<HTMLInputElement>('#im-refund-amt').value,
    natDroppedRaw: el<HTMLInputElement>('#im-nat-dropped').value,
  });
  if (!nums.ok) return nums;
  return {
    ok: true,
    payload: {
      employee_id: empId,
      absence_record_id: absLinkId,
      ytelse: el<HTMLSelectElement>('#im-ytelse').value as InntektsmeldingYtelse,
      first_absence_day: firstDay || null,
      employer_period_start: el<HTMLInputElement>('#im-agp-start').value || null,
      employer_period_end: el<HTMLInputElement>('#im-agp-end').value || null,
      overridden_monthly_income: nums.overridden_monthly_income,
      employer_requests_refund: el<HTMLInputElement>('#im-requests-refund').checked,
      refund_amount_monthly: nums.refund_amount_monthly,
      naturalytelser_dropped_monthly: nums.naturalytelser_dropped_monthly,
      contact_name: el<HTMLInputElement>('#im-contact-name').value.trim() || null,
      contact_phone: el<HTMLInputElement>('#im-contact-phone').value.trim() || null,
      nav_forespoersel_id: el<HTMLInputElement>('#im-nav-forespoersel-id').value.trim() || null,
    },
  };
}

/** Render the 3-month NAV A-inntekt comparison box inside an Inntektsmelding card. */
export function buildAinntektBox(cmp: NavAinntektComparison): HTMLDivElement {
  const box = document.createElement('div');
  box.className = 'im-ainntekt-box';
  const hasDiff = hasNonZeroDecimalDifference(cmp.difference);
  box.dataset.diff = hasDiff ? 'true' : 'false';

  const title = document.createElement('strong');
  title.textContent =
    cmp.gjennomsnitt_av_maaneder !== null
      ? t(
          `NAV A-inntekt (3-måneders snitt): ${kroner(cmp.gjennomsnitt_av_maaneder)}`,
          `NAV A-inntekt (3-month average): ${kroner(cmp.gjennomsnitt_av_maaneder)}`,
        )
      : t('NAV A-inntekt (3-måneders grunnlag)', 'NAV A-inntekt (3-month basis)');
  box.append(title);

  const monthEntries = Object.entries(cmp.inntekt_per_maaned).sort(([a], [b]) =>
    a.localeCompare(b),
  );
  if (monthEntries.length > 0) {
    const monthsRow = document.createElement('div');
    monthsRow.className = 'im-ainntekt-months';
    for (const [ym, amount] of monthEntries) {
      const sp = document.createElement('span');
      sp.textContent = `${ym}: ${amount !== null ? kroner(amount) : '–'}`;
      monthsRow.append(sp);
    }
    box.append(monthsRow);
  }

  const diffLine = document.createElement('span');
  diffLine.className = 'tabular';
  diffLine.textContent =
    cmp.difference !== null
      ? hasDiff
        ? t(
            `Avvik mot Myntos-grunnlag (${kroner(cmp.effective_monthly_income)}): ${kroner(cmp.difference)}. Du kan velge årsak til avvik før innsending.`,
            `Difference vs Myntos basis (${kroner(cmp.effective_monthly_income)}): ${kroner(cmp.difference)}. You can choose a deviation reason before submitting.`,
          )
        : t(
            `Stemmer med Myntos-grunnlaget (${kroner(cmp.effective_monthly_income)}, 0,00 kr avvik).`,
            `Matches the Myntos basis (${kroner(cmp.effective_monthly_income)}, NOK 0.00 difference).`,
          )
      : t(
          `Myntos-grunnlag: ${kroner(cmp.effective_monthly_income)}.`,
          `Myntos basis: ${kroner(cmp.effective_monthly_income)}.`,
        );
  box.append(diffLine);

  return box;
}

export interface BuildNavSendPanelOptions {
  company: Pick<Company, 'id' | 'name' | 'phone'>;
  draft: InntektsmeldingDraft;
  cmp: NavAinntektComparison | undefined;
  mayWrite: () => boolean;
  onClose: () => void;
  onSubmitted: (updated: InntektsmeldingDraft, statusLabel: string) => Promise<void>;
}

/** Build the review-and-submit form for sending an Inntektsmelding directly to NAV LPS. */
export function buildNavSendPanel(options: BuildNavSendPanelOptions): HTMLFormElement {
  const { company, draft, cmp } = options;
  const panel = document.createElement('form');
  panel.className = 'im-send-panel';
  panel.noValidate = true;

  const heading = document.createElement('h4');
  heading.textContent = t('Kontroller før innsending til NAV', 'Review before sending to NAV');

  const summary = document.createElement('div');
  summary.className = 'im-send-summary';
  const sEmp = document.createElement('span');
  sEmp.append(document.createTextNode(t('Ansatt: ', 'Employee: ')));
  const sEmpName = document.createElement('span');
  sEmpName.dataset.noTranslate = '';
  sEmpName.textContent = draft.employee_name;
  sEmp.append(sEmpName);

  const sInc = document.createElement('span');
  sInc.textContent = t(
    `Månedsinntekt: ${kroner(draft.effective_monthly_income)}`,
    `Monthly income: ${kroner(draft.effective_monthly_income)}`,
  );
  const sRef = document.createElement('span');
  sRef.textContent = draft.employer_requests_refund
    ? t(
        `Refusjon: ${kroner(draft.refund_amount_monthly)}/mnd`,
        `Refund: ${kroner(draft.refund_amount_monthly)}/mo`,
      )
    : t('Ingen refusjon (NAV utbetaler direkte)', 'No refund (NAV pays directly)');
  summary.append(sEmp, sInc, sRef);
  if (draft.nav_ainntekt_avg !== null) {
    const sAi = document.createElement('span');
    sAi.textContent = `NAV A-inntekt: ${kroner(draft.nav_ainntekt_avg)}`;
    summary.append(sAi);
  }

  const grid = document.createElement('div');
  grid.className = 'im-send-grid';

  const nameField = document.createElement('label');
  nameField.className = 'im-send-field';
  const nameLbl = document.createElement('span');
  nameLbl.textContent = t('Kontaktperson', 'Contact person');
  const nameInput = document.createElement('input');
  nameInput.type = 'text';
  nameInput.maxLength = 120;
  nameInput.value = draft.contact_name ?? company.name ?? '';
  nameField.append(nameLbl, nameInput);

  const phoneField = document.createElement('label');
  phoneField.className = 'im-send-field';
  const phoneLbl = document.createElement('span');
  phoneLbl.textContent = t('Telefon til kontaktperson', 'Contact phone');
  const phoneInput = document.createElement('input');
  phoneInput.type = 'tel';
  phoneInput.maxLength = 32;
  phoneInput.placeholder = t('F.eks. 90000000', 'E.g. 90000000');
  phoneInput.value = draft.contact_phone ?? company.phone ?? '';
  phoneInput.required = true;
  phoneField.append(phoneLbl, phoneInput);

  const causeField = document.createElement('label');
  causeField.className = 'im-send-field';
  const causeLbl = document.createElement('span');
  causeLbl.textContent = t('Type innsending', 'Submission type');
  const causeSel = document.createElement('select');
  const nyOpt = document.createElement('option');
  nyOpt.value = 'Ny';
  nyOpt.textContent = t('Ny inntektsmelding', 'New income report');
  const endrOpt = document.createElement('option');
  endrOpt.value = 'Endring';
  endrOpt.textContent = t('Endringsmelding', 'Amendment');
  causeSel.append(nyOpt, endrOpt);
  const alreadySubmitted = draft.status === 'sendt_nav' || draft.status === 'godkjent_nav';
  causeSel.value = alreadySubmitted ? 'Endring' : draft.aarsak_innsending || 'Ny';
  causeField.append(causeLbl, causeSel);

  grid.append(nameField, phoneField, causeField);

  const advDetails = document.createElement('details');
  advDetails.className = 'im-advanced';
  const hasDiff = hasNonZeroDecimalDifference(cmp?.difference);
  if (hasDiff || draft.endring_aarsaker.length > 0) {
    advDetails.open = true;
  }
  const advSum = document.createElement('summary');
  advSum.textContent = t(
    'Avansert: årsak til avvik fra A-inntekt',
    'Advanced: reason for A-inntekt difference',
  );

  const advGrid = document.createElement('div');
  advGrid.className = 'im-advanced-grid';

  const reasonField = document.createElement('label');
  reasonField.className = 'im-send-field';
  const reasonLbl = document.createElement('span');
  reasonLbl.textContent = t('Årsak til endret inntekt (valgfritt)', 'Reason for changed income (optional)');
  const reasonSel = document.createElement('select');
  const noneReason = document.createElement('option');
  noneReason.value = '';
  noneReason.textContent = t('Ingen valgt', 'None selected');
  reasonSel.append(noneReason);
  for (const opt of NAV_ENDRING_AARSAK_OPTIONS) {
    const o = document.createElement('option');
    o.value = opt.code;
    o.textContent = translateText(opt.label);
    reasonSel.append(o);
  }
  const existingReason = draft.endring_aarsaker[0];
  if (existingReason?.aarsak) {
    reasonSel.value = existingReason.aarsak;
  }
  reasonField.append(reasonLbl, reasonSel);

  const gjelderField = document.createElement('label');
  gjelderField.className = 'im-send-field';
  const gjelderLbl = document.createElement('span');
  gjelderLbl.textContent = t('Gjelder fra (valgfritt)', 'Effective from (optional)');
  const gjelderInput = document.createElement('input');
  gjelderInput.type = 'date';
  gjelderInput.value = existingReason?.gjelder_fra ?? '';
  gjelderField.append(gjelderLbl, gjelderInput);

  const fomField = document.createElement('label');
  fomField.className = 'im-send-field';
  const fomLbl = document.createElement('span');
  fomLbl.textContent = t('Periode fra (valgfritt)', 'Period from (optional)');
  const fomInput = document.createElement('input');
  fomInput.type = 'date';
  fomInput.value = existingReason?.fom ?? '';
  fomField.append(fomLbl, fomInput);

  const tomField = document.createElement('label');
  tomField.className = 'im-send-field';
  const tomLbl = document.createElement('span');
  tomLbl.textContent = t('Periode til (valgfritt)', 'Period to (optional)');
  const tomInput = document.createElement('input');
  tomInput.type = 'date';
  tomInput.value = existingReason?.tom ?? '';
  tomField.append(tomLbl, tomInput);

  advGrid.append(reasonField, gjelderField, fomField, tomField);
  advDetails.append(advSum, advGrid);

  const panelStatus = document.createElement('p');
  panelStatus.className = 'status';
  panelStatus.setAttribute('role', 'status');
  panelStatus.hidden = true;

  const btnRow = document.createElement('div');
  btnRow.className = 'form-actions';

  const confirmBtn = document.createElement('button');
  confirmBtn.type = 'submit';
  confirmBtn.className = 'btn btn-primary btn-small';
  confirmBtn.textContent = t('Bekreft og send til NAV', 'Confirm and send to NAV');

  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn btn-ghost btn-small';
  cancelBtn.textContent = t('Avbryt', 'Cancel');
  cancelBtn.addEventListener('click', options.onClose);

  btnRow.append(confirmBtn, cancelBtn);

  panel.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (!options.mayWrite() || confirmBtn.disabled) return;
    const phone = phoneInput.value.trim();
    if (!phone) {
      setStatus(
        panelStatus,
        t(
          'Oppgi telefonnummer til kontaktperson før innsending til NAV.',
          'Enter a contact phone number before sending to NAV.',
        ),
      );
      return;
    }

    const endringAarsaker: NavEndringAarsakItem[] | undefined = reasonSel.value
      ? [
          {
            aarsak: reasonSel.value,
            gjelder_fra: gjelderInput.value || undefined,
            fom: fomInput.value || undefined,
            tom: tomInput.value || undefined,
          },
        ]
      : undefined;

    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    confirmBtn.textContent = t('Sender til NAV …', 'Sending to NAV …');
    setStatus(panelStatus, '');

    void sendInntektsmeldingToNav(company.id, draft.id, {
      contact_name: nameInput.value.trim() || undefined,
      contact_phone: phone,
      aarsak_innsending: causeSel.value as AarsakInnsending,
      endring_aarsaker: endringAarsaker,
    })
      .then((updated) => {
        const stLabel = translateText(inntektsmeldingStatusMeta(updated.status).label);
        return options.onSubmitted(updated, stLabel);
      })
      .catch((err: unknown) => {
        setStatus(
          panelStatus,
          err instanceof ApiError
            ? err.message
            : t('Klarte ikke å sende inntektsmelding til NAV.', 'Could not send income report to NAV.'),
        );
      })
      .finally(() => {
        confirmBtn.disabled = false;
        cancelBtn.disabled = false;
        confirmBtn.textContent = t('Bekreft og send til NAV', 'Confirm and send to NAV');
      });
  });

  panel.append(heading, summary, grid, advDetails, btnRow, panelStatus);
  return panel;
}

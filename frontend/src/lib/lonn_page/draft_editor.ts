import { parseOreBigInt } from '../amount';
import { ApiError, type PayrollDraftLineOverridePayload } from '../api';
import {
  updatePayrollRunExtended,
  type ExtendedEmployee,
  type ExtendedPayrollRun,
} from '../api_hr';
import { setStatus, show } from '../dom';
import {
  activeEmploymentForPeriod,
  formatExtraTaxAmountDisplay,
  formatExtraTaxOverrideInput,
  formatExtraTaxPercentDisplay,
  formatExtraTaxSummary,
  formatPeriodLabel,
  parseNonNegativeAmount,
  parseOverrideExtraTaxAmount,
  parseOverrideExtraTaxMinPercent,
  parseOverrideTargetTax,
} from '../lonn';
import { isIsoDateString } from './form_validation';
import { mayWrite, refreshSafely, type LonnPageContext } from './state';

export interface DraftEditorBundle {
  editorForm: HTMLFormElement;
  firstBaseInput: HTMLInputElement | null;
  clearStatus(): void;
}

export function buildDraftEditorForm(
  ctx: LonnPageContext,
  run: ExtendedPayrollRun,
  actions: HTMLDivElement,
): DraftEditorBundle {
  const editorForm = document.createElement('form');
  editorForm.className = 'draft-editor';
  editorForm.noValidate = true;
  editorForm.hidden = true;

  const edHead = document.createElement('h4');
  edHead.className = 'draft-editor-head';
  edHead.textContent = `Juster utkast for ${formatPeriodLabel(run.year, run.month)}`;
  editorForm.append(edHead);

  const edGrid = document.createElement('div');
  edGrid.className = 'form-grid';
  const pdField = document.createElement('label');
  pdField.className = 'field';
  const pdSpan = document.createElement('span');
  pdSpan.textContent = 'Utbetalingsdato (bilagsdato)';
  const pdInput = document.createElement('input');
  pdInput.type = 'date';
  pdInput.value = run.payday;
  pdField.append(pdSpan, pdInput);
  edGrid.append(pdField);
  editorForm.append(edGrid);

  let juneInput: HTMLInputElement | null = null;
  let halvInput: HTMLInputElement | null = null;
  if (run.month === 6 || run.month === 11 || run.month === 12) {
    const edChecks = document.createElement('div');
    edChecks.className = 'check-row';
    if (run.month === 6) {
      const lbl = document.createElement('label');
      lbl.className = 'check';
      juneInput = document.createElement('input');
      juneInput.type = 'checkbox';
      juneInput.checked = run.is_june_settlement;
      const sp = document.createElement('span');
      sp.textContent = 'Feriepengeoppgjør (juni: utbetaler opptjente feriepenger fra i fjor)';
      lbl.append(juneInput, sp);
      edChecks.append(lbl);
    }
    if (run.month === 11 || run.month === 12) {
      const lbl = document.createElement('label');
      lbl.className = 'check';
      halvInput = document.createElement('input');
      halvInput.type = 'checkbox';
      halvInput.checked = run.halv_skatt;
      const sp = document.createElement('span');
      sp.textContent = 'Halvt skattetrekk (november eller desember, gjelder ikke kildeskatt)';
      lbl.append(halvInput, sp);
      edChecks.append(lbl);
    }
    editorForm.append(edChecks);
  }

  const edScroll = document.createElement('div');
  edScroll.className = 'table-scroll draft-editor-table';
  const edTable = document.createElement('table');
  edTable.className = 'data';
  const edThead = document.createElement('thead');
  const edHtr = document.createElement('tr');
  const showJuneCol = run.month === 6;
  const showDraftTaxCol =
    Boolean(ctx.currentSettings?.show_manual_tax_withholding) ||
    run.lines.some((ln) => ln.target_forskuddstrekk_override != null);
  const edCols: Array<[string, string]> = [
    ['Ansatt', ''],
    ['Grunnlønn (kr)', 'num'],
  ];
  if (showDraftTaxCol) edCols.push(['Skattetrekk (kr)', 'num']);
  edCols.push(['Bonus (kr)', 'num']);
  if (showJuneCol) edCols.push(['Feriepenger utb. (kr)', 'num']);
  for (const [label, cls] of edCols) {
    const th = document.createElement('th');
    if (cls) th.className = cls;
    th.textContent = label;
    edHtr.append(th);
  }
  edThead.append(edHtr);

  const edTbody = document.createElement('tbody');
  const seenEmpIds = new Set<number>();
  type DraftEditRow = {
    empId: number;
    name: string;
    fnrMasked: string;
    baseSalary: string;
    bonus: string;
    holidayPay: string;
    varCount: number;
    extraTaxOverrideAmount: string | null;
    extraTaxOverrideMinPercent: string | null;
    targetTaxOverride: string | null;
    standingEmp: ExtendedEmployee | undefined;
  };
  const draftRows: DraftEditRow[] = [];
  for (const ln of run.lines) {
    seenEmpIds.add(ln.employee_id);
    draftRows.push({
      empId: ln.employee_id,
      name: ln.employee_name,
      fnrMasked: ln.fnr_masked,
      baseSalary: ln.base_salary,
      bonus: ln.bonus,
      holidayPay: ln.holiday_pay_payout,
      varCount: ln.variable_lines.length,
      extraTaxOverrideAmount: ln.extra_tax_override_amount ?? null,
      extraTaxOverrideMinPercent: ln.extra_tax_override_min_percent ?? null,
      targetTaxOverride: ln.target_forskuddstrekk_override ?? null,
      standingEmp: ctx.employees.find((e) => e.id === ln.employee_id),
    });
  }
  for (const emp of ctx.employees) {
    if (seenEmpIds.has(emp.id)) continue;
    const af = activeEmploymentForPeriod(emp.employments, run.year, run.month);
    if (!af) continue;
    draftRows.push({
      empId: emp.id,
      name: emp.full_name,
      fnrMasked: emp.fnr_masked,
      baseSalary: '0.00',
      bonus: '0.00',
      holidayPay: '0.00',
      varCount: 0,
      extraTaxOverrideAmount: null,
      extraTaxOverrideMinPercent: null,
      targetTaxOverride: null,
      standingEmp: emp,
    });
  }

  let firstBaseInput: HTMLInputElement | null = null;
  const rowControls: Array<{
    empId: number;
    name: string;
    baseIn: HTMLInputElement;
    targetTaxIn: HTMLInputElement | null;
    bonusIn: HTMLInputElement;
    hpIn: HTMLInputElement | null;
    extraAmtIn: HTMLInputElement;
    extraPctIn: HTMLInputElement;
    hadExtraAmtOverride: boolean;
    hadExtraPctOverride: boolean;
    hadTargetTaxOverride: boolean;
  }> = [];

  const edExtraDetails = document.createElement('details');
  edExtraDetails.className = 'extra-tax-details';
  edExtraDetails.open = draftRows.some(
    (r) => r.extraTaxOverrideAmount !== null || r.extraTaxOverrideMinPercent !== null,
  );
  const edExtraSummary = document.createElement('summary');
  edExtraSummary.textContent = 'Avansert: ekstra skattetrekk';
  const edExtraBody = document.createElement('div');
  edExtraBody.className = 'extra-tax-body';
  const edExtraHint = document.createElement('p');
  edExtraHint.className = 'field-hint';
  edExtraHint.textContent =
    'Overstyrer ansattens faste ekstra skattetrekk bare for denne kjøringen. La stå tomt ' +
    'for å bruke fast innstilling, eller skriv 0 for å trekke kun etter skattekortet. ' +
    'Ved halvt skattetrekk hoppes fast ekstra trekk over automatisk hvis du ikke fyller ' +
    'inn overstyring her.';
  const edExtraScroll = document.createElement('div');
  edExtraScroll.className = 'table-scroll';
  const edExtraTable = document.createElement('table');
  edExtraTable.className = 'data';
  const edExtraThead = document.createElement('thead');
  const edExtraHtr = document.createElement('tr');
  for (const [label, cls] of [
    ['Ansatt', ''],
    ['Ekstra trekk (kr)', 'num'],
    ['Min. skatt (%)', 'num'],
  ]) {
    const th = document.createElement('th');
    if (cls) th.className = cls;
    th.textContent = label;
    edExtraHtr.append(th);
  }
  edExtraThead.append(edExtraHtr);
  const edExtraTbody = document.createElement('tbody');

  for (const dr of draftRows) {
    const tr = document.createElement('tr');
    const nameTd = document.createElement('td');
    const nameSpan = document.createElement('span');
    nameSpan.setAttribute('data-no-translate', '');
    nameSpan.textContent = `${dr.name} (${dr.fnrMasked})`;
    nameTd.append(nameSpan);
    if (dr.varCount > 0) {
      const note = document.createElement('span');
      note.className = 'draft-line-note';
      note.textContent =
        dr.varCount === 1
          ? 'Inkluderer 1 variabel linje (beholdes)'
          : `Inkluderer ${dr.varCount} variable linjer (beholdes)`;
      nameTd.append(note);
    }

    const baseTd = document.createElement('td');
    baseTd.className = 'num';
    const baseIn = document.createElement('input');
    baseIn.type = 'text';
    baseIn.inputMode = 'decimal';
    baseIn.autocomplete = 'off';
    baseIn.className = 'num-input';
    baseIn.value = dr.baseSalary;
    baseIn.placeholder = '0,00';
    baseIn.setAttribute('aria-label', `Grunnlønn for ${dr.name}`);
    if (!firstBaseInput) firstBaseInput = baseIn;
    baseTd.append(baseIn);

    const bonusTd = document.createElement('td');
    bonusTd.className = 'num';
    const bonusIn = document.createElement('input');
    bonusIn.type = 'text';
    bonusIn.inputMode = 'decimal';
    bonusIn.autocomplete = 'off';
    bonusIn.className = 'num-input';
    bonusIn.value = dr.bonus;
    bonusIn.placeholder = '0,00';
    bonusIn.setAttribute('aria-label', `Bonus for ${dr.name}`);
    bonusTd.append(bonusIn);

    let targetTaxIn: HTMLInputElement | null = null;
    if (showDraftTaxCol) {
      const taxTd = document.createElement('td');
      taxTd.className = 'num';
      targetTaxIn = document.createElement('input');
      targetTaxIn.type = 'text';
      targetTaxIn.inputMode = 'decimal';
      targetTaxIn.autocomplete = 'off';
      targetTaxIn.className = 'num-input';
      targetTaxIn.value = formatExtraTaxOverrideInput(dr.targetTaxOverride);
      targetTaxIn.placeholder = 'Auto (skattekort)';
      targetTaxIn.setAttribute('aria-label', `Skattetrekk i kroner for ${dr.name}`);
      taxTd.append(targetTaxIn);
      tr.append(nameTd, baseTd, taxTd, bonusTd);
    } else {
      tr.append(nameTd, baseTd, bonusTd);
    }

    let hpIn: HTMLInputElement | null = null;
    if (showJuneCol) {
      const hpTd = document.createElement('td');
      hpTd.className = 'num';
      hpIn = document.createElement('input');
      hpIn.type = 'text';
      hpIn.inputMode = 'decimal';
      hpIn.autocomplete = 'off';
      hpIn.className = 'num-input';
      hpIn.value = dr.holidayPay;
      hpIn.placeholder = '0,00';
      hpIn.setAttribute('aria-label', `Feriepenger utbetalt for ${dr.name}`);
      hpTd.append(hpIn);
      tr.append(hpTd);
    }

    edTbody.append(tr);

    const exTr = document.createElement('tr');
    const exNameTd = document.createElement('td');
    const exNameSpan = document.createElement('span');
    exNameSpan.setAttribute('data-no-translate', '');
    exNameSpan.textContent = `${dr.name} (${dr.fnrMasked})`;
    exNameTd.append(exNameSpan);
    const standingSummary = dr.standingEmp ? formatExtraTaxSummary(dr.standingEmp) : null;
    if (standingSummary) {
      const note = document.createElement('span');
      note.className = 'draft-line-note';
      note.textContent = `Fast: ${standingSummary}`;
      exNameTd.append(note);
    }

    const exAmtTd = document.createElement('td');
    exAmtTd.className = 'num';
    const extraAmtIn = document.createElement('input');
    extraAmtIn.type = 'text';
    extraAmtIn.inputMode = 'decimal';
    extraAmtIn.autocomplete = 'off';
    extraAmtIn.className = 'num-input';
    extraAmtIn.value = formatExtraTaxOverrideInput(dr.extraTaxOverrideAmount);
    const standingAmt = dr.standingEmp
      ? formatExtraTaxAmountDisplay(dr.standingEmp.extra_tax_amount)
      : '';
    extraAmtIn.placeholder = standingAmt ? `Fast: ${standingAmt}` : '0,00';
    extraAmtIn.setAttribute('aria-label', `Ekstra skattetrekk i kroner for ${dr.name}`);
    exAmtTd.append(extraAmtIn);

    const exPctTd = document.createElement('td');
    exPctTd.className = 'num';
    const extraPctIn = document.createElement('input');
    extraPctIn.type = 'text';
    extraPctIn.inputMode = 'decimal';
    extraPctIn.autocomplete = 'off';
    extraPctIn.className = 'num-input';
    extraPctIn.value = formatExtraTaxOverrideInput(dr.extraTaxOverrideMinPercent);
    const standingPct = dr.standingEmp
      ? formatExtraTaxPercentDisplay(dr.standingEmp.extra_tax_min_percent)
      : '';
    extraPctIn.placeholder = standingPct ? `Fast: ${standingPct} %` : '–';
    extraPctIn.setAttribute('aria-label', `Minimum skatteprosent for ${dr.name}`);
    exPctTd.append(extraPctIn);

    exTr.append(exNameTd, exAmtTd, exPctTd);
    edExtraTbody.append(exTr);

    rowControls.push({
      empId: dr.empId,
      name: dr.name,
      baseIn,
      targetTaxIn,
      bonusIn,
      hpIn,
      extraAmtIn,
      extraPctIn,
      hadExtraAmtOverride: dr.extraTaxOverrideAmount !== null,
      hadExtraPctOverride: dr.extraTaxOverrideMinPercent !== null,
      hadTargetTaxOverride: dr.targetTaxOverride !== null,
    });
  }

  edTable.append(edThead, edTbody);
  edScroll.append(edTable);
  editorForm.append(edScroll);

  edExtraTable.append(edExtraThead, edExtraTbody);
  edExtraScroll.append(edExtraTable);
  edExtraBody.append(edExtraHint, edExtraScroll);
  edExtraDetails.append(edExtraSummary, edExtraBody);
  editorForm.append(edExtraDetails);

  const edHint = document.createElement('p');
  edHint.className = 'field-hint';
  edHint.textContent =
    'Forskuddstrekk, nettolønn, feriepenger, AGA og OTP beregnes på nytt automatisk når du lagrer.';
  editorForm.append(edHint);

  const edStatus = document.createElement('p');
  edStatus.className = 'status';
  edStatus.setAttribute('role', 'status');
  edStatus.hidden = true;

  const edActions = document.createElement('div');
  edActions.className = 'form-actions';
  const saveDraftBtn = document.createElement('button');
  saveDraftBtn.type = 'submit';
  saveDraftBtn.className = 'btn btn-primary btn-small';
  saveDraftBtn.textContent = 'Lagre og beregn på nytt';

  const cancelDraftBtn = document.createElement('button');
  cancelDraftBtn.type = 'button';
  cancelDraftBtn.className = 'btn btn-ghost btn-small';
  cancelDraftBtn.textContent = 'Avbryt';
  let savingDraft = false;
  cancelDraftBtn.addEventListener('click', () => {
    if (savingDraft) return;
    setStatus(edStatus, '');
    show(editorForm, false);
    show(actions, true);
  });
  edActions.append(saveDraftBtn, cancelDraftBtn);
  editorForm.append(edActions, edStatus);

  editorForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingDraft || !mayWrite(ctx)) return;
    setStatus(edStatus, '');
    const paydayVal = pdInput.value.trim();
    if (!isIsoDateString(paydayVal)) {
      setStatus(edStatus, 'Oppgi en gyldig utbetalingsdato.');
      return;
    }
    const overrides: PayrollDraftLineOverridePayload[] = [];
    for (const rc of rowControls) {
      const baseRes = parseNonNegativeAmount(rc.baseIn.value, `grunnlønn for ${rc.name}`);
      if (!baseRes.ok) {
        setStatus(edStatus, baseRes.error);
        return;
      }
      const bonusRes = parseNonNegativeAmount(rc.bonusIn.value, `bonus for ${rc.name}`);
      if (!bonusRes.ok) {
        setStatus(edStatus, bonusRes.error);
        return;
      }
      const item: PayrollDraftLineOverridePayload = {
        employee_id: rc.empId,
        base_salary: baseRes.value,
        bonus: bonusRes.value,
      };
      if (rc.hpIn && juneInput?.checked) {
        const hpRes = parseNonNegativeAmount(rc.hpIn.value, `feriepenger for ${rc.name}`);
        if (!hpRes.ok) {
          setStatus(edStatus, hpRes.error);
          return;
        }
        item.holiday_pay_payout = hpRes.value;
      }
      const extraAmtRes = parseOverrideExtraTaxAmount(rc.extraAmtIn.value, rc.name);
      if (!extraAmtRes.ok) {
        setStatus(edStatus, extraAmtRes.error);
        return;
      }
      const extraPctRes = parseOverrideExtraTaxMinPercent(rc.extraPctIn.value, rc.name);
      if (!extraPctRes.ok) {
        setStatus(edStatus, extraPctRes.error);
        return;
      }
      if (extraAmtRes.provided) {
        item.extra_tax_amount = extraAmtRes.value;
      } else if (rc.hadExtraAmtOverride) {
        item.clear_extra_tax_amount_override = true;
      }
      if (extraPctRes.provided) {
        item.extra_tax_min_percent = extraPctRes.value;
      } else if (rc.hadExtraPctOverride) {
        item.clear_extra_tax_min_percent_override = true;
      }
      if (rc.targetTaxIn) {
        const targetTaxRes = parseOverrideTargetTax(rc.targetTaxIn.value, rc.name);
        if (!targetTaxRes.ok) {
          setStatus(edStatus, targetTaxRes.error);
          return;
        }
        if (
          targetTaxRes.provided &&
          ((extraAmtRes.provided && parseOreBigInt(extraAmtRes.value) > 0n) ||
            (extraPctRes.provided && parseOreBigInt(extraPctRes.value) > 0n))
        ) {
          setStatus(
            edStatus,
            `Kan ikke kombinere «Skattetrekk denne måneden» og ekstra skattetrekk under Avansert for ${rc.name}.`,
          );
          return;
        }
        if (targetTaxRes.provided) {
          item.target_forskuddstrekk = targetTaxRes.value;
        } else if (rc.hadTargetTaxOverride) {
          item.clear_target_forskuddstrekk_override = true;
        }
      }
      overrides.push(item);
    }

    savingDraft = true;
    saveDraftBtn.disabled = true;
    cancelDraftBtn.disabled = true;
    void updatePayrollRunExtended(ctx.company.id, run.id, {
      payday: paydayVal,
      is_june_settlement: juneInput ? juneInput.checked : run.is_june_settlement,
      halv_skatt: halvInput ? halvInput.checked : run.halv_skatt,
      overrides,
    })
      .then((updated) => {
        setStatus(
          ctx.runsStatus,
          `Oppdaterte utkastet for ${formatPeriodLabel(updated.year, updated.month)}.`,
          'ok',
        );
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          edStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å oppdatere utkastet.',
        );
      })
      .finally(() => {
        savingDraft = false;
        saveDraftBtn.disabled = false;
        cancelDraftBtn.disabled = false;
      });
  });

  return {
    editorForm,
    firstBaseInput,
    clearStatus: () => setStatus(edStatus, ''),
  };
}

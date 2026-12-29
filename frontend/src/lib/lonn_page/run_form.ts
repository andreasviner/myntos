import {
  formatOreBigInt,
  normaliseAmount,
  parseDecimalToOreBigInt,
  parseOreBigInt,
} from '../amount';
import {
  ApiError,
  type Employment,
  type PayrollLineOverridePayload,
  type ReadyTravelClaim,
} from '../api';
import {
  createPayrollRunExtended,
  previewPayrollRunExtended,
  type ExtendedEmployee,
  type ExtendedPayrollPreview,
  type ExtendedPayrollRunInputPayload,
  type ExtendedPayrollVariableKind,
  type ExtendedPayrollVariableLinePayload,
} from '../api_hr';
import { createRequestSequence } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  VARIABLE_LINE_KIND_OPTIONS,
  activeEmploymentForPeriod,
  defaultBaseSalaryForPeriod,
  defaultPaydayForPeriod,
  earliestEmploymentStartDate,
  formatAccountNumber,
  formatExtraTaxAmountDisplay,
  formatExtraTaxPercentDisplay,
  formatExtraTaxSummary,
  formatPeriodLabel,
  parseNonNegativeAmount,
  parseOverrideExtraTaxAmount,
  parseOverrideExtraTaxMinPercent,
  parseOverrideTargetTax,
} from '../lonn';
import { isIsoDateString, parseMonthInput, parseYearInput } from './form_validation';
import { cell, dataCell, mayWrite, refreshSafely, taxAmountCell, type LonnPageContext } from './state';

export interface RunFormController {
  renderRunOverridesForPeriod(): void;
  renderReadyClaims(list: ReadyTravelClaim[]): void;
}

export function createRunFormController(ctx: LonnPageContext): RunFormController {
  const previewSeq = createRequestSequence();
  let creatingRun = false;

  function renderRunOverridesForPeriod(): void {
    const block = el('#run-overrides-block');
    if (ctx.employees.length === 0) {
      show(block, false);
      return;
    }
    const year = parseYearInput(el<HTMLInputElement>('#run-year').value);
    const month = parseMonthInput(el<HTMLSelectElement>('#run-month').value);
    if (year === null || month === null) {
      show(block, false);
      return;
    }
    show(block, true);
    const activeEntries: Array<{ emp: ExtendedEmployee; af: Employment }> = [];
    for (const emp of ctx.employees) {
      const af = activeEmploymentForPeriod(emp.employments, year, month);
      if (af) activeEntries.push({ emp, af });
    }

    const warnBox = el('#run-overrides-warning');
    const warnText = el('#run-overrides-warning-text');
    const tableWrap = el('#run-overrides-table-wrap');
    const tbody = el('#run-overrides-body');
    const extraDetails = el<HTMLDetailsElement>('#run-extra-tax-details');
    const extraBody = el('#run-extra-tax-body');

    if (activeEntries.length === 0) {
      const earliest = earliestEmploymentStartDate(ctx.employees);
      warnText.textContent = earliest
        ? `Ingen ansatte har arbeidsforhold som dekker ${formatPeriodLabel(year, month)} (tidligste startdato er ${isoDate(earliest)}). Oppdater startdatoen på arbeidsforholdet for å registrere tidligere måneder.`
        : 'Ingen ansatte har registrert arbeidsforhold ennå. Legg til et arbeidsforhold under Ansatte og skattekort før du kjører lønn.';
      show(warnBox, true);
      show(tableWrap, false);
      show(el('#run-overrides-manual-tax-hint'), false);
      show(extraDetails, false);
      extraDetails.open = false;
      tbody.replaceChildren();
      extraBody.replaceChildren();
      return;
    }

    show(warnBox, false);
    const showManualTax = Boolean(ctx.currentSettings?.show_manual_tax_withholding);
    show(el('#run-overrides-tax-col'), showManualTax);
    show(el('#run-overrides-manual-tax-hint'), showManualTax && activeEntries.length > 0);
    show(tableWrap, true);
    show(extraDetails, true);
    tbody.replaceChildren(
      ...activeEntries.map(({ emp }) => {
        const salaryInfo = defaultBaseSalaryForPeriod(emp.employments, year, month);
        const tr = document.createElement('tr');
        tr.className = 'run-ov-row';
        tr.dataset.empId = String(emp.id);
        tr.dataset.empName = emp.full_name;
        tr.dataset.defaultSalary = salaryInfo.amount;

        const nameTd = document.createElement('td');
        const nameSpan = document.createElement('span');
        nameSpan.setAttribute('data-no-translate', '');
        nameSpan.textContent = `${emp.full_name} (${emp.fnr_masked})`;
        nameTd.append(nameSpan);
        if (salaryInfo.prorated) {
          const note = document.createElement('span');
          note.className = 'draft-line-note';
          note.textContent =
            salaryInfo.salariedCount > 1
              ? t(
                  'Forholdsmessig beregnet på tvers av arbeidsforhold i måneden',
                  'Prorated across employments in this month',
                )
              : t(
                  `Forholdsmessig (${salaryInfo.activeDays} av ${salaryInfo.daysInMonth} kalenderdager)`,
                  `Prorated (${salaryInfo.activeDays} of ${salaryInfo.daysInMonth} calendar days)`,
                );
          nameTd.append(note);
        }

        const baseTd = document.createElement('td');
        baseTd.className = 'num';
        const baseIn = document.createElement('input');
        baseIn.type = 'text';
        baseIn.inputMode = 'decimal';
        baseIn.autocomplete = 'off';
        baseIn.className = 'num-input run-ov-base';
        baseIn.value = salaryInfo.amount;
        baseIn.placeholder = '0,00';
        baseIn.setAttribute('aria-label', `Grunnlønn denne måneden for ${emp.full_name}`);
        baseTd.append(baseIn);

        const bonusTd = document.createElement('td');
        bonusTd.className = 'num';
        const bonusIn = document.createElement('input');
        bonusIn.type = 'text';
        bonusIn.inputMode = 'decimal';
        bonusIn.autocomplete = 'off';
        bonusIn.className = 'num-input run-ov-bonus';
        bonusIn.value = '';
        bonusIn.placeholder = '0,00';
        bonusIn.setAttribute('aria-label', `Bonus for ${emp.full_name}`);
        bonusTd.append(bonusIn);

        if (showManualTax) {
          const taxTd = document.createElement('td');
          taxTd.className = 'num';
          const taxIn = document.createElement('input');
          taxIn.type = 'text';
          taxIn.inputMode = 'decimal';
          taxIn.autocomplete = 'off';
          taxIn.className = 'num-input run-ov-target-tax';
          taxIn.value = '';
          taxIn.placeholder = 'Auto (skattekort)';
          taxIn.setAttribute(
            'aria-label',
            `Skattetrekk denne måneden i kroner for ${emp.full_name}`,
          );
          taxTd.append(taxIn);
          tr.append(nameTd, baseTd, taxTd, bonusTd);
        } else {
          tr.append(nameTd, baseTd, bonusTd);
        }
        return tr;
      }),
    );

    extraBody.replaceChildren(
      ...activeEntries.map(({ emp }) => {
        const tr = document.createElement('tr');
        tr.className = 'run-extra-row';
        tr.dataset.empId = String(emp.id);
        tr.dataset.empName = emp.full_name;

        const nameTd = document.createElement('td');
        const exNameSpan = document.createElement('span');
        exNameSpan.setAttribute('data-no-translate', '');
        exNameSpan.textContent = `${emp.full_name} (${emp.fnr_masked})`;
        nameTd.append(exNameSpan);
        const standing = formatExtraTaxSummary(emp);
        if (standing) {
          const note = document.createElement('span');
          note.className = 'draft-line-note';
          note.textContent = `Fast: ${standing}`;
          nameTd.append(note);
        }

        const amtTd = document.createElement('td');
        amtTd.className = 'num';
        const amtIn = document.createElement('input');
        amtIn.type = 'text';
        amtIn.inputMode = 'decimal';
        amtIn.autocomplete = 'off';
        amtIn.className = 'num-input run-ov-extra-amt';
        amtIn.value = '';
        const standingAmt = formatExtraTaxAmountDisplay(emp.extra_tax_amount);
        amtIn.placeholder = standingAmt ? `Fast: ${standingAmt}` : '0,00';
        amtIn.setAttribute('aria-label', `Ekstra skattetrekk i kroner for ${emp.full_name}`);
        amtTd.append(amtIn);

        const pctTd = document.createElement('td');
        pctTd.className = 'num';
        const pctIn = document.createElement('input');
        pctIn.type = 'text';
        pctIn.inputMode = 'decimal';
        pctIn.autocomplete = 'off';
        pctIn.className = 'num-input run-ov-extra-pct';
        pctIn.value = '';
        const standingPct = formatExtraTaxPercentDisplay(emp.extra_tax_min_percent);
        pctIn.placeholder = standingPct ? `Fast: ${standingPct} %` : '–';
        pctIn.setAttribute('aria-label', `Minimum skatteprosent for ${emp.full_name}`);
        pctTd.append(pctIn);

        tr.append(nameTd, amtTd, pctTd);
        return tr;
      }),
    );
  }

  function syncRunPeriodInputs(): void {
    previewSeq.invalidate();
    el<HTMLButtonElement>('#run-preview-btn').disabled = creatingRun;
    show(el('#preview-box'), false);
    const year = parseYearInput(el<HTMLInputElement>('#run-year').value);
    const month = parseMonthInput(el<HTMLSelectElement>('#run-month').value);
    if (year !== null && month !== null) {
      const nextPayday = defaultPaydayForPeriod(
        year,
        month,
        ctx.currentSettings?.default_payday_day ?? 25,
      );
      if (nextPayday) {
        el<HTMLInputElement>('#run-payday').value = nextPayday;
      }
      if (month !== 6) {
        el<HTMLInputElement>('#run-june').checked = false;
      }
      if (month !== 11 && month !== 12) {
        el<HTMLInputElement>('#run-halv-skatt').checked = false;
      }
    }
    renderRunOverridesForPeriod();
  }

  function addVariableLineRow(): void {
    const row = document.createElement('div');
    row.className = 'var-row';

    const empField = document.createElement('label');
    empField.className = 'field';
    const empSpan = document.createElement('span');
    empSpan.textContent = 'Ansatt';
    const empSel = document.createElement('select');
    empSel.className = 'vl-emp';
    for (const emp of ctx.employees) {
      const opt = document.createElement('option');
      opt.value = String(emp.id);
      opt.textContent = emp.full_name;
      opt.setAttribute('data-no-translate', '');
      empSel.append(opt);
    }
    empField.append(empSpan, empSel);

    const kindField = document.createElement('label');
    kindField.className = 'field';
    const kindSpan = document.createElement('span');
    kindSpan.textContent = 'Type';
    const kindSel = document.createElement('select');
    kindSel.className = 'vl-kind';
    for (const optDef of VARIABLE_LINE_KIND_OPTIONS) {
      const opt = document.createElement('option');
      opt.value = optDef.code;
      opt.textContent = optDef.label;
      kindSel.append(opt);
    }
    kindField.append(kindSpan, kindSel);

    const pcField = document.createElement('label');
    pcField.className = 'field';
    const pcSpan = document.createElement('span');
    pcSpan.textContent = 'Lønnsart (valgfritt)';
    const pcSel = document.createElement('select');
    pcSel.className = 'vl-paycode';
    const noneOpt = document.createElement('option');
    noneOpt.value = '';
    noneOpt.textContent = 'Standard';
    pcSel.append(noneOpt);
    for (const pc of ctx.payCodes.filter((c) => c.active)) {
      const opt = document.createElement('option');
      opt.value = String(pc.id);
      opt.textContent = `${pc.code} – ${pc.name}`;
      pcSel.append(opt);
    }
    pcField.append(pcSpan, pcSel);
    show(pcField, ctx.payCodes.some((c) => c.active));

    const descField = document.createElement('label');
    descField.className = 'field';
    const descSpan = document.createElement('span');
    descSpan.textContent = 'Beskrivelse';
    const descIn = document.createElement('input');
    descIn.type = 'text';
    descIn.maxLength = 255;
    descIn.className = 'vl-desc';
    descIn.placeholder = 'Valgfri tekst';
    descField.append(descSpan, descIn);

    const hoursField = document.createElement('label');
    hoursField.className = 'field';
    const hoursSpan = document.createElement('span');
    hoursSpan.textContent = 'Timer';
    const hoursIn = document.createElement('input');
    hoursIn.type = 'text';
    hoursIn.inputMode = 'decimal';
    hoursIn.className = 'vl-hours';
    hoursIn.placeholder = '10,00';
    hoursField.append(hoursSpan, hoursIn);

    const rateField = document.createElement('label');
    rateField.className = 'field';
    const rateSpan = document.createElement('span');
    rateSpan.textContent = 'Timesats (kr)';
    const rateIn = document.createElement('input');
    rateIn.type = 'text';
    rateIn.inputMode = 'decimal';
    rateIn.className = 'vl-rate';
    rateIn.placeholder = '350,00';
    rateField.append(rateSpan, rateIn);

    const amtField = document.createElement('label');
    amtField.className = 'field';
    const amtSpan = document.createElement('span');
    amtSpan.textContent = 'Beløp (kr)';
    const amtIn = document.createElement('input');
    amtIn.type = 'text';
    amtIn.inputMode = 'decimal';
    amtIn.className = 'vl-amount';
    amtIn.placeholder = '5000,00';
    amtField.append(amtSpan, amtIn);

    const checksRow = document.createElement('div');
    checksRow.className = 'var-row-checks';

    const fpLabel = document.createElement('label');
    fpLabel.className = 'check';
    const fpCheck = document.createElement('input');
    fpCheck.type = 'checkbox';
    fpCheck.className = 'vl-fp';
    fpCheck.checked = true;
    const fpText = document.createElement('span');
    fpText.textContent = 'Feriepengegrunnlag';
    fpLabel.append(fpCheck, fpText);

    const netLabel = document.createElement('label');
    netLabel.className = 'check';
    const netCheck = document.createElement('input');
    netCheck.type = 'checkbox';
    netCheck.className = 'vl-net';
    const netText = document.createElement('span');
    netText.textContent = 'Trekk i nettolønn (etter skatt)';
    netLabel.append(netCheck, netText);

    const rmBtn = document.createElement('button');
    rmBtn.type = 'button';
    rmBtn.className = 'btn btn-ghost btn-small';
    rmBtn.textContent = 'Fjern';
    rmBtn.addEventListener('click', () => row.remove());

    const syncRowMode = (resetDefaults = false): void => {
      const k = kindSel.value as ExtendedPayrollVariableKind;
      const usesHours = k === 'timelonn' || k === 'overtid';
      show(hoursField, usesHours);
      show(rateField, usesHours);
      show(amtField, !usesHours);
      show(netLabel, k === 'trekk');
      if (resetDefaults) {
        const def = VARIABLE_LINE_KIND_OPTIONS.find((item) => item.code === k);
        if (def) fpCheck.checked = def.defaultFeriepenger;
      }
      if (k !== 'trekk') netCheck.checked = false;
      if (netCheck.checked) fpCheck.checked = false;
      fpCheck.disabled = netCheck.checked;
    };
    pcSel.addEventListener('change', () => {
      const picked = ctx.payCodes.find((c) => String(c.id) === pcSel.value);
      if (picked) {
        if (
          picked.category === 'styrehonorar' ||
          picked.category === 'frilanser' ||
          picked.category === 'kaar' ||
          picked.category === 'tillegg' ||
          picked.category === 'trekk'
        ) {
          kindSel.value = picked.category;
        }
        fpCheck.checked = picked.feriepenger_eligible;
        if (!descIn.value.trim()) descIn.value = picked.name;
        syncRowMode(false);
      }
    });
    kindSel.addEventListener('change', () => syncRowMode(true));
    netCheck.addEventListener('change', () => syncRowMode(false));
    syncRowMode(true);

    checksRow.append(fpLabel, netLabel, rmBtn);
    row.append(empField, kindField, pcField, descField, hoursField, rateField, amtField, checksRow);
    ctx.varLinesHost.append(row);
  }

  function collectVariableLines():
    | { ok: true; lines: ExtendedPayrollVariableLinePayload[] }
    | { ok: false; error: string } {
    const items: ExtendedPayrollVariableLinePayload[] = [];
    for (const row of ctx.varLinesHost.querySelectorAll<HTMLElement>('.var-row')) {
      const empId = Number(row.querySelector<HTMLSelectElement>('.vl-emp')?.value ?? '0');
      const kind = (row.querySelector<HTMLSelectElement>('.vl-kind')?.value ??
        'timelonn') as ExtendedPayrollVariableKind;
      if (!empId) continue;
      const payCodeRaw = row.querySelector<HTMLSelectElement>('.vl-paycode')?.value ?? '';
      const payCodeId = payCodeRaw ? Number(payCodeRaw) : null;
      const desc = row.querySelector<HTMLInputElement>('.vl-desc')?.value.trim() ?? '';
      const isNet = row.querySelector<HTMLInputElement>('.vl-net')?.checked ?? false;
      const fpEligible = isNet
        ? false
        : (row.querySelector<HTMLInputElement>('.vl-fp')?.checked ?? true);
      if (kind === 'timelonn' || kind === 'overtid') {
        const hoursRaw = row.querySelector<HTMLInputElement>('.vl-hours')?.value.trim() ?? '';
        const rateRaw = row.querySelector<HTMLInputElement>('.vl-rate')?.value.trim() ?? '';
        const hours = hoursRaw ? normaliseAmount(hoursRaw, 2) : null;
        const rate = rateRaw ? normaliseAmount(rateRaw, 2) : null;
        const hoursOre = hours === null ? null : parseDecimalToOreBigInt(hours);
        const rateOre = rate === null ? null : parseDecimalToOreBigInt(rate);
        if (
          hours === null ||
          hours.startsWith('-') ||
          hoursOre === null ||
          hoursOre <= 0n ||
          rate === null ||
          rate.startsWith('-') ||
          rateOre === null ||
          rateOre <= 0n
        ) {
          return {
            ok: false,
            error: t(
              'Timelønn og overtid krever gyldig antall timer og timesats større enn 0.',
              'Hourly wages and overtime require valid hours and hourly rate greater than 0.',
            ),
          };
        }
        items.push({
          employee_id: empId,
          kind,
          description: desc,
          hours,
          rate,
          feriepenger_eligible: fpEligible,
          is_net_deduction: false,
          pay_code_id: payCodeId,
        });
      } else {
        const amountRaw = row.querySelector<HTMLInputElement>('.vl-amount')?.value.trim() ?? '';
        const amount = amountRaw ? normaliseAmount(amountRaw, 2) : null;
        const amountOre = amount === null ? null : parseDecimalToOreBigInt(amount);
        if (amount === null || amount.startsWith('-') || amountOre === null || amountOre <= 0n) {
          return {
            ok: false,
            error: t(
              'Oppgi et gyldig beløp større enn 0 kr på hver variabel lønnslinje.',
              'Enter a valid amount greater than 0 NOK on each variable payroll line.',
            ),
          };
        }
        items.push({
          employee_id: empId,
          kind,
          description: desc,
          amount,
          feriepenger_eligible: fpEligible,
          is_net_deduction: kind === 'trekk' && isNet,
          pay_code_id: payCodeId,
        });
      }
    }
    return { ok: true, lines: items };
  }

  function renderReadyClaims(list: ReadyTravelClaim[]): void {
    const host = el('#ready-claims-list');
    show(el('#ready-claims-block'), list.length > 0);
    host.replaceChildren(
      ...list.map((claim) => {
        const label = document.createElement('label');
        label.className = 'ready-claim-item';
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'ready-claim-cb';
        cb.value = String(claim.id);
        cb.disabled = claim.matched_employee_id === null;

        const info = document.createElement('span');
        const bookedLabel = claim.is_booked ? 'bokført på 2910' : 'godkjent, bokføres i LONN';
        const empLabel = claim.matched_employee_name
          ? `Ansatt: ${claim.matched_employee_name}`
          : 'Mangler ansattkobling (koble til ansatt på /reise/ først)';
        const taxPart =
          parseOreBigInt(claim.taxable_amount) > 0n
            ? ` (trekkfritt ${kroner(claim.tax_free_amount)}, trekkpliktig ${kroner(claim.taxable_amount)})`
            : ' (trekkfritt)';
        info.textContent =
          `#${claim.claim_number} ${claim.title} (${claim.claimant_name}): ` +
          `${kroner(claim.total_amount)}${taxPart} · ${bookedLabel} · ${empLabel}`;

        label.append(cb, info);
        return label;
      }),
    );
  }

  function renderPreview(prev: ExtendedPayrollPreview): void {
    el('#preview-heading').textContent =
      `Forhåndsvisning: ${formatPeriodLabel(prev.year, prev.month)} (utbetaling ${isoDate(prev.payday)})`;
    el('#preview-dates').textContent =
      `Forskuddstrekk forfaller ${isoDate(prev.forskuddstrekk_due_date)} (til konto ` +
      `${formatAccountNumber(prev.skatteetaten_payment_account)}). ` +
      `Arbeidsgiveravgift forfaller ${isoDate(prev.aga_due_date)}.`;

    const warnList = el('#preview-warnings');
    warnList.replaceChildren(
      ...prev.warnings.map((msg) => {
        const li = document.createElement('li');
        li.textContent = msg;
        return li;
      }),
    );
    show(warnList, prev.warnings.length > 0);

    el('#preview-lines-body').replaceChildren(
      ...prev.lines.map((ln) => {
        const tr = document.createElement('tr');
        const travelOre = parseOreBigInt(ln.travel_tax_free) + parseOreBigInt(ln.travel_taxable);
        tr.append(
          dataCell(`${ln.employee_name} (${ln.fnr_masked})`),
          cell(kroner(ln.gross_salary), 'num'),
          cell(travelOre > 0n ? kroner(formatOreBigInt(travelOre)) : '0,00 kr', 'num'),
          cell(kroner(ln.holiday_pay_payout), 'num'),
          taxAmountCell(ln.forskuddstrekk, ln.extra_forskuddstrekk),
          cell(kroner(ln.net_pay), 'num'),
          cell(kroner(ln.aga_amount), 'num'),
          cell(kroner(ln.otp_amount), 'num'),
        );
        return tr;
      }),
    );

    el('#preview-voucher-body').replaceChildren(
      ...prev.voucher_lines.map((vl) => {
        const tr = document.createElement('tr');
        tr.append(
          cell(vl.account_number),
          cell(vl.description),
          cell(parseOreBigInt(vl.debit) > 0n ? kroner(vl.debit) : '', 'num'),
          cell(parseOreBigInt(vl.credit) > 0n ? kroner(vl.credit) : '', 'num'),
        );
        return tr;
      }),
    );
    show(el('#preview-box'), true);
  }

  function buildRunPayloadFromForm():
    | { ok: true; payload: ExtendedPayrollRunInputPayload }
    | { ok: false; error: string } {
    const year = parseYearInput(el<HTMLInputElement>('#run-year').value);
    if (year === null) {
      return {
        ok: false,
        error: t(
          'Oppgi et gyldig inntektsår mellom 2020 og 2100.',
          'Enter a valid income year between 2020 and 2100.',
        ),
      };
    }
    const month = parseMonthInput(el<HTMLSelectElement>('#run-month').value);
    if (month === null) {
      return {
        ok: false,
        error: t('Velg en gyldig måned mellom 1 og 12.', 'Select a valid month between 1 and 12.'),
      };
    }
    const paydayVal = el<HTMLInputElement>('#run-payday').value.trim();
    if (paydayVal && !isIsoDateString(paydayVal)) {
      return {
        ok: false,
        error: t(
          'Oppgi en gyldig utbetalingsdato (ÅÅÅÅ-MM-DD).',
          'Enter a valid payday (YYYY-MM-DD).',
        ),
      };
    }
    const varLinesRes = collectVariableLines();
    if (!varLinesRes.ok) return varLinesRes;
    const travelClaimIds = Array.from(
      document.querySelectorAll<HTMLInputElement>('.ready-claim-cb:checked'),
    )
      .map((cb) => Number(cb.value))
      .filter((id) => Number.isInteger(id) && id > 0);
    const extraRowsByEmp = new Map<number, HTMLTableRowElement>();
    for (const row of document.querySelectorAll<HTMLTableRowElement>(
      '#run-extra-tax-body .run-extra-row',
    )) {
      const id = Number(row.dataset.empId ?? '0');
      if (id) extraRowsByEmp.set(id, row);
    }
    const overrides: PayrollLineOverridePayload[] = [];
    for (const row of document.querySelectorAll<HTMLTableRowElement>(
      '#run-overrides-body .run-ov-row',
    )) {
      const empId = Number(row.dataset.empId ?? '0');
      const empName = row.dataset.empName ?? '';
      const defaultSalary = row.dataset.defaultSalary ?? '0.00';
      if (!empId) continue;
      const baseRaw = row.querySelector<HTMLInputElement>('.run-ov-base')?.value ?? '';
      const targetTaxRaw = row.querySelector<HTMLInputElement>('.run-ov-target-tax')?.value ?? '';
      const bonusRaw = row.querySelector<HTMLInputElement>('.run-ov-bonus')?.value ?? '';
      const baseRes = parseNonNegativeAmount(baseRaw, `grunnlønn for ${empName}`);
      if (!baseRes.ok) return baseRes;
      const targetTaxRes = parseOverrideTargetTax(targetTaxRaw, empName);
      if (!targetTaxRes.ok) return targetTaxRes;
      const bonusRes = parseNonNegativeAmount(bonusRaw, `bonus for ${empName}`);
      if (!bonusRes.ok) return bonusRes;
      const extraRow = extraRowsByEmp.get(empId);
      const extraAmtRaw =
        extraRow?.querySelector<HTMLInputElement>('.run-ov-extra-amt')?.value ?? '';
      const extraPctRaw =
        extraRow?.querySelector<HTMLInputElement>('.run-ov-extra-pct')?.value ?? '';
      const extraAmtRes = parseOverrideExtraTaxAmount(extraAmtRaw, empName);
      if (!extraAmtRes.ok) return extraAmtRes;
      const extraPctRes = parseOverrideExtraTaxMinPercent(extraPctRaw, empName);
      if (!extraPctRes.ok) return extraPctRes;
      if (
        targetTaxRes.provided &&
        ((extraAmtRes.provided && parseOreBigInt(extraAmtRes.value) > 0n) ||
          (extraPctRes.provided && parseOreBigInt(extraPctRes.value) > 0n))
      ) {
        return {
          ok: false,
          error: `Kan ikke kombinere «Skattetrekk denne måneden» og ekstra skattetrekk under Avansert for ${empName}.`,
        };
      }
      const baseChanged = parseOreBigInt(baseRes.value) !== parseOreBigInt(defaultSalary);
      if (
        baseChanged ||
        parseOreBigInt(bonusRes.value) > 0n ||
        targetTaxRes.provided ||
        extraAmtRes.provided ||
        extraPctRes.provided
      ) {
        const item: PayrollLineOverridePayload = {
          employee_id: empId,
          bonus: bonusRes.value,
        };
        if (baseChanged) item.base_salary = baseRes.value;
        if (targetTaxRes.provided) item.target_forskuddstrekk = targetTaxRes.value;
        if (extraAmtRes.provided) item.extra_tax_amount = extraAmtRes.value;
        if (extraPctRes.provided) item.extra_tax_min_percent = extraPctRes.value;
        overrides.push(item);
      }
    }
    return {
      ok: true,
      payload: {
        year,
        month,
        payday: paydayVal || null,
        is_june_settlement: el<HTMLInputElement>('#run-june').checked,
        halv_skatt: el<HTMLInputElement>('#run-halv-skatt').checked,
        overrides,
        variable_lines: varLinesRes.lines,
        travel_claim_ids: travelClaimIds,
      },
    };
  }

  el('#add-var-line-btn').addEventListener('click', () => {
    if (ctx.employees.length === 0) {
      setStatus(
        ctx.runFormStatus,
        'Registrer minst en ansatt før du legger til variable lønnslinjer.',
      );
      return;
    }
    setStatus(ctx.runFormStatus, '');
    addVariableLineRow();
  });
  el('#run-year').addEventListener('input', syncRunPeriodInputs);
  el('#run-year').addEventListener('change', syncRunPeriodInputs);
  el('#run-month').addEventListener('change', syncRunPeriodInputs);
  el('#run-fix-employment-btn').addEventListener('click', () => {
    const targetEmp = ctx.employees.find((emp) => emp.employments.length > 0) ?? ctx.employees[0];
    ctx.actions.switchLonnTab('ansatte');
    if (targetEmp) {
      const activeAf = targetEmp.employments.find((e) => e.is_primary) ?? targetEmp.employments[0];
      ctx.actions.openEmploymentForm(targetEmp, activeAf);
      el<HTMLInputElement>('#af-start').focus();
    }
  });

  el('#run-preview-btn').addEventListener('click', () => {
    if (creatingRun || !mayWrite(ctx)) return;
    setStatus(ctx.runFormStatus, '');
    const built = buildRunPayloadFromForm();
    if (!built.ok) {
      setStatus(ctx.runFormStatus, built.error);
      return;
    }
    const ticket = previewSeq.next();
    const btn = el<HTMLButtonElement>('#run-preview-btn');
    btn.disabled = true;
    void previewPayrollRunExtended(ctx.company.id, built.payload)
      .then((prev) => {
        if (!previewSeq.isCurrent(ticket)) return;
        renderPreview(prev);
      })
      .catch((err: unknown) => {
        if (!previewSeq.isCurrent(ticket)) return;
        setStatus(
          ctx.runFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å forhåndsvise lønnskjøringen.',
        );
      })
      .finally(() => {
        if (previewSeq.isCurrent(ticket) && !creatingRun) btn.disabled = false;
      });
  });

  ctx.runForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (creatingRun || !mayWrite(ctx)) return;
    setStatus(ctx.runFormStatus, '');
    const built = buildRunPayloadFromForm();
    if (!built.ok) {
      setStatus(ctx.runFormStatus, built.error);
      return;
    }
    previewSeq.invalidate();
    const createBtn = el<HTMLButtonElement>('#run-create-btn');
    const previewBtn = el<HTMLButtonElement>('#run-preview-btn');
    creatingRun = true;
    createBtn.disabled = true;
    previewBtn.disabled = true;
    void createPayrollRunExtended(ctx.company.id, built.payload)
      .then((created) => {
        show(el('#preview-box'), false);
        el<HTMLDetailsElement>('#run-extra-tax-details').open = false;
        ctx.varLinesHost.replaceChildren();
        setStatus(
          ctx.runFormStatus,
          `Opprettet utkast til lønnskjøring for ${formatPeriodLabel(created.year, created.month)}.`,
          'ok',
        );
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.runFormStatus,
          err instanceof ApiError
            ? err.message
            : 'Klarte ikke å opprette utkast til lønnskjøring.',
        );
      })
      .finally(() => {
        creatingRun = false;
        createBtn.disabled = false;
        previewBtn.disabled = false;
      });
  });

  return {
    renderRunOverridesForPeriod,
    renderReadyClaims,
  };
}

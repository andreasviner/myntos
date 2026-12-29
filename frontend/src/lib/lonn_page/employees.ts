import {
  ApiError,
  createEmployee,
  createEmployment,
  fetchSkattekort,
  listEmployees,
  setManualSkattekort,
  updateEmployee,
  updateEmployment,
  type Employment,
} from '../api';
import { linkEmployeeUser, type ExtendedEmployee } from '../api_hr';
import { createRequestSequence } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, isoDate, kroner, osloToday } from '../format';
import { isEnglish, t } from '../i18n';
import {
  formatAccountNumber,
  formatExtraTaxAmountDisplay,
  formatExtraTaxPercentDisplay,
  formatExtraTaxSummary,
  formatSkattekort,
  hasStandingExtraTax,
  parseStandingExtraTaxAmount,
  parseStandingExtraTaxMinPercent,
  salaryTypeLabel,
  validateEmploymentDraft,
} from '../lonn';
import {
  LEGACY_DEFAULT_OCCUPATION_CODE,
  formatOccupationLabel,
  loadOccupations,
  type Occupation,
} from '../yrkeskoder';
import {
  formatSkattekortFetchStatus,
  parseYearInput,
  validateEmployeeCoreFields,
  validateManualSkattekortDraft,
} from './form_validation';
import { createOccupationPicker } from './occupation_picker';
import { defaultTaxCardYear, resolveTaxCardForYear } from './taxcard_state';
import {
  cell,
  dataCell,
  mayManageMembers,
  mayWrite,
  refreshSafely,
  syncFeriepengerHints,
  type LonnPageContext,
} from './state';

export interface EmployeesController {
  renderEmployees(list: ExtendedEmployee[], options?: { syncRunOverrides?: boolean }): void;
  openEmploymentForm(emp: ExtendedEmployee, existingAf?: Employment): void;
  scrubSensitiveInputs(): void;
}

export function createEmployeesController(ctx: LonnPageContext): EmployeesController {
  const occupationPicker = createOccupationPicker();
  const empListSeq = createRequestSequence();
  let cachedOccupations: readonly Occupation[] | null = null;
  let occupationsRequested = false;
  let savingUserLink = false;
  let savingEmployee = false;
  let savingTaxcard = false;
  let savingEmployment = false;
  let fetchingSkattekort = false;

  function scrubEmployeeFormFields(): void {
    for (const id of [
      '#emp-edit-id',
      '#emp-name',
      '#emp-fnr',
      '#emp-number',
      '#emp-email',
      '#emp-bank',
      '#emp-address',
      '#emp-postal',
      '#emp-city',
      '#emp-extra-tax-amount',
      '#emp-extra-tax-min-percent',
    ]) {
      el<HTMLInputElement>(id).value = '';
    }
  }

  function scrubTaxcardFormFields(): void {
    el<HTMLInputElement>('#tc-emp-id').value = '';
    el<HTMLInputElement>('#tc-tabell').value = '8000';
    el<HTMLInputElement>('#tc-prosent').value = '';
    el<HTMLInputElement>('#tc-frikort').value = '';
    el<HTMLInputElement>('#tc-frikort-brukt').value = '0.00';
  }

  function scrubEmploymentFormFields(): void {
    el<HTMLInputElement>('#af-emp-id').value = '';
    el<HTMLInputElement>('#af-edit-id').value = '';
    el<HTMLInputElement>('#af-salary').value = '';
    el<HTMLInputElement>('#af-id').value = '';
    occupationPicker.setCode(null);
  }

  function closeEmployeeForm(): void {
    show(ctx.empForm, false);
    scrubEmployeeFormFields();
  }

  function closeTaxcardForm(): void {
    show(ctx.taxcardForm, false);
    scrubTaxcardFormFields();
  }

  function closeEmploymentForm(): void {
    show(ctx.employmentForm, false);
    scrubEmploymentFormFields();
  }

  function closeUserlinkForm(): void {
    show(ctx.userlinkForm, false);
    el<HTMLInputElement>('#ul-emp-id').value = '';
  }

  function scrubSensitiveInputs(): void {
    closeEmployeeForm();
    closeTaxcardForm();
    closeEmploymentForm();
    closeUserlinkForm();
  }

  function ensureOccupationTitles(list: ExtendedEmployee[]): void {
    if (cachedOccupations !== null || occupationsRequested) return;
    const hasAnyCode = list.some((emp) => emp.employments.some((af) => Boolean(af.occupation_code)));
    if (!hasAnyCode) return;
    occupationsRequested = true;
    void loadOccupations()
      .then((loaded) => {
        cachedOccupations = loaded;
        if (ctx.employees.length > 0) {
          renderEmployees(ctx.employees, { syncRunOverrides: false });
        }
      })
      .catch(() => {
        occupationsRequested = false;
      });
  }

  function memberDisplay(userId: number | null | undefined): string {
    if (!userId) return 'Ikke koblet';
    const found = ctx.members.find((m) => m.user_id === userId);
    return found ? `Koblet: ${found.full_name}` : `Bruker #${userId}`;
  }

  function openEmployeeForm(emp?: ExtendedEmployee): void {
    if (!mayWrite(ctx)) return;
    closeTaxcardForm();
    closeEmploymentForm();
    closeUserlinkForm();
    setStatus(ctx.empStatus, '');
    el<HTMLInputElement>('#emp-edit-id').value = emp ? String(emp.id) : '';
    el('#emp-form-title').textContent = emp ? `Endre ${emp.full_name}` : 'Ny ansatt';
    el<HTMLInputElement>('#emp-name').value = emp?.full_name ?? '';
    el<HTMLInputElement>('#emp-fnr').value = '';
    show(el('#emp-fnr-field'), !emp);
    el<HTMLInputElement>('#emp-number').value = emp?.employee_number ?? '';
    el<HTMLInputElement>('#emp-email').value = emp?.email ?? '';
    el<HTMLInputElement>('#emp-bank').value = emp?.bank_account ?? '';
    el<HTMLSelectElement>('#emp-fp-rate').value = emp?.feriepenger_rate ?? '';
    syncFeriepengerHints();
    el<HTMLInputElement>('#emp-address').value = emp?.address_line ?? '';
    el<HTMLInputElement>('#emp-postal').value = emp?.postal_code ?? '';
    el<HTMLInputElement>('#emp-city').value = emp?.city ?? '';
    el<HTMLInputElement>('#emp-extra-tax-amount').value = formatExtraTaxAmountDisplay(
      emp?.extra_tax_amount,
    );
    el<HTMLInputElement>('#emp-extra-tax-min-percent').value = formatExtraTaxPercentDisplay(
      emp?.extra_tax_min_percent,
    );
    el<HTMLDetailsElement>('#emp-extra-tax-details').open = emp ? hasStandingExtraTax(emp) : false;
    show(ctx.empForm, true);
  }

  function syncTaxcardFields(): void {
    const type = el<HTMLSelectElement>('#tc-type').value;
    show(el('#tc-tabell-wrap'), type === 'tabellkort');
    show(el('#tc-prosent-wrap'), ['tabellkort', 'prosentkort', 'kildeskatt'].includes(type));
    show(el('#tc-frikort-wrap'), type === 'frikort');
    show(el('#tc-frikort-brukt-wrap'), type === 'frikort');
  }

  function applyTaxcardForYear(emp: ExtendedEmployee, year: number): void {
    const resolved = resolveTaxCardForYear(emp, year);
    el<HTMLSelectElement>('#tc-type').value = resolved.skattekort_type;
    el<HTMLInputElement>('#tc-tabell').value = resolved.tabellnummer;
    el<HTMLInputElement>('#tc-prosent').value = resolved.prosent;
    el<HTMLInputElement>('#tc-frikort').value = resolved.frikort_belop;
    el<HTMLInputElement>('#tc-frikort-brukt').value = resolved.frikort_brukt;
    const hint = el('#tc-year-hint');
    const others = resolved.storedYears.filter((y) => y !== year);
    if (resolved.hasStoredCardForYear) {
      hint.textContent =
        others.length > 0
          ? t(
              `Viser lagret skattekort for ${year} (har også lagret for ${others.join(', ')}).`,
              `Showing saved tax card for ${year} (also saved for ${others.join(', ')}).`,
            )
          : t(`Viser lagret skattekort for ${year}.`, `Showing saved tax card for ${year}.`);
      show(hint, true);
    } else if (resolved.storedYears.length > 0) {
      hint.textContent = t(
        `Ingen lagret skattekort for ${year} ennå; feltene er nullstilt (lagret for ${resolved.storedYears.join(', ')}).`,
        `No saved tax card for ${year} yet; fields were reset (saved for ${resolved.storedYears.join(', ')}).`,
      );
      show(hint, true);
    } else {
      hint.textContent = '';
      show(hint, false);
    }
    syncTaxcardFields();
  }

  function openTaxcardForm(emp: ExtendedEmployee): void {
    if (!mayWrite(ctx)) return;
    closeEmployeeForm();
    closeEmploymentForm();
    closeUserlinkForm();
    setStatus(ctx.tcStatus, '');
    el<HTMLInputElement>('#tc-emp-id').value = String(emp.id);
    el('#taxcard-title').textContent = `Skattekort for ${emp.full_name}`;
    const preferredYear = parseYearInput(el<HTMLInputElement>('#skattekort-year').value);
    const year = defaultTaxCardYear(emp, preferredYear);
    el<HTMLInputElement>('#tc-year').value = String(year);
    applyTaxcardForYear(emp, year);
    show(ctx.taxcardForm, true);
  }

  function syncSalaryTypeHints(): void {
    const kind = el<HTMLSelectElement>('#af-salary-type').value;
    const salaryInput = el<HTMLInputElement>('#af-salary');
    const isHourly = kind === 'timeloenn';
    el('#af-salary-label').textContent = isHourly
      ? t('Fast månedslønn (kr, normalt 0 ved timelønn)', 'Fixed monthly salary (NOK, normally 0 for hourly)')
      : t('Fast månedslønn (kr)', 'Fixed monthly salary (NOK)');
    el('#af-salary-hint').textContent = isHourly
      ? t(
          'Ved timelønn står fast månedslønn normalt til 0, og timer føres i lønnskjøringen eller timelistene.',
          'For hourly staff, fixed monthly salary is normally 0 and hours are entered per payroll run or via timesheets.',
        )
      : t(
          'Skriv 0 hvis du endrer beløpet fra måned til måned eller bruker timelønn. Beløpet kan alltid justeres i lønnskjøringen.',
          'Enter 0 if the amount changes month to month or uses hourly pay. The amount can always be adjusted in the payroll run.',
        );
    if (isHourly && salaryInput.value.trim() === '') {
      salaryInput.value = '0.00';
    }
  }

  function openEmploymentForm(
    emp: ExtendedEmployee,
    existingAf?: Employment,
    options?: { focusEndDate?: boolean },
  ): void {
    if (!mayWrite(ctx)) return;
    closeEmployeeForm();
    closeTaxcardForm();
    closeUserlinkForm();
    setStatus(ctx.afStatus, '');
    el<HTMLInputElement>('#af-emp-id').value = String(emp.id);
    el<HTMLInputElement>('#af-edit-id').value = existingAf ? String(existingAf.id) : '';
    el('#employment-title').textContent = existingAf
      ? options?.focusEndDate
        ? t(
            `Avslutt arbeidsforhold for ${emp.full_name}`,
            `End employment for ${emp.full_name}`,
          )
        : t(
            `Endre arbeidsforhold for ${emp.full_name}`,
            `Edit employment for ${emp.full_name}`,
          )
      : t(
          `Nytt arbeidsforhold for ${emp.full_name}`,
          `New employment for ${emp.full_name}`,
        );
    el<HTMLSelectElement>('#af-salary-type').value = existingAf?.salary_type ?? 'fastloenn';
    el<HTMLInputElement>('#af-start').value = existingAf ? existingAf.start_date : osloToday();
    el<HTMLInputElement>('#af-salary').value = existingAf ? existingAf.monthly_salary : '';
    el<HTMLInputElement>('#af-fte').value = existingAf ? existingAf.fte_percent : '100.00';
    el<HTMLInputElement>('#af-hours').value = existingAf ? existingAf.hours_per_week : '37.50';
    occupationPicker.setCode(existingAf ? existingAf.occupation_code : null);
    el<HTMLInputElement>('#af-id').value = existingAf ? existingAf.arbeidsforhold_id : '';
    const endInput = el<HTMLInputElement>('#af-end');
    endInput.value = existingAf?.end_date ?? (options?.focusEndDate ? osloToday() : '');
    el<HTMLSelectElement>('#af-end-reason').value = existingAf?.end_reason ?? '';
    show(el('#af-id-field'), !existingAf);
    show(el('#af-switch-new'), Boolean(existingAf));
    show(el('#af-clear-end'), Boolean(existingAf?.end_date));
    syncSalaryTypeHints();
    show(ctx.employmentForm, true);
    if (options?.focusEndDate) {
      endInput.scrollIntoView({ behavior: 'smooth', block: 'center' });
      endInput.focus();
    }
  }

  function openUserLinkForm(emp: ExtendedEmployee): void {
    if (!mayManageMembers(ctx)) return;
    closeEmployeeForm();
    closeTaxcardForm();
    closeEmploymentForm();
    setStatus(ctx.ulStatus, '');
    el<HTMLInputElement>('#ul-emp-id').value = String(emp.id);
    el('#userlink-title').textContent = `Koble bruker til ansattportal for ${emp.full_name}`;
    const sel = el<HTMLSelectElement>('#ul-user-id');
    const noneOpt = document.createElement('option');
    noneOpt.value = '';
    noneOpt.textContent = 'Ingen brukerkobling';
    sel.replaceChildren(
      noneOpt,
      ...ctx.members.map((m) => {
        const opt = document.createElement('option');
        opt.value = String(m.user_id);
        opt.textContent = `${m.full_name} (${m.email})`;
        opt.setAttribute('data-no-translate', '');
        return opt;
      }),
    );
    sel.value = emp.user_id ? String(emp.user_id) : '';
    show(ctx.userlinkForm, true);
  }

  function renderEmployees(
    list: ExtendedEmployee[],
    options: { syncRunOverrides?: boolean } = {},
  ): void {
    const syncRunOverrides = options.syncRunOverrides ?? true;
    if (syncRunOverrides) empListSeq.invalidate();
    ctx.employees = list;
    ensureOccupationTitles(list);
    const writable = mayWrite(ctx);
    const canLinkUsers = mayManageMembers(ctx);
    const tbody = el('#employees-body');
    tbody.replaceChildren(
      ...list.map((emp) => {
        const tr = document.createElement('tr');
        const activeAf = emp.employments.find((e) => e.is_primary) ?? emp.employments[0];
        const afTypeText = activeAf ? salaryTypeLabel(activeAf.salary_type, isEnglish()) : '';
        const afEndText = activeAf?.end_date
          ? t(`, slutt ${isoDate(activeAf.end_date)}`, `, ends ${isoDate(activeAf.end_date)}`)
          : '';
        const afOccText = activeAf
          ? activeAf.occupation_code
            ? t(
                `, yrke ${formatOccupationLabel(activeAf.occupation_code, cachedOccupations)}`,
                `, occupation ${formatOccupationLabel(activeAf.occupation_code, cachedOccupations)}`,
              )
            : t(', mangler yrkeskode', ', missing occupation code')
          : '';
        const afSummary = activeAf
          ? t(
              `${afTypeText} · ${kroner(activeAf.monthly_salary)}/mnd (${formatDecimalInput(activeAf.fte_percent)} %, fra ${isoDate(activeAf.start_date)}${afEndText}${afOccText})`,
              `${afTypeText} · ${kroner(activeAf.monthly_salary)}/month (${formatDecimalInput(activeAf.fte_percent)}%, from ${isoDate(activeAf.start_date)}${afEndText}${afOccText})`,
            )
          : t('Mangler arbeidsforhold', 'No employment record');
        const afTd = document.createElement('td');
        afTd.append(document.createTextNode(afSummary));
        if (activeAf?.occupation_code === LEGACY_DEFAULT_OCCUPATION_CODE) {
          const warnWrap = document.createElement('div');
          warnWrap.className = 'occ-warn-pill-wrap';
          const warnPill = document.createElement('span');
          warnPill.className = 'badge';
          warnPill.dataset.tone = 'warning';
          warnPill.textContent = t(
            'Kontroller yrkeskode 1120105 (Fylkesmann/statsforvalter)',
            'Check occupation code 1120105 (County Governor)',
          );
          warnWrap.append(warnPill);
          afTd.append(warnWrap);
        }
        const skattTd = document.createElement('td');
        skattTd.append(document.createTextNode(formatSkattekort(emp)));
        const extraSummary = formatExtraTaxSummary(emp);
        if (extraSummary) {
          const pillWrap = document.createElement('div');
          pillWrap.className = 'extra-tax-pill-wrap';
          const pill = document.createElement('span');
          pill.className = 'extra-tax-pill';
          pill.textContent = extraSummary;
          pillWrap.append(pill);
          skattTd.append(pillWrap);
        }
        tr.append(
          dataCell(
            emp.employee_number ? `${emp.full_name} (#${emp.employee_number})` : emp.full_name,
          ),
          dataCell(emp.fnr_masked),
          skattTd,
          afTd,
          emp.bank_account
            ? dataCell(formatAccountNumber(emp.bank_account))
            : cell(formatAccountNumber(emp.bank_account)),
          cell(memberDisplay(emp.user_id)),
        );
        const tdAct = document.createElement('td');
        if (writable) {
          const wrap = document.createElement('span');
          wrap.className = 'table-actions';

          const tcBtn = document.createElement('button');
          tcBtn.type = 'button';
          tcBtn.className = 'btn btn-ghost btn-small';
          tcBtn.textContent = 'Skattekort';
          tcBtn.addEventListener('click', () => openTaxcardForm(emp));

          const afBtn = document.createElement('button');
          afBtn.type = 'button';
          afBtn.className = 'btn btn-ghost btn-small';
          afBtn.textContent = 'Arbeidsforhold';
          afBtn.addEventListener('click', () => openEmploymentForm(emp, activeAf));

          const endAfBtn =
            activeAf && !activeAf.end_date
              ? (() => {
                  const btn = document.createElement('button');
                  btn.type = 'button';
                  btn.className = 'btn btn-ghost btn-small';
                  btn.textContent = t('Avslutt arbeidsforhold', 'End employment');
                  btn.addEventListener('click', () =>
                    openEmploymentForm(emp, activeAf, { focusEndDate: true }),
                  );
                  return btn;
                })()
              : null;

          const editBtn = document.createElement('button');
          editBtn.type = 'button';
          editBtn.className = 'btn btn-ghost btn-small';
          editBtn.textContent = 'Endre';
          editBtn.addEventListener('click', () => openEmployeeForm(emp));

          if (canLinkUsers) {
            const ulBtn = document.createElement('button');
            ulBtn.type = 'button';
            ulBtn.className = 'btn btn-ghost btn-small';
            ulBtn.textContent = 'Koble bruker';
            ulBtn.addEventListener('click', () => openUserLinkForm(emp));
            wrap.append(tcBtn, afBtn, ...(endAfBtn ? [endAfBtn] : []), ulBtn, editBtn);
          } else {
            wrap.append(tcBtn, afBtn, ...(endAfBtn ? [endAfBtn] : []), editBtn);
          }
          tdAct.append(wrap);
        }
        tr.append(tdAct);
        return tr;
      }),
    );
    show(el('#employees-wrap'), list.length > 0);
    show(el('#employees-empty'), list.length === 0);

    for (const selId of ['#nav-emp', '#ben-emp', '#ded-emp'] as const) {
      const empSel = el<HTMLSelectElement>(selId);
      const prevEmp = empSel.value;
      empSel.replaceChildren(
        ...list.map((emp) => {
          const opt = document.createElement('option');
          opt.value = String(emp.id);
          opt.textContent = `${emp.full_name} (${emp.fnr_masked})`;
          opt.setAttribute('data-no-translate', '');
          return opt;
        }),
      );
      if (prevEmp && list.some((e) => String(e.id) === prevEmp)) {
        empSel.value = prevEmp;
      }
    }
    if (syncRunOverrides) {
      ctx.actions.renderRunOverridesForPeriod();
    }
  }

  el<HTMLInputElement>('#emp-show-inactive').addEventListener('change', (ev) => {
    ctx.showInactiveEmployees = (ev.currentTarget as HTMLInputElement).checked;
    if (!ctx.company) return;
    const ticket = empListSeq.next();
    void listEmployees(ctx.company.id, ctx.showInactiveEmployees)
      .then((emps) => {
        if (!empListSeq.isCurrent(ticket)) return;
        renderEmployees(emps as ExtendedEmployee[]);
      })
      .catch((err: unknown) => {
        if (!empListSeq.isCurrent(ticket)) return;
        setStatus(
          ctx.pageStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å hente ansattlisten.',
        );
      });
  });

  el('#toggle-emp-form').addEventListener('click', () => openEmployeeForm());
  el('#emp-cancel').addEventListener('click', closeEmployeeForm);
  el('#tc-cancel').addEventListener('click', closeTaxcardForm);
  el('#af-cancel').addEventListener('click', closeEmploymentForm);
  el('#af-switch-new').addEventListener('click', () => {
    const empId = Number(el<HTMLInputElement>('#af-emp-id').value);
    const emp = ctx.employees.find((item) => item.id === empId);
    if (emp) openEmploymentForm(emp);
  });
  el('#af-clear-end').addEventListener('click', () => {
    el<HTMLInputElement>('#af-end').value = '';
    el<HTMLSelectElement>('#af-end-reason').value = '';
  });
  el('#af-salary-type').addEventListener('change', syncSalaryTypeHints);
  el('#ul-cancel').addEventListener('click', closeUserlinkForm);
  el('#tc-type').addEventListener('change', syncTaxcardFields);
  const handleTaxcardYearSwitch = (): void => {
    const empId = Number(el<HTMLInputElement>('#tc-emp-id').value);
    const emp = ctx.employees.find((item) => item.id === empId);
    const parsedYear = parseYearInput(el<HTMLInputElement>('#tc-year').value);
    if (emp && parsedYear !== null) {
      applyTaxcardForYear(emp, parsedYear);
    }
  };
  el('#tc-year').addEventListener('change', handleTaxcardYearSwitch);
  el('#tc-year').addEventListener('input', handleTaxcardYearSwitch);

  ctx.userlinkForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingUserLink || !mayManageMembers(ctx)) return;
    const empId = Number(el<HTMLInputElement>('#ul-emp-id').value);
    if (!Number.isInteger(empId) || empId <= 0) return;
    const btn = el<HTMLButtonElement>('#ul-save');
    savingUserLink = true;
    btn.disabled = true;
    setStatus(ctx.ulStatus, '');
    const rawUser = el<HTMLSelectElement>('#ul-user-id').value;
    const userId = rawUser ? Number(rawUser) : null;
    void linkEmployeeUser(ctx.company.id, empId, userId)
      .then(() => {
        closeUserlinkForm();
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.ulStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å oppdatere brukerkoblingen.',
        );
      })
      .finally(() => {
        savingUserLink = false;
        btn.disabled = false;
      });
  });

  ctx.empForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingEmployee || !mayWrite(ctx)) return;
    setStatus(ctx.empStatus, '');
    const editIdRaw = el<HTMLInputElement>('#emp-edit-id').value;
    const editIdNum = editIdRaw ? Number(editIdRaw) : null;
    if (editIdNum !== null && (!Number.isInteger(editIdNum) || editIdNum <= 0)) return;
    const coreParsed = validateEmployeeCoreFields({
      fullName: el<HTMLInputElement>('#emp-name').value,
      fnr: el<HTMLInputElement>('#emp-fnr').value,
      isCreate: editIdNum === null,
    });
    if (!coreParsed.ok) {
      setStatus(ctx.empStatus, coreParsed.error);
      return;
    }
    const extraAmtParsed = parseStandingExtraTaxAmount(
      el<HTMLInputElement>('#emp-extra-tax-amount').value,
    );
    if (!extraAmtParsed.ok) {
      setStatus(ctx.empStatus, extraAmtParsed.error);
      return;
    }
    const extraPctParsed = parseStandingExtraTaxMinPercent(
      el<HTMLInputElement>('#emp-extra-tax-min-percent').value,
    );
    if (!extraPctParsed.ok) {
      setStatus(ctx.empStatus, extraPctParsed.error);
      return;
    }
    const btn = el<HTMLButtonElement>('#emp-save');
    savingEmployee = true;
    btn.disabled = true;
    const fpRate = el<HTMLSelectElement>('#emp-fp-rate').value || null;
    const common = {
      full_name: coreParsed.fullName,
      employee_number: el<HTMLInputElement>('#emp-number').value.trim() || null,
      email: el<HTMLInputElement>('#emp-email').value.trim() || null,
      bank_account: el<HTMLInputElement>('#emp-bank').value.trim() || null,
      address_line: el<HTMLInputElement>('#emp-address').value.trim() || null,
      postal_code: el<HTMLInputElement>('#emp-postal').value.trim() || null,
      city: el<HTMLInputElement>('#emp-city').value.trim() || null,
      feriepenger_rate: fpRate,
      extra_tax_amount: extraAmtParsed.value,
      extra_tax_min_percent: extraPctParsed.value,
    };
    const op =
      editIdNum !== null
        ? updateEmployee(ctx.company.id, editIdNum, {
            ...common,
            clear_feriepenger_rate: fpRate === null,
            clear_extra_tax_amount: extraAmtParsed.value === null,
            clear_extra_tax_min_percent: extraPctParsed.value === null,
          })
        : createEmployee(ctx.company.id, {
            ...common,
            fnr: coreParsed.fnr,
          });
    void op
      .then(() => {
        closeEmployeeForm();
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.empStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre den ansatte.',
        );
      })
      .finally(() => {
        savingEmployee = false;
        btn.disabled = false;
      });
  });

  ctx.taxcardForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingTaxcard || !mayWrite(ctx)) return;
    setStatus(ctx.tcStatus, '');
    const draft = validateManualSkattekortDraft({
      skattekortType: el<HTMLSelectElement>('#tc-type').value,
      year: el<HTMLInputElement>('#tc-year').value,
      tabellnummer: el<HTMLInputElement>('#tc-tabell').value,
      prosent: el<HTMLInputElement>('#tc-prosent').value,
      frikortBelop: el<HTMLInputElement>('#tc-frikort').value,
      frikortBrukt: el<HTMLInputElement>('#tc-frikort-brukt').value,
    });
    if (!draft.ok) {
      setStatus(ctx.tcStatus, draft.error);
      return;
    }
    const empId = Number(el<HTMLInputElement>('#tc-emp-id').value);
    if (!Number.isInteger(empId) || empId <= 0) return;
    const btn = el<HTMLButtonElement>('#tc-save');
    savingTaxcard = true;
    btn.disabled = true;
    void setManualSkattekort(ctx.company.id, empId, draft.payload)
      .then(() => {
        closeTaxcardForm();
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.tcStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre skattekortet.',
        );
      })
      .finally(() => {
        savingTaxcard = false;
        btn.disabled = false;
      });
  });

  ctx.employmentForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingEmployment || !mayWrite(ctx)) return;
    setStatus(ctx.afStatus, '');
    if (occupationPicker.hasUnselectedSearchText()) {
      setStatus(
        ctx.afStatus,
        t(
          'Velg en yrkeskode fra søkelisten, eller tøm søkefeltet for å lagre uten yrkeskode.',
          'Select an occupation code from the search list, or clear the search box to save without one.',
        ),
      );
      return;
    }
    const draft = validateEmploymentDraft({
      startDate: el<HTMLInputElement>('#af-start').value,
      monthlySalary: el<HTMLInputElement>('#af-salary').value,
      ftePercent: el<HTMLInputElement>('#af-fte').value,
      hoursPerWeek: el<HTMLInputElement>('#af-hours').value,
      occupationCode: occupationPicker.getCode(),
      arbeidsforholdId: el<HTMLInputElement>('#af-id').value,
      salaryType: el<HTMLSelectElement>('#af-salary-type').value,
      endDate: el<HTMLInputElement>('#af-end').value,
      endReason: el<HTMLSelectElement>('#af-end-reason').value,
    });
    if (!draft.ok) {
      setStatus(ctx.afStatus, draft.error);
      return;
    }
    const empId = Number(el<HTMLInputElement>('#af-emp-id').value);
    const editAfIdRaw = el<HTMLInputElement>('#af-edit-id').value;
    const editAfIdNum = editAfIdRaw ? Number(editAfIdRaw) : null;
    if (editAfIdNum !== null && (!Number.isInteger(editAfIdNum) || editAfIdNum <= 0)) return;
    if (editAfIdNum === null && (!Number.isInteger(empId) || empId <= 0)) return;
    const btn = el<HTMLButtonElement>('#af-save');
    savingEmployment = true;
    btn.disabled = true;
    const op =
      editAfIdNum !== null
        ? updateEmployment(ctx.company.id, editAfIdNum, {
          start_date: draft.payload.start_date,
          monthly_salary: draft.payload.monthly_salary,
          fte_percent: draft.payload.fte_percent,
          hours_per_week: draft.payload.hours_per_week,
          occupation_code: draft.payload.occupation_code,
          salary_type: draft.payload.salary_type,
          remuneration_type: draft.payload.remuneration_type,
          end_date: draft.payload.end_date,
          clear_end_date: draft.payload.end_date === null,
          end_reason: draft.payload.end_reason,
        })
      : createEmployment(ctx.company.id, empId, draft.payload);
    void op
      .then(() => {
        closeEmploymentForm();
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.afStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre arbeidsforholdet.',
        );
      })
      .finally(() => {
        savingEmployment = false;
        btn.disabled = false;
      });
  });

  const skattekortYearInput = el<HTMLInputElement>('#skattekort-year');
  skattekortYearInput.value = osloToday().slice(0, 4);

  el('#fetch-skattekort-btn').addEventListener('click', () => {
    if (fetchingSkattekort || !mayWrite(ctx)) return;
    const year = parseYearInput(skattekortYearInput.value);
    if (year === null) {
      setStatus(
        ctx.fetchStatus,
        t(
          'Oppgi et gyldig inntektsår mellom 2020 og 2100.',
          'Enter a valid income year between 2020 and 2100.',
        ),
      );
      return;
    }
    const btn = el<HTMLButtonElement>('#fetch-skattekort-btn');
    fetchingSkattekort = true;
    btn.disabled = true;
    btn.textContent = t('Henter skattekort …', 'Fetching tax cards …');
    setStatus(ctx.fetchStatus, '');
    void fetchSkattekort(ctx.company.id, year)
      .then(async (res) => {
        if (ctx.showInactiveEmployees) {
          await refreshSafely(ctx);
        } else {
          renderEmployees(res.employees as ExtendedEmployee[]);
        }
        const statusInfo = formatSkattekortFetchStatus(res);
        setStatus(
          ctx.fetchStatus,
          statusInfo.text,
          statusInfo.tone === 'ok' ? 'ok' : undefined,
        );
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.fetchStatus,
          err instanceof ApiError
            ? err.message
            : 'Klarte ikke å hente skattekort fra Skatteetaten.',
        );
      })
      .finally(() => {
        fetchingSkattekort = false;
        btn.disabled = false;
        btn.textContent = t(
          'Hent skattekort fra Skatteetaten',
          'Fetch tax cards from Skatteetaten',
        );
      });
  });

  return {
    renderEmployees,
    openEmploymentForm,
    scrubSensitiveInputs,
  };
}

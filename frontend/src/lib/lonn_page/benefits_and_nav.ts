import { ApiError, type NavRefundListResponse } from '../api';
import {
  createEmployeeBenefit,
  createEmployeeDeduction,
  createPayCode,
  deleteEmployeeBenefit,
  deleteEmployeeDeduction,
  deletePayCode,
  updateEmployeeBenefit,
  updateEmployeeDeduction,
  type BenefitKind,
  type CarFuelType,
  type CustomPayCode,
  type DeductionKind,
  type EmployeeBenefit,
  type EmployeeDeduction,
  type PayCodeCategory,
} from '../api_hr';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, isoDate, kroner, osloToday } from '../format';
import {
  EKOM_MONTHLY_CAP_2026,
  PAY_CODE_CATEGORY_OPTIONS,
  benefitKindLabel,
  carFuelTypeLabel,
  carFuelTypeSurchargeText,
  deductionKindLabel,
  estimateFirmabilMonthly,
  payCodeCategoryLabel,
} from '../hr';
import { t } from '../i18n';
import { formatAccountNumber } from '../lonn';
import {
  validateBenefitDraft,
  validateDeductionDraft,
  validatePayCodeDraft,
} from './benefits_validation';
import { createNavRefundsController } from './nav_refunds';
import {
  cell,
  dataCell,
  mayWrite,
  normalizeDecimal,
  refreshSafely,
  type LonnPageContext,
} from './state';

export interface BenefitsAndNavController {
  syncBenefitFields(): void;
  syncPayCodeCategoryDefaults(): void;
  renderBenefits(list: EmployeeBenefit[]): void;
  renderDeductions(list: EmployeeDeduction[]): void;
  renderPayCodes(list: CustomPayCode[]): void;
  renderNavRefunds(data: NavRefundListResponse): void;
  scrubSensitiveInputs(): void;
}

export function createBenefitsAndNavController(ctx: LonnPageContext): BenefitsAndNavController {
  const navRefunds = createNavRefundsController(ctx);
  let savingBenefit = false;
  let savingDeduction = false;
  let savingPaycode = false;

  function scrubBenefitForm(): void {
    show(ctx.benefitForm, false);
    for (const id of ['#ben-desc', '#ben-car-price', '#ben-car-year', '#ben-value', '#ben-end']) {
      el<HTMLInputElement>(id).value = '';
    }
  }

  function scrubDeductionForm(): void {
    show(ctx.deductionForm, false);
    for (const id of [
      '#ded-creditor',
      '#ded-account',
      '#ded-kid',
      '#ded-amount',
      '#ded-percent',
      '#ded-total-debt',
      '#ded-end',
    ]) {
      el<HTMLInputElement>(id).value = '';
    }
  }

  function scrubSensitiveInputs(): void {
    scrubBenefitForm();
    scrubDeductionForm();
    show(ctx.paycodeForm, false);
    navRefunds.scrubNavInputs();
  }
  function syncBenefitFields(): void {
    const kind = el<HTMLSelectElement>('#ben-kind').value as BenefitKind;
    const isCar = kind === 'firmabil';
    show(el('#ben-car-price-wrap'), isCar);
    show(el('#ben-car-year-wrap'), isCar);
    show(el('#ben-car-fuel-wrap'), isCar);
    const valInput = el<HTMLInputElement>('#ben-value');
    const hint = el('#ben-value-hint');
    if (kind === 'ekom') {
      valInput.placeholder = `${EKOM_MONTHLY_CAP_2026},00`;
      hint.textContent =
        'EKOM: maks 4 392 kr/år (366,00 kr/mnd). La feltet stå tomt for standardsats.';
    } else if (isCar) {
      const priceNum = Number(normalizeDecimal(el<HTMLInputElement>('#ben-car-price').value));
      const yearRaw = el<HTMLInputElement>('#ben-car-year').value.trim();
      const firstYear = yearRaw ? Number(yearRaw) : null;
      const fuelRaw = el<HTMLSelectElement>('#ben-car-fuel').value;
      const fuelType = (fuelRaw || null) as CarFuelType | null;
      const startVal = el<HTMLInputElement>('#ben-start').value;
      const fallbackYear = new Date().getFullYear();
      const startYear = startVal ? Number(startVal.slice(0, 4)) : fallbackYear;
      const previewYear = Number.isFinite(startYear) && startYear >= 2020 ? startYear : fallbackYear;
      const est = estimateFirmabilMonthly(priceNum, firstYear, previewYear, fuelType);
      if (previewYear >= 2027) {
        if (est && fuelType) {
          valInput.placeholder = est.replace('.', ',');
          hint.textContent = `Beregnet ${previewYear} firmabilfordel: ${kroner(est)}/mnd (20 % av listepris + ${carFuelTypeSurchargeText(fuelType)}/år for ${carFuelTypeLabel(fuelType)}). La feltet stå tomt for automatisk beregning per lønnsår.`;
        } else if (Number.isFinite(priceNum) && priceNum > 0 && !fuelType) {
          valInput.placeholder = '';
          hint.textContent =
            'Velg drivlinje for automatisk 2027-beregning (20 % av listepris + fast kostnadstillegg), eller oppgi månedlig verdi manuelt.';
        } else {
          valInput.placeholder = '';
          hint.textContent =
            'Oppgi listepris som ny og velg drivlinje for automatisk firmabilberegning fra 2027.';
        }
      } else if (est) {
        valInput.placeholder = est.replace('.', ',');
        const bracketText = previewYear <= 2025 ? '362 300 kr' : '370 300 kr';
        hint.textContent = `Beregnet ${previewYear} firmabilfordel: ${kroner(est)}/mnd (30 % inntil ${bracketText} + 20 % over). La feltet stå tomt for automatisk beregning per lønnsår.`;
      } else {
        valInput.placeholder = '';
        hint.textContent = 'Oppgi listepris som ny for automatisk firmabilberegning.';
      }
    } else {
      valInput.placeholder = '';
      hint.textContent = 'Oppgi skattepliktig verdi per måned (kr).';
    }
  }

  function syncPayCodeCategoryDefaults(): void {
    const cat = el<HTMLSelectElement>('#pc-category').value as PayCodeCategory;
    const def = PAY_CODE_CATEGORY_OPTIONS.find((item) => item.code === cat);
    if (!def) return;
    el<HTMLInputElement>('#pc-account').value = def.defaultAccount;
    el<HTMLInputElement>('#pc-amelding').value = def.defaultAmelding;
    el<HTMLInputElement>('#pc-aga').checked = def.defaultAga;
    el<HTMLInputElement>('#pc-fp').checked = def.defaultFeriepenger;
  }

  function renderBenefits(list: EmployeeBenefit[]): void {
    const writable = mayWrite(ctx);
    const tbody = el('#benefits-body');
    tbody.replaceChildren(
      ...list.map((b) => {
        const tr = document.createElement('tr');
        const period = `${isoDate(b.start_date)}${b.end_date ? ` – ${isoDate(b.end_date)}` : ' →'}`;
        const stTd = document.createElement('td');
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.dataset.tone = b.active ? 'positive' : 'neutral';
        badge.textContent = b.active ? 'Aktiv' : 'Inaktiv';
        stTd.append(badge);

        const descTd = document.createElement('td');
        const descName = document.createElement('span');
        descName.setAttribute('data-no-translate', '');
        descName.textContent = b.description;
        const kindSpan = document.createElement('span');
        kindSpan.textContent = benefitKindLabel(b.benefit_kind);
        descTd.append(descName, ' · ', kindSpan);
        if (b.benefit_kind === 'firmabil' && b.car_fuel_type) {
          const fuelBadge = document.createElement('span');
          fuelBadge.className = 'badge ben-fuel-badge';
          fuelBadge.textContent = carFuelTypeLabel(b.car_fuel_type);
          descTd.append(' ', fuelBadge);
        }

        tr.append(
          dataCell(`${b.employee_name} (${b.fnr_masked})`),
          descTd,
          cell(kroner(b.monthly_taxable_value), 'num'),
          cell(period),
          stTd,
        );

        const actTd = document.createElement('td');
        if (writable) {
          const wrap = document.createElement('span');
          wrap.className = 'table-actions';

          let rowBusy = false;
          const toggleBtn = document.createElement('button');
          toggleBtn.type = 'button';
          toggleBtn.className = 'btn btn-ghost btn-small';
          toggleBtn.textContent = b.active ? 'Deaktiver' : 'Aktiver';
          toggleBtn.addEventListener('click', () => {
            if (rowBusy || !mayWrite(ctx)) return;
            rowBusy = true;
            toggleBtn.disabled = true;
            void updateEmployeeBenefit(ctx.company.id, b.id, { active: !b.active })
              .then(() => {
                setStatus(
                  ctx.benefitsStatus,
                  b.active
                    ? t('Naturalytelsen er deaktivert.', 'Benefit deactivated.')
                    : t('Naturalytelsen er aktivert.', 'Benefit activated.'),
                  'ok',
                );
                return refreshSafely(ctx);
              })
              .catch((err: unknown) => {
                setStatus(
                  ctx.benefitsStatus,
                  err instanceof ApiError
                    ? err.message
                    : 'Klarte ikke å oppdatere naturalytelsen.',
                );
              })
              .finally(() => {
                rowBusy = false;
                toggleBtn.disabled = false;
              });
          });

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn btn-ghost btn-small';
          delBtn.textContent = 'Slett';
          delBtn.addEventListener('click', () => {
            if (rowBusy || !mayWrite(ctx)) return;
            rowBusy = true;
            delBtn.disabled = true;
            void deleteEmployeeBenefit(ctx.company.id, b.id)
              .then(() => {
                setStatus(
                  ctx.benefitsStatus,
                  t('Naturalytelsen er slettet.', 'Benefit deleted.'),
                  'ok',
                );
                return refreshSafely(ctx);
              })
              .catch((err: unknown) => {
                setStatus(
                  ctx.benefitsStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å slette naturalytelsen.',
                );
              })
              .finally(() => {
                rowBusy = false;
                delBtn.disabled = false;
              });
          });

          wrap.append(toggleBtn, delBtn);
          actTd.append(wrap);
        }
        tr.append(actTd);
        return tr;
      }),
    );
    show(el('#benefits-wrap'), list.length > 0);
    show(el('#benefits-empty'), list.length === 0);
  }

  function renderDeductions(list: EmployeeDeduction[]): void {
    const writable = mayWrite(ctx);
    const tbody = el('#deductions-body');
    tbody.replaceChildren(
      ...list.map((d) => {
        const tr = document.createElement('tr');
        const rule = d.monthly_amount
          ? kroner(d.monthly_amount)
          : d.percent_of_gross
            ? `${formatDecimalInput(d.percent_of_gross)} % av brutto`
            : '–';
        const debtText =
          d.total_debt_amount !== null
            ? `${kroner(d.deducted_so_far)} / rest ${kroner(d.remaining_debt ?? '0.00')}`
            : `Trukket ${kroner(d.deducted_so_far)}`;
        const payInfo = [
          d.creditor_account ? formatAccountNumber(d.creditor_account) : null,
          d.kid ? `KID ${d.kid}` : null,
        ]
          .filter(Boolean)
          .join(' · ');
        const stTd = document.createElement('td');
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.dataset.tone = d.active ? 'positive' : 'neutral';
        badge.textContent = d.active ? 'Aktiv' : 'Inaktiv';
        stTd.append(badge);

        const credTd = document.createElement('td');
        const credName = document.createElement('span');
        credName.setAttribute('data-no-translate', '');
        credName.textContent = d.creditor_name;
        const kindSpan = document.createElement('span');
        kindSpan.textContent = deductionKindLabel(d.deduction_kind);
        credTd.append(credName, ' · ', kindSpan);

        tr.append(
          dataCell(`${d.employee_name} (${d.fnr_masked})`),
          credTd,
          cell(rule, 'num'),
          cell(debtText, 'num'),
          payInfo ? dataCell(payInfo) : cell('–'),
          stTd,
        );

        const actTd = document.createElement('td');
        if (writable) {
          const wrap = document.createElement('span');
          wrap.className = 'table-actions';

          let rowBusy = false;
          const toggleBtn = document.createElement('button');
          toggleBtn.type = 'button';
          toggleBtn.className = 'btn btn-ghost btn-small';
          toggleBtn.textContent = d.active ? 'Deaktiver' : 'Aktiver';
          toggleBtn.addEventListener('click', () => {
            if (rowBusy || !mayWrite(ctx)) return;
            rowBusy = true;
            toggleBtn.disabled = true;
            void updateEmployeeDeduction(ctx.company.id, d.id, { active: !d.active })
              .then(() => {
                setStatus(
                  ctx.deductionsStatus,
                  d.active
                    ? t('Trekket er deaktivert.', 'Deduction deactivated.')
                    : t('Trekket er aktivert.', 'Deduction activated.'),
                  'ok',
                );
                return refreshSafely(ctx);
              })
              .catch((err: unknown) => {
                setStatus(
                  ctx.deductionsStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å oppdatere trekket.',
                );
              })
              .finally(() => {
                rowBusy = false;
                toggleBtn.disabled = false;
              });
          });

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn btn-ghost btn-small';
          delBtn.textContent = 'Slett';
          delBtn.addEventListener('click', () => {
            if (rowBusy || !mayWrite(ctx)) return;
            rowBusy = true;
            delBtn.disabled = true;
            void deleteEmployeeDeduction(ctx.company.id, d.id)
              .then(() => {
                setStatus(
                  ctx.deductionsStatus,
                  t('Trekket er slettet.', 'Deduction deleted.'),
                  'ok',
                );
                return refreshSafely(ctx);
              })
              .catch((err: unknown) => {
                setStatus(
                  ctx.deductionsStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å slette trekket.',
                );
              })
              .finally(() => {
                rowBusy = false;
                delBtn.disabled = false;
              });
          });

          wrap.append(toggleBtn, delBtn);
          actTd.append(wrap);
        }
        tr.append(actTd);
        return tr;
      }),
    );
    show(el('#deductions-wrap'), list.length > 0);
    show(el('#deductions-empty'), list.length === 0);
  }

  function renderPayCodes(list: CustomPayCode[]): void {
    ctx.payCodes = list;
    const writable = mayWrite(ctx);
    const tbody = el('#paycodes-body');
    tbody.replaceChildren(
      ...list.map((pc) => {
        const tr = document.createElement('tr');
        const flags = [
          pc.aga_liable ? 'AGA' : 'Uten AGA',
          pc.feriepenger_eligible ? 'FP' : 'Uten FP',
          pc.taxable ? 'Skattepliktig' : 'Skattefri',
        ].join(' · ');
        tr.append(
          dataCell(pc.code),
          dataCell(pc.name),
          cell(payCodeCategoryLabel(pc.category)),
          dataCell(pc.gl_account),
          cell(flags),
          dataCell(pc.amelding_beskrivelse),
        );
        const actTd = document.createElement('td');
        if (writable) {
          let deleting = false;
          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn btn-ghost btn-small';
          delBtn.textContent = 'Slett';
          delBtn.addEventListener('click', () => {
            if (deleting || !mayWrite(ctx)) return;
            deleting = true;
            delBtn.disabled = true;
            void deletePayCode(ctx.company.id, pc.id)
              .then(() => {
                setStatus(
                  ctx.paycodesStatus,
                  t('Lønnsarten er slettet.', 'Pay code deleted.'),
                  'ok',
                );
                return refreshSafely(ctx);
              })
              .catch((err: unknown) => {
                setStatus(
                  ctx.paycodesStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å slette lønnsarten.',
                );
              })
              .finally(() => {
                deleting = false;
                delBtn.disabled = false;
              });
          });
          actTd.append(delBtn);
        }
        tr.append(actTd);
        return tr;
      }),
    );
    show(el('#paycodes-wrap'), list.length > 0);
    show(el('#paycodes-empty'), list.length === 0);
  }

  el('#toggle-benefit-form').addEventListener('click', () => {
    setStatus(ctx.benefitFormStatus, '');
    if (ctx.benefitForm.hidden) {
      show(ctx.benefitForm, true);
      syncBenefitFields();
    } else {
      scrubBenefitForm();
    }
  });
  el('#ben-cancel-btn').addEventListener('click', scrubBenefitForm);
  el('#ben-kind').addEventListener('change', () => {
    el<HTMLInputElement>('#ben-value').value = '';
    syncBenefitFields();
  });
  el('#ben-car-price').addEventListener('input', syncBenefitFields);
  el('#ben-car-year').addEventListener('input', syncBenefitFields);
  el('#ben-car-fuel').addEventListener('change', syncBenefitFields);
  el('#ben-start').addEventListener('change', syncBenefitFields);

  el('#toggle-deduction-form').addEventListener('click', () => {
    setStatus(ctx.deductionFormStatus, '');
    if (ctx.deductionForm.hidden) {
      show(ctx.deductionForm, true);
    } else {
      scrubDeductionForm();
    }
  });
  el('#ded-cancel-btn').addEventListener('click', scrubDeductionForm);

  el('#toggle-paycode-form').addEventListener('click', () => {
    setStatus(ctx.paycodeFormStatus, '');
    show(ctx.paycodeForm, ctx.paycodeForm.hidden);
  });
  el('#pc-cancel-btn').addEventListener('click', () => show(ctx.paycodeForm, false));
  el('#pc-category').addEventListener('change', syncPayCodeCategoryDefaults);

  ctx.benefitForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingBenefit || !mayWrite(ctx)) return;
    setStatus(ctx.benefitFormStatus, '');
    const draft = validateBenefitDraft({
      employeeId: el<HTMLSelectElement>('#ben-emp').value,
      benefitKind: el<HTMLSelectElement>('#ben-kind').value as BenefitKind,
      description: el<HTMLInputElement>('#ben-desc').value,
      monthlyTaxableValue: el<HTMLInputElement>('#ben-value').value,
      carListPrice: el<HTMLInputElement>('#ben-car-price').value,
      carFirstRegYear: el<HTMLInputElement>('#ben-car-year').value,
      carFuelType: el<HTMLSelectElement>('#ben-car-fuel').value,
      startDate: el<HTMLInputElement>('#ben-start').value,
      endDate: el<HTMLInputElement>('#ben-end').value,
    });
    if (!draft.ok) {
      setStatus(ctx.benefitFormStatus, draft.error);
      return;
    }
    const btn = el<HTMLButtonElement>('#ben-save-btn');
    savingBenefit = true;
    btn.disabled = true;
    void createEmployeeBenefit(ctx.company.id, draft.payload)
      .then(() => {
        ctx.benefitForm.reset();
        el<HTMLInputElement>('#ben-start').value = osloToday();
        syncBenefitFields();
        scrubBenefitForm();
        setStatus(ctx.benefitsStatus, 'Naturalytelsen er registrert.', 'ok');
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.benefitFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre naturalytelsen.',
        );
      })
      .finally(() => {
        savingBenefit = false;
        btn.disabled = false;
      });
  });

  ctx.deductionForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingDeduction || !mayWrite(ctx)) return;
    setStatus(ctx.deductionFormStatus, '');
    const draft = validateDeductionDraft({
      employeeId: el<HTMLSelectElement>('#ded-emp').value,
      deductionKind: el<HTMLSelectElement>('#ded-kind').value as DeductionKind,
      creditorName: el<HTMLInputElement>('#ded-creditor').value,
      creditorAccount: el<HTMLInputElement>('#ded-account').value,
      kid: el<HTMLInputElement>('#ded-kid').value,
      monthlyAmount: el<HTMLInputElement>('#ded-amount').value,
      percentOfGross: el<HTMLInputElement>('#ded-percent').value,
      totalDebtAmount: el<HTMLInputElement>('#ded-total-debt').value,
      startDate: el<HTMLInputElement>('#ded-start').value,
      endDate: el<HTMLInputElement>('#ded-end').value,
    });
    if (!draft.ok) {
      setStatus(ctx.deductionFormStatus, draft.error);
      return;
    }
    const btn = el<HTMLButtonElement>('#ded-save-btn');
    savingDeduction = true;
    btn.disabled = true;
    void createEmployeeDeduction(ctx.company.id, draft.payload)
      .then(() => {
        ctx.deductionForm.reset();
        el<HTMLInputElement>('#ded-start').value = osloToday();
        scrubDeductionForm();
        setStatus(ctx.deductionsStatus, 'Det faste trekket er registrert.', 'ok');
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.deductionFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre det faste trekket.',
        );
      })
      .finally(() => {
        savingDeduction = false;
        btn.disabled = false;
      });
  });

  ctx.paycodeForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    if (savingPaycode || !mayWrite(ctx)) return;
    setStatus(ctx.paycodeFormStatus, '');
    const draft = validatePayCodeDraft({
      code: el<HTMLInputElement>('#pc-code').value,
      name: el<HTMLInputElement>('#pc-name').value,
      category: el<HTMLSelectElement>('#pc-category').value as PayCodeCategory,
      glAccount: el<HTMLInputElement>('#pc-account').value,
      ameldingBeskrivelse: el<HTMLInputElement>('#pc-amelding').value,
      agaLiable: el<HTMLInputElement>('#pc-aga').checked,
      feriepengerEligible: el<HTMLInputElement>('#pc-fp').checked,
      taxable: el<HTMLInputElement>('#pc-taxable').checked,
    });
    if (!draft.ok) {
      setStatus(ctx.paycodeFormStatus, draft.error);
      return;
    }
    const btn = el<HTMLButtonElement>('#pc-save-btn');
    savingPaycode = true;
    btn.disabled = true;
    void createPayCode(ctx.company.id, draft.payload)
      .then(() => {
        ctx.paycodeForm.reset();
        el<HTMLSelectElement>('#pc-category').value = 'styrehonorar';
        syncPayCodeCategoryDefaults();
        show(ctx.paycodeForm, false);
        setStatus(ctx.paycodesStatus, 'Lønnsarten er opprettet.', 'ok');
        return refreshSafely(ctx);
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.paycodeFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å opprette lønnsarten.',
        );
      })
      .finally(() => {
        savingPaycode = false;
        btn.disabled = false;
      });
  });

  return {
    syncBenefitFields,
    syncPayCodeCategoryDefaults,
    renderBenefits,
    renderDeductions,
    renderPayCodes,
    renderNavRefunds: navRefunds.renderNavRefunds,
    scrubSensitiveInputs,
  };
}

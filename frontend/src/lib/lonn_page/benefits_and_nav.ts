import {
  ApiError,
  createNavRefund,
  markNavRefundPaid,
  reverseNavRefund,
  type NavRefundKind,
  type NavRefundListResponse,
} from '../api';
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
  type CustomPayCode,
  type DeductionKind,
  type EmployeeBenefit,
  type EmployeeDeduction,
  type PayCodeCategory,
} from '../api_hr';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner, todayIso } from '../format';
import {
  EKOM_MONTHLY_CAP_2026,
  PAY_CODE_CATEGORY_OPTIONS,
  benefitKindLabel,
  deductionKindLabel,
  estimateFirmabilMonthly2026,
  payCodeCategoryLabel,
} from '../hr';
import { t } from '../i18n';
import { formatAccountNumber, navRefundKindLabel, navRefundStatusMeta } from '../lonn';
import { cell, mayWrite, normalizeDecimal, type LonnPageContext } from './state';

export interface BenefitsAndNavController {
  syncBenefitFields(): void;
  syncPayCodeCategoryDefaults(): void;
  renderBenefits(list: EmployeeBenefit[]): void;
  renderDeductions(list: EmployeeDeduction[]): void;
  renderPayCodes(list: CustomPayCode[]): void;
  renderNavRefunds(data: NavRefundListResponse): void;
}

export function createBenefitsAndNavController(ctx: LonnPageContext): BenefitsAndNavController {
  function syncBenefitFields(): void {
    const kind = el<HTMLSelectElement>('#ben-kind').value as BenefitKind;
    const isCar = kind === 'firmabil';
    show(el('#ben-car-price-wrap'), isCar);
    show(el('#ben-car-year-wrap'), isCar);
    const valInput = el<HTMLInputElement>('#ben-value');
    const hint = el('#ben-value-hint');
    if (kind === 'ekom') {
      valInput.placeholder = `${EKOM_MONTHLY_CAP_2026},00`;
      hint.textContent =
        'EKOM 2026: maks 4 392 kr/år (366,00 kr/mnd). La feltet stå tomt for standardsats.';
    } else if (isCar) {
      const priceNum = Number(normalizeDecimal(el<HTMLInputElement>('#ben-car-price').value));
      const yearRaw = el<HTMLInputElement>('#ben-car-year').value.trim();
      const firstYear = yearRaw ? Number(yearRaw) : null;
      const startVal = el<HTMLInputElement>('#ben-start').value;
      const startYear = startVal ? Number(startVal.slice(0, 4)) : 2026;
      const previewYear = Number.isFinite(startYear) && startYear >= 2020 ? startYear : 2026;
      const est = estimateFirmabilMonthly2026(priceNum, firstYear, previewYear);
      if (est) {
        valInput.placeholder = est.replace('.', ',');
        hint.textContent = `Beregnet 2026 firmabilfordel: ${kroner(est)}/mnd (30 % inntil 370 300 kr + 20 % over). La feltet stå tomt for automatisk beregning per lønnsår.`;
      } else {
        valInput.placeholder = '';
        hint.textContent = 'Oppgi listepris som ny for automatisk 2026 firmabilberegning.';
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

        tr.append(
          cell(`${b.employee_name} (${b.fnr_masked})`),
          cell(`${b.description} · ${benefitKindLabel(b.benefit_kind)}`),
          cell(kroner(b.monthly_taxable_value), 'num'),
          cell(period),
          stTd,
        );

        const actTd = document.createElement('td');
        if (writable) {
          const wrap = document.createElement('span');
          wrap.className = 'table-actions';

          const toggleBtn = document.createElement('button');
          toggleBtn.type = 'button';
          toggleBtn.className = 'btn btn-ghost btn-small';
          toggleBtn.textContent = b.active ? 'Deaktiver' : 'Aktiver';
          toggleBtn.addEventListener('click', () => {
            toggleBtn.disabled = true;
            void updateEmployeeBenefit(ctx.company.id, b.id, { active: !b.active })
              .then(() => ctx.actions.refreshAll())
              .catch((err: unknown) => {
                setStatus(
                  ctx.benefitsStatus,
                  err instanceof ApiError
                    ? err.message
                    : 'Klarte ikke å oppdatere naturalytelsen.',
                );
              })
              .finally(() => {
                toggleBtn.disabled = false;
              });
          });

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn btn-ghost btn-small';
          delBtn.textContent = 'Slett';
          delBtn.addEventListener('click', () => {
            delBtn.disabled = true;
            void deleteEmployeeBenefit(ctx.company.id, b.id)
              .then(() => ctx.actions.refreshAll())
              .catch((err: unknown) => {
                setStatus(
                  ctx.benefitsStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å slette naturalytelsen.',
                );
              })
              .finally(() => {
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
            ? `${d.percent_of_gross} % av brutto`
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

        tr.append(
          cell(`${d.employee_name} (${d.fnr_masked})`),
          cell(`${d.creditor_name} · ${deductionKindLabel(d.deduction_kind)}`),
          cell(rule, 'num'),
          cell(debtText, 'num'),
          cell(payInfo || '–'),
          stTd,
        );

        const actTd = document.createElement('td');
        if (writable) {
          const wrap = document.createElement('span');
          wrap.className = 'table-actions';

          const toggleBtn = document.createElement('button');
          toggleBtn.type = 'button';
          toggleBtn.className = 'btn btn-ghost btn-small';
          toggleBtn.textContent = d.active ? 'Deaktiver' : 'Aktiver';
          toggleBtn.addEventListener('click', () => {
            toggleBtn.disabled = true;
            void updateEmployeeDeduction(ctx.company.id, d.id, { active: !d.active })
              .then(() => ctx.actions.refreshAll())
              .catch((err: unknown) => {
                setStatus(
                  ctx.deductionsStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å oppdatere trekket.',
                );
              })
              .finally(() => {
                toggleBtn.disabled = false;
              });
          });

          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn btn-ghost btn-small';
          delBtn.textContent = 'Slett';
          delBtn.addEventListener('click', () => {
            delBtn.disabled = true;
            void deleteEmployeeDeduction(ctx.company.id, d.id)
              .then(() => ctx.actions.refreshAll())
              .catch((err: unknown) => {
                setStatus(
                  ctx.deductionsStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å slette trekket.',
                );
              })
              .finally(() => {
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
          cell(pc.code),
          cell(pc.name),
          cell(payCodeCategoryLabel(pc.category)),
          cell(pc.gl_account),
          cell(flags),
          cell(pc.amelding_beskrivelse),
        );
        const actTd = document.createElement('td');
        if (writable) {
          const delBtn = document.createElement('button');
          delBtn.type = 'button';
          delBtn.className = 'btn btn-ghost btn-small';
          delBtn.textContent = 'Slett';
          delBtn.addEventListener('click', () => {
            delBtn.disabled = true;
            void deletePayCode(ctx.company.id, pc.id)
              .then(() => ctx.actions.refreshAll())
              .catch((err: unknown) => {
                setStatus(
                  ctx.paycodesStatus,
                  err instanceof ApiError ? err.message : 'Klarte ikke å slette lønnsarten.',
                );
              })
              .finally(() => {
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

  function renderNavRefunds(data: NavRefundListResponse): void {
    el('#nav-sum-outstanding').textContent = kroner(data.outstanding_receivable);
    el('#nav-sum-received').textContent = kroner(data.received_ytd);
    el('#nav-sum-aga').textContent = kroner(data.total_aga_reduction);

    const writable = mayWrite(ctx);
    const tbody = el('#nav-body');
    tbody.replaceChildren(
      ...data.claims.map((claim) => {
        const tr = document.createElement('tr');
        const st = navRefundStatusMeta(claim.status);
        const statusTd = document.createElement('td');
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.dataset.tone = st.tone;
        badge.textContent = st.label;
        statusTd.append(badge);

        const periodDetail =
          `${navRefundKindLabel(claim.kind)}: ${isoDate(claim.period_from)} til ${isoDate(claim.period_to)}` +
          (claim.paid_date ? ` (utbetalt ${isoDate(claim.paid_date)})` : '') +
          (claim.reference ? ` · Ref. ${claim.reference}` : '');

        tr.append(
          cell(`${claim.employee_name} (${claim.fnr_masked})`),
          cell(periodDetail),
          statusTd,
          cell(kroner(claim.total_refund_amount), 'num'),
          cell(kroner(claim.aga_refund_amount), 'num'),
        );

        const actTd = document.createElement('td');
        if (writable && (claim.status === 'bokfort' || claim.status === 'utbetalt')) {
          const wrap = document.createElement('span');
          wrap.className = 'table-actions';
          if (claim.status === 'bokfort') {
            const payBtn = document.createElement('button');
            payBtn.type = 'button';
            payBtn.className = 'btn btn-primary btn-small';
            payBtn.textContent = 'Registrer utbetalt';
            payBtn.addEventListener('click', () => {
              const dateRaw = window.prompt(
                t(
                  'Oppgi utbetalingsdato fra NAV (ÅÅÅÅ-MM-DD):',
                  'Enter payment date from NAV (YYYY-MM-DD):',
                ),
                todayIso(),
              );
              if (!dateRaw) return;
              payBtn.disabled = true;
              setStatus(ctx.navListStatus, '');
              void markNavRefundPaid(ctx.company.id, claim.id, {
                paid_date: dateRaw.trim(),
                payment_account_code: '1920',
              })
                .then(() => {
                  setStatus(
                    ctx.navListStatus,
                    'Mottatt utbetaling fra NAV er bokført (1920 / 1579).',
                    'ok',
                  );
                  return ctx.actions.refreshAll();
                })
                .catch((err: unknown) => {
                  setStatus(
                    ctx.navListStatus,
                    err instanceof ApiError
                      ? err.message
                      : 'Klarte ikke å bokføre NAV-utbetaling.',
                  );
                })
                .finally(() => {
                  payBtn.disabled = false;
                });
            });
            wrap.append(payBtn);
          }

          const revBtn = document.createElement('button');
          revBtn.type = 'button';
          revBtn.className = 'btn btn-ghost btn-small';
          revBtn.textContent = 'Reverser';
          revBtn.addEventListener('click', () => {
            const reason = window.prompt(
              t(
                'Oppgi skriftlig begrunnelse for reversering av NAV-refusjonen (minst 5 tegn):',
                'Enter a written reason for reversing the NAV refund (at least 5 characters):',
              ),
            );
            if (reason === null) return;
            if (reason.trim().length < 5) {
              setStatus(ctx.navListStatus, 'Begrunnelsen må være minst 5 tegn.');
              return;
            }
            revBtn.disabled = true;
            setStatus(ctx.navListStatus, '');
            void reverseNavRefund(ctx.company.id, claim.id, reason.trim())
              .then(() => {
                setStatus(ctx.navListStatus, 'NAV-refusjonskravet er reversert.', 'ok');
                return ctx.actions.refreshAll();
              })
              .catch((err: unknown) => {
                setStatus(
                  ctx.navListStatus,
                  err instanceof ApiError
                    ? err.message
                    : 'Klarte ikke å reversere NAV-refusjonen.',
                );
              })
              .finally(() => {
                revBtn.disabled = false;
              });
          });
          wrap.append(revBtn);
          actTd.append(wrap);
        }
        tr.append(actTd);
        return tr;
      }),
    );
    show(el('#nav-wrap'), data.claims.length > 0);
    show(el('#nav-empty'), data.claims.length === 0);
  }

  el('#toggle-benefit-form').addEventListener('click', () => {
    setStatus(ctx.benefitFormStatus, '');
    show(ctx.benefitForm, ctx.benefitForm.hidden);
    syncBenefitFields();
  });
  el('#ben-cancel-btn').addEventListener('click', () => show(ctx.benefitForm, false));
  el('#ben-kind').addEventListener('change', () => {
    el<HTMLInputElement>('#ben-value').value = '';
    syncBenefitFields();
  });
  el('#ben-car-price').addEventListener('input', syncBenefitFields);
  el('#ben-car-year').addEventListener('input', syncBenefitFields);
  el('#ben-start').addEventListener('change', syncBenefitFields);

  el('#toggle-deduction-form').addEventListener('click', () => {
    setStatus(ctx.deductionFormStatus, '');
    show(ctx.deductionForm, ctx.deductionForm.hidden);
  });
  el('#ded-cancel-btn').addEventListener('click', () => show(ctx.deductionForm, false));

  el('#toggle-paycode-form').addEventListener('click', () => {
    setStatus(ctx.paycodeFormStatus, '');
    show(ctx.paycodeForm, ctx.paycodeForm.hidden);
  });
  el('#pc-cancel-btn').addEventListener('click', () => show(ctx.paycodeForm, false));
  el('#pc-category').addEventListener('change', syncPayCodeCategoryDefaults);

  ctx.benefitForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const btn = el<HTMLButtonElement>('#ben-save-btn');
    btn.disabled = true;
    setStatus(ctx.benefitFormStatus, '');
    const kind = el<HTMLSelectElement>('#ben-kind').value as BenefitKind;
    const valRaw = normalizeDecimal(el<HTMLInputElement>('#ben-value').value);
    const carPriceRaw = normalizeDecimal(el<HTMLInputElement>('#ben-car-price').value);
    const carYearRaw = el<HTMLInputElement>('#ben-car-year').value.trim();
    void createEmployeeBenefit(ctx.company.id, {
      employee_id: Number(el<HTMLSelectElement>('#ben-emp').value),
      benefit_kind: kind,
      description: el<HTMLInputElement>('#ben-desc').value.trim(),
      monthly_taxable_value: valRaw || null,
      car_list_price: kind === 'firmabil' && carPriceRaw ? carPriceRaw : null,
      car_first_reg_year: kind === 'firmabil' && carYearRaw ? Number(carYearRaw) : null,
      start_date: el<HTMLInputElement>('#ben-start').value,
      end_date: el<HTMLInputElement>('#ben-end').value || null,
    })
      .then(() => {
        ctx.benefitForm.reset();
        el<HTMLInputElement>('#ben-start').value = todayIso();
        show(ctx.benefitForm, false);
        setStatus(ctx.benefitsStatus, 'Naturalytelsen er registrert.', 'ok');
        return ctx.actions.refreshAll();
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.benefitFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre naturalytelsen.',
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  ctx.deductionForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const btn = el<HTMLButtonElement>('#ded-save-btn');
    btn.disabled = true;
    setStatus(ctx.deductionFormStatus, '');
    const amtRaw = normalizeDecimal(el<HTMLInputElement>('#ded-amount').value);
    const pctRaw = normalizeDecimal(el<HTMLInputElement>('#ded-percent').value);
    const debtRaw = normalizeDecimal(el<HTMLInputElement>('#ded-total-debt').value);
    void createEmployeeDeduction(ctx.company.id, {
      employee_id: Number(el<HTMLSelectElement>('#ded-emp').value),
      deduction_kind: el<HTMLSelectElement>('#ded-kind').value as DeductionKind,
      creditor_name: el<HTMLInputElement>('#ded-creditor').value.trim(),
      creditor_account: el<HTMLInputElement>('#ded-account').value.trim() || null,
      kid: el<HTMLInputElement>('#ded-kid').value.trim() || null,
      monthly_amount: amtRaw || null,
      percent_of_gross: pctRaw || null,
      total_debt_amount: debtRaw || null,
      start_date: el<HTMLInputElement>('#ded-start').value,
      end_date: el<HTMLInputElement>('#ded-end').value || null,
    })
      .then(() => {
        ctx.deductionForm.reset();
        el<HTMLInputElement>('#ded-start').value = todayIso();
        show(ctx.deductionForm, false);
        setStatus(ctx.deductionsStatus, 'Det faste trekket er registrert.', 'ok');
        return ctx.actions.refreshAll();
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.deductionFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å lagre det faste trekket.',
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  ctx.paycodeForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const btn = el<HTMLButtonElement>('#pc-save-btn');
    btn.disabled = true;
    setStatus(ctx.paycodeFormStatus, '');
    void createPayCode(ctx.company.id, {
      code: el<HTMLInputElement>('#pc-code').value.trim(),
      name: el<HTMLInputElement>('#pc-name').value.trim(),
      category: el<HTMLSelectElement>('#pc-category').value as PayCodeCategory,
      gl_account: el<HTMLInputElement>('#pc-account').value.trim(),
      amelding_beskrivelse: el<HTMLInputElement>('#pc-amelding').value.trim() || null,
      aga_liable: el<HTMLInputElement>('#pc-aga').checked,
      feriepenger_eligible: el<HTMLInputElement>('#pc-fp').checked,
      taxable: el<HTMLInputElement>('#pc-taxable').checked,
    })
      .then(() => {
        ctx.paycodeForm.reset();
        el<HTMLSelectElement>('#pc-category').value = 'styrehonorar';
        syncPayCodeCategoryDefaults();
        show(ctx.paycodeForm, false);
        setStatus(ctx.paycodesStatus, 'Lønnsarten er opprettet.', 'ok');
        return ctx.actions.refreshAll();
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.paycodeFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å opprette lønnsarten.',
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  ctx.navForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const btn = el<HTMLButtonElement>('#nav-save-btn');
    setStatus(ctx.navFormStatus, '');
    const empRaw = el<HTMLSelectElement>('#nav-emp').value;
    const periodFrom = el<HTMLInputElement>('#nav-from').value;
    const periodTo = el<HTMLInputElement>('#nav-to').value;
    const refundRaw = el<HTMLInputElement>('#nav-refund')
      .value.trim()
      .replace(/\s+/g, '')
      .replace(',', '.');
    const fpRaw =
      el<HTMLInputElement>('#nav-fp-refund').value.trim().replace(/\s+/g, '').replace(',', '.') ||
      '0.00';
    if (!empRaw || !periodFrom || !periodTo || !refundRaw) {
      setStatus(ctx.navFormStatus, 'Velg ansatt og fyll ut periode og refusjonsbeløp.');
      return;
    }
    btn.disabled = true;
    void createNavRefund(ctx.company.id, {
      employee_id: Number(empRaw),
      kind: el<HTMLSelectElement>('#nav-kind').value as NavRefundKind,
      period_from: periodFrom,
      period_to: periodTo,
      booked_date: el<HTMLInputElement>('#nav-booked').value || null,
      refund_amount: refundRaw,
      feriepenger_refund_amount: fpRaw,
      reference: el<HTMLInputElement>('#nav-ref').value.trim() || null,
      note: el<HTMLInputElement>('#nav-note').value.trim() || null,
    })
      .then((created) => {
        el<HTMLInputElement>('#nav-refund').value = '';
        el<HTMLInputElement>('#nav-fp-refund').value = '0,00';
        el<HTMLInputElement>('#nav-ref').value = '';
        el<HTMLInputElement>('#nav-note').value = '';
        setStatus(
          ctx.navFormStatus,
          `Bokførte NAV-refusjonskrav på ${kroner(created.total_refund_amount)} (redusert AGA ${kroner(created.aga_refund_amount)}).`,
          'ok',
        );
        return ctx.actions.refreshAll();
      })
      .catch((err: unknown) => {
        setStatus(
          ctx.navFormStatus,
          err instanceof ApiError ? err.message : 'Klarte ikke å bokføre NAV-refusjonskravet.',
        );
      })
      .finally(() => {
        btn.disabled = false;
      });
  });

  return {
    syncBenefitFields,
    syncPayCodeCategoryDefaults,
    renderBenefits,
    renderDeductions,
    renderPayCodes,
    renderNavRefunds,
  };
}

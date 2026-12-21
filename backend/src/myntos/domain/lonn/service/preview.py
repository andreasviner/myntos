"""Payroll YTD aggregation and complete payroll run preview computation."""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga, benefits, feriepenger, skattetrekk
from myntos.domain.lonn.errors import EmployeeNotFoundError, InvalidPayrollDataError
from myntos.domain.lonn.models import (
    CustomPayCode,
    Employee,
    EmployeeBenefit,
    EmployeeDeduction,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableKind,
)
from myntos.domain.lonn.skattetrekk import SkattekortType, TaxCardInput
from myntos.domain.reise.models import TravelClaim

from ._common import (
    _NON_OTP_VARIABLE_KINDS,
    ComputedBenefitLine,
    ComputedDeductionLine,
    ComputedRunLine,
    LineOverrideInput,
    PayrollPreview,
    VariableLineInput,
    _active_employment_for_period,
    _default_payday,
    _validate_override_extra_tax_amount,
    _validate_override_extra_tax_min_percent,
    _validate_override_target_forskuddstrekk,
)
from .employees import list_employees
from .feriepenger import standing_feriepenger_adjustments_by_employee
from .settings import get_settings_for_company
from .voucher_plan import (
    _build_travel_voucher_lines,
    _build_voucher_plan,
    _linked_claim_info,
    _load_travel_claims_for_payroll,
    _validate_variable_lines,
)


async def _ytd_totals_for_year(
    db: AsyncSession, company: Company, year: int, *, max_month: int | None = None
) -> tuple[dict[int, dict[str, Decimal]], Decimal]:
    """Return per-employee YTD figures and company-wide YTD AGA basis for posted runs."""
    run_filters = [
        PayrollRun.company_id == company.id,
        PayrollRun.year == year,
        PayrollRun.status == PayrollRunStatus.BOKFORT.value,
    ]
    if max_month is not None:
        run_filters.append(PayrollRun.month <= max_month)
    rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.gross_salary), ZERO),
                func.coalesce(func.sum(PayrollRunLine.taxable_benefits), ZERO),
                func.coalesce(func.sum(PayrollRunLine.travel_taxable), ZERO),
                func.coalesce(func.sum(PayrollRunLine.forskuddstrekk), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_basis), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRunLine.aga_basis), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(*run_filters)
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()

    by_emp: dict[int, dict[str, Decimal]] = {}
    company_aga_basis = ZERO
    for emp_id, gross, benefits_tax, travel_tax, tax, fp_basis, fp_accrued, aga_basis in rows:
        by_emp[int(emp_id)] = {
            "gross": Decimal(str(gross)),
            "taxable_benefits": Decimal(str(benefits_tax)),
            "travel_taxable": Decimal(str(travel_tax)),
            "forskuddstrekk": Decimal(str(tax)),
            "feriepenger_basis": Decimal(str(fp_basis)),
            "feriepenger_accrued": Decimal(str(fp_accrued)),
            "aga_basis": Decimal(str(aga_basis)),
        }
        company_aga_basis += Decimal(str(aga_basis))

    adj_up_to = (
        date(year, max_month, calendar.monthrange(year, max_month)[1])
        if max_month is not None
        else None
    )
    fp_adjustments = await standing_feriepenger_adjustments_by_employee(
        db, company, year=year, up_to=adj_up_to
    )
    for emp_id, (fp_delta, _aga_delta) in fp_adjustments.items():
        if emp_id in by_emp:
            by_emp[emp_id]["feriepenger_accrued"] = quantize_money(
                by_emp[emp_id]["feriepenger_accrued"] + fp_delta
            )
    return by_emp, company_aga_basis


async def _prior_year_accrued_feriepenger(
    db: AsyncSession, company: Company, prior_year: int
) -> dict[int, tuple[Decimal, Decimal]]:
    """Return remaining unpaid ``{employee_id: (feriepenger, aga)}`` for ``prior_year``.

    Subtracts holiday pay already paid out in posted ``prior_year + 1`` runs
    (e.g. an offboarding payout or an earlier June settlement) so holiday pay
    and accrued AGA on 2780 are never released twice.
    """
    rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRunLine.aga_feriepenger_accrued), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == prior_year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()
    paid_rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.holiday_pay_payout), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == prior_year + 1,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()
    already_paid: dict[int, Decimal] = {
        int(emp_id): Decimal(str(paid)) for emp_id, paid in paid_rows
    }

    fp_adjustments = await standing_feriepenger_adjustments_by_employee(
        db, company, year=prior_year
    )
    remaining: dict[int, tuple[Decimal, Decimal]] = {}
    for emp_id, fp_raw, aga_fp_raw in rows:
        eid = int(emp_id)
        adj_fp, adj_aga = fp_adjustments.get(eid, (ZERO, ZERO))
        accrued_fp = max(ZERO, quantize_money(Decimal(str(fp_raw)) + adj_fp))
        accrued_aga = max(ZERO, quantize_money(Decimal(str(aga_fp_raw)) + adj_aga))
        paid_fp = already_paid.get(eid, ZERO)
        rem_fp = max(ZERO, accrued_fp - paid_fp)
        if accrued_fp > ZERO and paid_fp > ZERO:
            ratio = rem_fp / accrued_fp
            rem_aga = quantize_money(accrued_aga * ratio)
        elif rem_fp == ZERO:
            rem_aga = ZERO
        else:
            rem_aga = accrued_aga
        remaining[eid] = (rem_fp, rem_aga)
    return remaining


async def _compute_payroll_preview(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    payday: date | None = None,
    is_june_settlement: bool = False,
    halv_skatt: bool = False,
    overrides: Sequence[LineOverrideInput] = (),
    variable_lines: Sequence[VariableLineInput] = (),
    travel_claim_ids: Sequence[int] = (),
    allow_run_id: int | None = None,
) -> tuple[PayrollPreview, list[tuple[TravelClaim, Employee]]]:
    """Compute a complete payroll run and resolve linked travel claims without writing."""
    if not 2020 <= year <= 2100:
        raise InvalidPayrollDataError(f"ugyldig år for lønnskjøring: {year}")
    if not 1 <= month <= 12:
        raise InvalidPayrollDataError(f"ugyldig måned for lønnskjøring: {month}")
    if halv_skatt and month not in (11, 12):
        raise InvalidPayrollDataError("halvt skattetrekk kan bare brukes i november eller desember")
    if is_june_settlement and month != 6:
        raise InvalidPayrollDataError(
            "feriepengeoppgjør (is_june_settlement) gjelder juni (måned 6)"
        )

    settings_row = await get_settings_for_company(db, company)
    chosen_payday = payday or _default_payday(year, month, settings_row.default_payday_day)
    if chosen_payday.year != year or chosen_payday.month != month:
        raise InvalidPayrollDataError(
            f"utbetalingsdato ({chosen_payday.isoformat()}) må ligge i lønnsperioden "
            f"{year:04d}-{month:02d}"
        )

    employees = await list_employees(db, company, include_inactive=False)
    if not employees:
        raise InvalidPayrollDataError(
            "selskapet har ingen aktive ansatte. Registrer minst en ansatt først."
        )

    override_map: dict[int, LineOverrideInput] = {}
    emp_by_id = {emp.id: emp for emp in employees}
    for ov in overrides:
        if ov.employee_id not in emp_by_id:
            raise EmployeeNotFoundError(
                f"finner ikke aktiv ansatt med id {ov.employee_id} i dette selskapet"
            )
        override_map[ov.employee_id] = ov

    pay_code_ids = sorted({vl.pay_code_id for vl in variable_lines if vl.pay_code_id is not None})
    pay_codes_by_id: dict[int, CustomPayCode] = {}
    if pay_code_ids:
        pc_rows = list(
            await db.scalars(
                select(CustomPayCode).where(
                    CustomPayCode.company_id == company.id,
                    CustomPayCode.id.in_(pay_code_ids),
                )
            )
        )
        pay_codes_by_id = {pc.id: pc for pc in pc_rows}

    var_by_emp = _validate_variable_lines(
        variable_lines, emp_by_id, pay_codes_by_id=pay_codes_by_id
    )
    resolved_claims = await _load_travel_claims_for_payroll(
        db,
        company=company,
        travel_claim_ids=travel_claim_ids,
        employees=employees,
        allow_run_id=allow_run_id,
    )
    claims_by_emp: dict[int, list[TravelClaim]] = {}
    for claim, emp in resolved_claims:
        claims_by_emp.setdefault(emp.id, []).append(claim)

    period_start = date(year, month, 1)
    period_end = date(year, month, calendar.monthrange(year, month)[1])

    # Load active recurring benefits (naturalytelser) and deductions (utleggstrekk/fagforening)
    # overlapping [period_start, period_end] for this company.
    all_benefits = list(
        await db.scalars(
            select(EmployeeBenefit)
            .where(
                EmployeeBenefit.company_id == company.id,
                EmployeeBenefit.active.is_(True),
                EmployeeBenefit.start_date <= period_end,
            )
            .order_by(EmployeeBenefit.id)
        )
    )
    benefits_by_emp: dict[int, list[EmployeeBenefit]] = {}
    for ben in all_benefits:
        if ben.end_date is None or ben.end_date >= period_start:
            benefits_by_emp.setdefault(ben.employee_id, []).append(ben)

    all_deductions = list(
        await db.scalars(
            select(EmployeeDeduction)
            .where(
                EmployeeDeduction.company_id == company.id,
                EmployeeDeduction.active.is_(True),
                EmployeeDeduction.start_date <= period_end,
            )
            .order_by(EmployeeDeduction.id)
        )
    )
    deductions_by_emp: dict[int, list[EmployeeDeduction]] = {}
    for ded in all_deductions:
        if ded.end_date is None or ded.end_date >= period_start:
            deductions_by_emp.setdefault(ded.employee_id, []).append(ded)

    ytd_by_emp, ytd_company_aga_basis = await _ytd_totals_for_year(db, company, year)
    prior_fp_map = (
        await _prior_year_accrued_feriepenger(db, company, year - 1) if is_june_settlement else {}
    )

    zone = settings_row.aga_zone
    rule = settings_row.aga_beregningsregel
    nominal_aga_rate = aga.aga_rate(zone, year=year, beregningsregel=rule)
    otp_rate = settings_row.otp_rate

    warnings: list[str] = []
    if not settings_row.underenhet_orgnr:
        warnings.append(
            "Virksomhetsnummer (underenhet) mangler i lønnsinnstillingene. Det kreves før "
            "a-meldingen kan sendes til Skatteetaten."
        )

    computed_lines: list[ComputedRunLine] = []
    running_zone_1a_basis = ytd_company_aga_basis
    today_year = oslo_today().year
    used_provisional_benefit_rates = False

    for emp in employees:
        employment = _active_employment_for_period(emp.employments, period_start, period_end)
        line_ov = override_map.get(emp.id)
        emp_vars = var_by_emp.get(emp.id, [])
        emp_claims = claims_by_emp.get(emp.id, [])
        emp_benefits_raw = benefits_by_emp.get(emp.id, [])
        emp_deductions_raw = deductions_by_emp.get(emp.id, [])
        if (
            employment is None
            and line_ov is None
            and not emp_vars
            and not emp_claims
            and not emp_benefits_raw
        ):
            continue

        base = (
            quantize_money(line_ov.base_salary)
            if (line_ov is not None and line_ov.base_salary is not None)
            else (employment.monthly_salary if employment is not None else ZERO)
        )
        bonus = quantize_money(line_ov.bonus) if line_ov is not None else ZERO
        other_taxable = quantize_money(line_ov.other_taxable) if line_ov is not None else ZERO
        vacation_deduction = (
            quantize_money(line_ov.vacation_deduction) if line_ov is not None else ZERO
        )

        if base < ZERO or bonus < ZERO or other_taxable < ZERO or vacation_deduction < ZERO:
            raise InvalidPayrollDataError(f"beløp for {emp.full_name} kan ikke være negative")

        ov_extra_amt = (
            _validate_override_extra_tax_amount(line_ov.extra_tax_amount)
            if line_ov is not None
            else None
        )
        ov_extra_pct = (
            _validate_override_extra_tax_min_percent(line_ov.extra_tax_min_percent)
            if line_ov is not None
            else None
        )
        ov_target_tax = (
            _validate_override_target_forskuddstrekk(line_ov.target_forskuddstrekk)
            if line_ov is not None
            else None
        )
        if ov_target_tax is not None and (
            (ov_extra_amt is not None and ov_extra_amt > ZERO)
            or (ov_extra_pct is not None and ov_extra_pct > ZERO)
        ):
            raise InvalidPayrollDataError(
                "kan ikke kombinere fastsatt skattetrekk og ekstra skattetrekk i samme "
                f"kjøring for {emp.full_name}"
            )

        prior_fp, prior_aga_fp = prior_fp_map.get(emp.id, (ZERO, ZERO))
        if line_ov is not None and line_ov.holiday_pay_payout is not None:
            if line_ov.holiday_pay_payout < ZERO:
                raise InvalidPayrollDataError(
                    f"feriepengeutbetaling for {emp.full_name} kan ikke være negativ"
                )
            holiday_pay_payout = quantize_money(line_ov.holiday_pay_payout)
        elif is_june_settlement:
            holiday_pay_payout = prior_fp
        else:
            holiday_pay_payout = ZERO

        var_timelonn = sum(
            (vl.amount for vl in emp_vars if vl.kind == PayrollVariableKind.TIMELONN.value),
            ZERO,
        )
        var_taxable_timelonn = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind == PayrollVariableKind.TIMELONN.value and vl.taxable
            ),
            ZERO,
        )
        var_extra_earnings = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind
                in (
                    PayrollVariableKind.OVERTID.value,
                    PayrollVariableKind.BONUS.value,
                    PayrollVariableKind.PROVISJON.value,
                    PayrollVariableKind.TILLEGG.value,
                    PayrollVariableKind.STYREHONORAR.value,
                    PayrollVariableKind.FRILANSER.value,
                    PayrollVariableKind.KAAR.value,
                )
            ),
            ZERO,
        )
        var_taxable_extra = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind
                in (
                    PayrollVariableKind.OVERTID.value,
                    PayrollVariableKind.BONUS.value,
                    PayrollVariableKind.PROVISJON.value,
                    PayrollVariableKind.TILLEGG.value,
                    PayrollVariableKind.STYREHONORAR.value,
                    PayrollVariableKind.FRILANSER.value,
                    PayrollVariableKind.KAAR.value,
                )
                and vl.taxable
            ),
            ZERO,
        )
        var_gross_deductions = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind == PayrollVariableKind.TREKK.value and not vl.is_net_deduction
            ),
            ZERO,
        )
        net_deduction = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind == PayrollVariableKind.TREKK.value and vl.is_net_deduction
            ),
            ZERO,
        )
        travel_tax_free = sum((c.tax_free_amount for c in emp_claims), ZERO)
        travel_taxable = sum((c.taxable_amount for c in emp_claims), ZERO)

        computed_benefits: list[ComputedBenefitLine] = []
        for ben in emp_benefits_raw:
            resolved_ben = benefits.resolve_benefit_for_year(
                benefit_kind=ben.benefit_kind,
                stored_monthly_value=ben.monthly_taxable_value,
                car_list_price=ben.car_list_price,
                car_first_reg_year=ben.car_first_reg_year,
                car_fuel_type=ben.car_fuel_type,
                start_year=ben.start_date.year,
                year=year,
                reference_year=today_year,
            )
            if resolved_ben.provisional_rates:
                used_provisional_benefit_rates = True
            if resolved_ben.missing_car_fuel_type:
                warnings.append(
                    f"{emp.full_name} har firmabil («{ben.description}») uten registrert "
                    f"drivlinje: tidligere lagret månedlig verdi "
                    f"({resolved_ben.monthly_taxable_value:.2f} kr) er beholdt for {year}. "
                    f"Velg drivlinje (elbil, ladbar hybrid, diesel eller bensin) under "
                    f"Naturalytelser for riktig {year}-beregning."
                )
            if resolved_ben.monthly_taxable_value > ZERO:
                computed_benefits.append(
                    ComputedBenefitLine(
                        benefit_id=ben.id,
                        employee_id=emp.id,
                        benefit_kind=ben.benefit_kind,
                        description=ben.description,
                        gl_account=benefits.benefit_gl_account(ben.benefit_kind),
                        taxable_value=resolved_ben.monthly_taxable_value,
                    )
                )
        taxable_benefits = sum((bl.taxable_value for bl in computed_benefits), ZERO)

        if (
            base == ZERO
            and bonus == ZERO
            and other_taxable == ZERO
            and holiday_pay_payout == ZERO
            and vacation_deduction == ZERO
            and taxable_benefits == ZERO
            and not emp_vars
            and not emp_claims
        ):
            continue

        gross_salary = (
            base
            + bonus
            + other_taxable
            + var_timelonn
            + var_extra_earnings
            - vacation_deduction
            - var_gross_deductions
        )

        # Compute recurring post-tax garnishments/deductions (capped at remaining debt).
        computed_deductions: list[ComputedDeductionLine] = []
        for ded in emp_deductions_raw:
            ded_amt = benefits.compute_deduction_amount(
                gross_salary=gross_salary,
                monthly_amount=ded.monthly_amount,
                percent_of_gross=ded.percent_of_gross,
                total_debt_amount=ded.total_debt_amount,
                deducted_so_far=ded.deducted_so_far,
            )
            if ded_amt > ZERO:
                computed_deductions.append(
                    ComputedDeductionLine(
                        deduction_id=ded.id,
                        employee_id=emp.id,
                        deduction_kind=ded.deduction_kind,
                        creditor_name=ded.creditor_name,
                        gl_account=benefits.deduction_gl_account(ded.deduction_kind),
                        amount=ded_amt,
                    )
                )
        garnishment_deduction = sum((dl.amount for dl in computed_deductions), ZERO)

        card_type = SkattekortType(emp.skattekort_type)
        if card_type is SkattekortType.MANGLER:
            warnings.append(
                f"{emp.full_name} mangler registrert skattekort: det trekkes 50 % skatt "
                "(skattebetalingsloven § 5-5)."
            )

        emp_ytd = ytd_by_emp.get(emp.id, {})
        prior_frikort = (
            emp.skattekort_frikort_brukt
            if emp.skattekort_year is None or emp.skattekort_year == year
            else ZERO
        )
        frikort_used_so_far = (
            prior_frikort
            + emp_ytd.get("gross", ZERO)
            + emp_ytd.get("taxable_benefits", ZERO)
            + emp_ytd.get("travel_taxable", ZERO)
        )
        card_input = TaxCardInput(
            skattekort_type=card_type,
            tabellnummer=emp.skattekort_tabell,
            prosent=emp.skattekort_prosent,
            frikort_belop=emp.skattekort_frikort_belop,
            frikort_brukt=frikort_used_so_far,
        )
        withholding = skattetrekk.compute_withholding(
            regular_gross=max(
                ZERO,
                base
                + var_taxable_timelonn
                + taxable_benefits
                - vacation_deduction
                - var_gross_deductions,
            ),
            extra_taxable=bonus + other_taxable + var_taxable_extra + travel_taxable,
            holiday_pay_payout=holiday_pay_payout,
            card=card_input,
            year=year,
            halv_skatt=halv_skatt,
        )
        # Voluntary extra tax withholding (skattebetalingsloven § 5-5 andre ledd):
        # standing employee settings are skipped automatically when taxable_basis <= 0
        # (e.g. tax-free June holiday pay only) or on halv_skatt months (Nov/Dec) so
        # half-tax is not silently defeated. An explicit per-run override always takes
        # precedence (including 0.00 to disable standing extra tax for this run only).
        skip_standing_extra = halv_skatt or withholding.taxable_basis <= ZERO
        eff_extra_amount = (
            ov_extra_amt
            if ov_extra_amt is not None
            else (ZERO if skip_standing_extra else (emp.extra_tax_amount or ZERO))
        )
        eff_extra_min_percent = (
            (ov_extra_pct if ov_extra_pct > ZERO else None)
            if ov_extra_pct is not None
            else (None if skip_standing_extra else emp.extra_tax_min_percent)
        )
        # Non-cash naturalytelser (taxable_benefits) increase tax & AGA basis but NEVER net cash!
        cash_before_tax = (
            gross_salary
            + holiday_pay_payout
            + travel_tax_free
            + travel_taxable
            - net_deduction
            - garnishment_deduction
        )
        extra_tax_res = skattetrekk.apply_voluntary_extra_withholding(
            base_tax=withholding.amount,
            taxable_base=withholding.taxable_basis,
            extra_tax_amount=eff_extra_amount,
            extra_tax_min_percent=eff_extra_min_percent,
            target_total_tax=ov_target_tax,
            employee_name=emp.full_name,
            max_payable_before_tax=cash_before_tax,
        )
        forskuddstrekk = extra_tax_res.total_tax
        extra_forskuddstrekk = extra_tax_res.extra_tax
        if extra_tax_res.clamped:
            warnings.append(
                f"Frivillig ekstra skattetrekk for {emp.full_name} ble begrenset til "
                f"{extra_forskuddstrekk:.2f} kr (totalt forskuddstrekk {forskuddstrekk:.2f} kr) "
                "slik at utbetalt nettolønn ikke blir negativ."
            )
        net_pay = cash_before_tax - forskuddstrekk

        # Feriepenger accrual: earned on feriepenger-eligible wages (never on prior-year
        # holiday pay payout, travel reimbursements, naturalytelser, or ineligible lines).
        # ``is None``, not ``or``: a 0 % override is falsy and would fall back to the default.
        emp_base_fp_rate = (
            emp.feriepenger_rate
            if emp.feriepenger_rate is not None
            else settings_row.default_feriepenger_rate
        )
        fp_rate = feriepenger.effective_feriepenger_rate(
            emp_base_fp_rate, birth_date=emp.birth_date, year=year
        )
        var_fp_earnings = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind != PayrollVariableKind.TREKK.value and vl.feriepenger_eligible
            ),
            ZERO,
        )
        var_fp_deductions = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind == PayrollVariableKind.TREKK.value
                and not vl.is_net_deduction
                and vl.feriepenger_eligible
            ),
            ZERO,
        )
        fp_basis = max(
            ZERO,
            base + bonus + other_taxable - vacation_deduction + var_fp_earnings - var_fp_deductions,
        )
        fp_calc = feriepenger.compute_feriepenger_accrual(
            fp_basis,
            rate=fp_rate,
            ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", ZERO),
            year=year,
        )

        # OTP: calculated on positive employment gross salary (excl. holiday pay, travel claims,
        # naturalytelser, and non-employee honoraria like styrehonorar/frilanser/kaar).
        non_otp_var_earnings = sum(
            (vl.amount for vl in emp_vars if vl.kind in _NON_OTP_VARIABLE_KINDS),
            ZERO,
        )
        otp_basis = max(ZERO, gross_salary - non_otp_var_earnings)
        otp_amount = quantize_money(otp_basis * otp_rate)

        # AGA: payable on AGA-liable gross salary + holiday pay payout + employer OTP +
        # taxable travel excess + non-cash taxable benefits (naturalytelser).
        non_aga_var_earnings = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind != PayrollVariableKind.TREKK.value and not vl.aga_liable
            ),
            ZERO,
        )
        non_aga_var_gross_deductions = sum(
            (
                vl.amount
                for vl in emp_vars
                if vl.kind == PayrollVariableKind.TREKK.value
                and not vl.is_net_deduction
                and not vl.aga_liable
            ),
            ZERO,
        )
        aga_basis = (
            gross_salary
            - non_aga_var_earnings
            + non_aga_var_gross_deductions
            + holiday_pay_payout
            + otp_amount
            + travel_taxable
            + taxable_benefits
        )
        aga_calc = aga.compute_aga(
            aga_basis,
            zone=zone,
            year=year,
            beregningsregel=rule,
            ytd_zone_1a_basis=running_zone_1a_basis,
        )
        running_zone_1a_basis += max(ZERO, aga_basis)

        # Accrued AGA on newly accrued feriepenger (2780 / 5401).
        aga_fp_accrued = quantize_money(fp_calc.total_accrued * nominal_aga_rate)

        # In June settlement, determine accrued AGA released from 2780.
        if is_june_settlement and holiday_pay_payout > ZERO:
            if prior_fp > ZERO and holiday_pay_payout == prior_fp and prior_aga_fp > ZERO:
                prior_aga_released = prior_aga_fp
            else:
                prior_aga_released = quantize_money(holiday_pay_payout * nominal_aga_rate)
        else:
            prior_aga_released = ZERO

        computed_lines.append(
            ComputedRunLine(
                employee_id=emp.id,
                employment_id=employment.id if employment is not None else None,
                employee_name=emp.full_name,
                fnr_masked=emp.fnr_masked,
                skattekort_type=emp.skattekort_type,
                skattekort_tabell=emp.skattekort_tabell,
                skattekort_prosent=emp.skattekort_prosent,
                base_salary=base,
                bonus=bonus,
                other_taxable=other_taxable,
                vacation_deduction=vacation_deduction,
                holiday_pay_payout=holiday_pay_payout,
                gross_salary=gross_salary,
                forskuddstrekk=forskuddstrekk,
                extra_forskuddstrekk=extra_forskuddstrekk,
                extra_tax_override_amount=ov_extra_amt,
                extra_tax_override_min_percent=ov_extra_pct,
                target_forskuddstrekk_override=ov_target_tax,
                net_pay=net_pay,
                feriepenger_basis=fp_calc.basis,
                feriepenger_rate=fp_calc.rate,
                feriepenger_accrued=fp_calc.total_accrued,
                aga_basis=aga_basis,
                aga_amount=aga_calc.amount,
                aga_feriepenger_accrued=aga_fp_accrued,
                otp_basis=otp_basis,
                otp_amount=otp_amount,
                prior_year_accrued_aga_released=prior_aga_released,
                travel_tax_free=travel_tax_free,
                travel_taxable=travel_taxable,
                net_deduction=net_deduction,
                taxable_benefits=taxable_benefits,
                garnishment_deduction=garnishment_deduction,
                variable_lines=tuple(emp_vars),
                benefit_lines=tuple(computed_benefits),
                deduction_lines=tuple(computed_deductions),
            )
        )

    if used_provisional_benefit_rates:
        warnings.append(
            f"Satser for naturalytelser (firmabil/EKOM) for {year} er ikke bekreftet ennå; "
            f"foreløpige {benefits.LATEST_CONFIRMED_BENEFIT_YEAR}-satser er brukt."
        )

    if not computed_lines:
        has_future_employment = any(
            e.start_date > period_end for emp in employees for e in emp.employments
        )
        has_zero_salary_employment = any(
            _active_employment_for_period(emp.employments, period_start, period_end) is not None
            for emp in employees
        )
        if has_zero_salary_employment:
            raise InvalidPayrollDataError(
                "ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden. "
                "Oppgi grunnlønn for måneden eller legg til en variabel lønnslinje."
            )
        if has_future_employment:
            raise InvalidPayrollDataError(
                "ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden. "
                "Kontroller startdatoen under Ansatte og skattekort -> Arbeidsforhold hvis du "
                "registrerer en tidligere måned."
            )
        raise InvalidPayrollDataError(
            "ingen ansatte har aktivt arbeidsforhold med lønn for den valgte perioden"
        )

    period_str = f"{year:04d}-{month:02d}"
    travel_voucher_lines = await _build_travel_voucher_lines(
        db,
        company=company,
        claims=[c for c, _ in resolved_claims],
        payday=chosen_payday,
    )
    voucher_lines = _build_voucher_plan(
        period=period_str,
        lines=computed_lines,
        is_june_settlement=is_june_settlement,
        travel_voucher_lines=travel_voucher_lines,
    )

    preview = PayrollPreview(
        year=year,
        month=month,
        period=period_str,
        payday=chosen_payday,
        is_june_settlement=is_june_settlement,
        halv_skatt=halv_skatt,
        aga_zone=zone,
        aga_beregningsregel=rule,
        aga_rate=nominal_aga_rate,
        otp_rate=otp_rate,
        forskuddstrekk_due_date=aga.forskuddstrekk_due_date(chosen_payday),
        aga_due_date=aga.bimonthly_aga_due_date(year, month),
        total_gross=sum((ln.gross_salary for ln in computed_lines), ZERO),
        total_holiday_pay_payout=sum((ln.holiday_pay_payout for ln in computed_lines), ZERO),
        total_vacation_deduction=sum((ln.vacation_deduction for ln in computed_lines), ZERO),
        total_forskuddstrekk=sum((ln.forskuddstrekk for ln in computed_lines), ZERO),
        total_net=sum((ln.net_pay for ln in computed_lines), ZERO),
        total_aga=sum((ln.aga_amount for ln in computed_lines), ZERO),
        total_feriepenger_accrued=sum((ln.feriepenger_accrued for ln in computed_lines), ZERO),
        total_aga_feriepenger_accrued=sum(
            (ln.aga_feriepenger_accrued for ln in computed_lines), ZERO
        ),
        total_otp=sum((ln.otp_amount for ln in computed_lines), ZERO),
        total_travel_tax_free=sum((ln.travel_tax_free for ln in computed_lines), ZERO),
        total_travel_taxable=sum((ln.travel_taxable for ln in computed_lines), ZERO),
        total_net_deduction=sum((ln.net_deduction for ln in computed_lines), ZERO),
        total_taxable_benefits=sum((ln.taxable_benefits for ln in computed_lines), ZERO),
        total_garnishment_deduction=sum((ln.garnishment_deduction for ln in computed_lines), ZERO),
        lines=computed_lines,
        voucher_lines=voucher_lines,
        travel_claims=[_linked_claim_info(c) for c, _ in resolved_claims],
        warnings=warnings,
    )
    return preview, resolved_claims


async def preview_payroll_run(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    payday: date | None = None,
    is_june_settlement: bool = False,
    halv_skatt: bool = False,
    overrides: Sequence[LineOverrideInput] = (),
    variable_lines: Sequence[VariableLineInput] = (),
    travel_claim_ids: Sequence[int] = (),
) -> PayrollPreview:
    """Compute a complete payroll run and its double-entry voucher without writing anything."""
    preview, _ = await _compute_payroll_preview(
        db,
        company=company,
        year=year,
        month=month,
        payday=payday,
        is_june_settlement=is_june_settlement,
        halv_skatt=halv_skatt,
        overrides=overrides,
        variable_lines=variable_lines,
        travel_claim_ids=travel_claim_ids,
    )
    return preview

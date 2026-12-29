"""Payroll YTD aggregation and complete payroll run preview computation."""

from __future__ import annotations

import calendar
from collections.abc import Collection, Sequence
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga, benefits, feriepenger, skattetrekk
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT, check_payroll_decimal
from myntos.domain.lonn._guards import is_valid_pg_int32
from myntos.domain.lonn.errors import (
    EmployeeNotFoundError,
    InvalidPayrollDataError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
)
from myntos.domain.lonn.models import (
    CustomPayCode,
    Employee,
    EmployeeBenefit,
    EmployeeDeduction,
    PayrollRun,
    PayrollRunStatus,
)
from myntos.domain.lonn.skattetrekk import TaxCardInput
from myntos.domain.reise.models import TravelClaim

from ._common import (
    ComputedBenefitLine,
    ComputedDeductionLine,
    ComputedRunLine,
    LineOverrideInput,
    PayrollPreview,
    VariableLineInput,
    _active_employment_for_period,
    _active_employments_for_period,
    _default_payday,
    _validate_override_extra_tax_amount,
    _validate_override_extra_tax_min_percent,
    _validate_override_target_forskuddstrekk,
)
from ._holiday_pay import (
    age_59_feriepenger_catchup_warnings,
    compute_accrued_aga_released,
    compute_holiday_pay_state,
    negative_net_pay_warnings,
    resolve_holiday_pay_split,
)
from ._monthly_tax import (
    compute_regular_and_extra_taxable,
    prior_monthly_tabelltrekk_totals,
    summarize_variable_lines,
)
from ._preview_rules import (
    _ytd_totals_for_year as _ytd_totals_for_year,
)
from ._preview_rules import (
    existing_period_run_statuses,
    holiday_pay_paid_in_year,
    latest_ended_employment_before,
    resolve_default_base_salary_for_employments,
    resolve_effective_tax_card,
)
from .employees import list_employees
from .settings import get_settings_for_company
from .voucher_plan import (
    _build_travel_voucher_lines,
    _build_voucher_plan,
    _linked_claim_info,
    _load_travel_claims_for_payroll,
    _validate_variable_lines,
)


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
    allow_draft_period: tuple[int, int] | None = None,
    include_employee_ids: Collection[int] = (),
) -> tuple[PayrollPreview, list[tuple[TravelClaim, Employee]]]:
    """Compute a complete payroll run and resolve linked travel claims without writing."""
    if isinstance(year, bool) or not 2020 <= year <= 2100:
        raise InvalidPayrollDataError(f"ugyldig år for lønnskjøring: {year}")
    if isinstance(month, bool) or not 1 <= month <= 12:
        raise InvalidPayrollDataError(f"ugyldig måned for lønnskjøring: {month}")
    if halv_skatt and month not in (11, 12):
        raise InvalidPayrollDataError("halvt skattetrekk kan bare brukes i november eller desember")
    if is_june_settlement and month != 6:
        raise InvalidPayrollDataError("feriepengeoppgjør gjelder bare for juni (måned 6)")

    settings_row = await get_settings_for_company(db, company)
    chosen_payday = payday or _default_payday(year, month, settings_row.default_payday_day)
    if chosen_payday.year != year or chosen_payday.month != month:
        raise InvalidPayrollDataError(
            f"utbetalingsdato ({chosen_payday.isoformat()}) må ligge i lønnsperioden "
            f"{year:04d}-{month:02d}"
        )

    period_start = date(year, month, 1)
    period_end = date(year, month, calendar.monthrange(year, month)[1])
    period_str = f"{year:04d}-{month:02d}"

    holiday_state = await compute_holiday_pay_state(
        db, company, up_to_year=year, exclude_run_id=allow_run_id
    )
    prior_fp_map = holiday_state.remaining_map_for_year(year - 1) if is_june_settlement else {}
    paid_for_prior_year = (
        holiday_state.paid_for_earning_year_map(year - 1) if is_june_settlement else {}
    )
    paid_in_year = (
        await holiday_pay_paid_in_year(db, company, year=year, exclude_run_id=allow_run_id)
        if is_june_settlement
        else {}
    )

    include_emp_set = set(include_employee_ids)
    if is_june_settlement:
        all_company_employees = await list_employees(db, company, include_inactive=True)
        employees = [
            emp
            for emp in all_company_employees
            if emp.is_active
            or emp.id in include_emp_set
            or prior_fp_map.get(emp.id, (ZERO, ZERO))[0] > ZERO
            or (
                (
                    latest_end := latest_ended_employment_before(
                        emp.employments, period_start=period_start
                    )
                )
                is not None
                and latest_end.year >= year - 1
            )
        ]
    else:
        employees = await list_employees(db, company, include_inactive=False)
        if include_emp_set:
            active_ids = {emp.id for emp in employees}
            extra_ids = sorted(
                eid for eid in (include_emp_set - active_ids) if is_valid_pg_int32(eid)
            )
            if extra_ids:
                extra_emps = list(
                    await db.scalars(
                        select(Employee)
                        .options(
                            selectinload(Employee.employments),
                            selectinload(Employee.tax_cards),
                        )
                        .where(
                            Employee.company_id == company.id,
                            Employee.id.in_(extra_ids),
                        )
                        .order_by(Employee.full_name, Employee.id)
                    )
                )
                employees.extend(extra_emps)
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

    pay_code_ids = sorted(
        {
            vl.pay_code_id
            for vl in variable_lines
            if vl.pay_code_id is not None and is_valid_pg_int32(vl.pay_code_id)
        }
    )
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
        allow_draft_period=allow_draft_period,
    )
    claims_by_emp: dict[int, list[TravelClaim]] = {}
    for claim, emp in resolved_claims:
        claims_by_emp.setdefault(emp.id, []).append(claim)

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
    prior_monthly_tabell = await prior_monthly_tabelltrekk_totals(
        db,
        company,
        year=year,
        month=month,
        holiday_state=holiday_state,
        exclude_run_id=allow_run_id,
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

    warnings.extend(await age_59_feriepenger_catchup_warnings(db, company, year=year))
    if is_june_settlement:
        warnings.extend(await age_59_feriepenger_catchup_warnings(db, company, year=year - 1))

    has_posted_run, has_draft_run = await existing_period_run_statuses(
        db, company, year=year, month=month, exclude_run_id=allow_run_id
    )
    if has_posted_run:
        warnings.append(
            f"Det finnes allerede en bokført lønnskjøring for {period_str}. "
            "Kontroller at ordinær lønn ikke kjøres dobbelt før du oppretter en ekstra kjøring "
            "eller korreksjon."
        )
    elif has_draft_run:
        warnings.append(
            f"Det finnes allerede et utkast til lønnskjøring for {period_str}. "
            "Oppdater eksisterende utkast i stedet for å opprette et nytt."
        )

    computed_lines: list[ComputedRunLine] = []
    running_zone_1a_basis = ytd_company_aga_basis
    today_year = oslo_today().year
    used_provisional_benefit_rates = False
    used_provisional_grunnbelop = False

    for emp in employees:
        active_employments = _active_employments_for_period(
            emp.employments, period_start, period_end
        )
        employment = active_employments[0] if active_employments else None
        line_ov = override_map.get(emp.id)
        emp_vars = var_by_emp.get(emp.id, [])
        emp_claims = claims_by_emp.get(emp.id, [])
        emp_benefits_raw = benefits_by_emp.get(emp.id, [])
        emp_deductions_raw = deductions_by_emp.get(emp.id, [])
        prior_fp, _prior_aga_fp = prior_fp_map.get(emp.id, (ZERO, ZERO))
        has_june_unpaid_fp = is_june_settlement and prior_fp > ZERO
        if (
            employment is None
            and line_ov is None
            and not emp_vars
            and not emp_claims
            and not emp_benefits_raw
            and not has_june_unpaid_fp
        ):
            if is_june_settlement:
                latest_end = latest_ended_employment_before(
                    emp.employments, period_start=period_start
                )
                emp_fp_rate = (
                    emp.feriepenger_rate
                    if emp.feriepenger_rate is not None
                    else settings_row.default_feriepenger_rate
                )
                if (
                    latest_end is not None
                    and latest_end.year >= year - 1
                    and emp_fp_rate > ZERO
                    and paid_in_year.get(emp.id, ZERO) == ZERO
                    and paid_for_prior_year.get(emp.id, ZERO) == ZERO
                ):
                    warnings.append(
                        f"{emp.full_name} sluttet {latest_end.isoformat()} og er ikke med i "
                        f"junikjøringen fordi det ikke er registrert utestående feriepenger fra "
                        f"{year - 1} i Myntos. Kontroller om vedkommende har feriepenger til gode "
                        "som ikke ble utbetalt ved sluttoppgjør."
                    )
            continue

        if line_ov is not None and line_ov.base_salary is not None:
            base = quantize_money(
                check_payroll_decimal(line_ov.base_salary, max_abs=MAX_PAYROLL_AMOUNT)
            )
        else:
            base, proration_warnings = resolve_default_base_salary_for_employments(
                emp, active_employments, period_start=period_start, period_end=period_end
            )
            warnings.extend(proration_warnings)
        bonus = (
            quantize_money(check_payroll_decimal(line_ov.bonus, max_abs=MAX_PAYROLL_AMOUNT))
            if line_ov is not None
            else ZERO
        )
        other_taxable = (
            quantize_money(check_payroll_decimal(line_ov.other_taxable, max_abs=MAX_PAYROLL_AMOUNT))
            if line_ov is not None
            else ZERO
        )
        vacation_deduction = (
            quantize_money(
                check_payroll_decimal(line_ov.vacation_deduction, max_abs=MAX_PAYROLL_AMOUNT)
            )
            if line_ov is not None
            else ZERO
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

        if line_ov is not None and line_ov.holiday_pay_payout is not None:
            hp_raw = check_payroll_decimal(line_ov.holiday_pay_payout, max_abs=MAX_PAYROLL_AMOUNT)
            if hp_raw < ZERO:
                raise InvalidPayrollDataError(
                    f"feriepengeutbetaling for {emp.full_name} kan ikke være negativ"
                )
            holiday_pay_payout = quantize_money(hp_raw)
        elif (
            line_ov is not None
            and line_ov.holiday_pay_prior_year_part is not None
            and line_ov.holiday_pay_same_year_part is not None
        ):
            hp_prior_raw = check_payroll_decimal(
                line_ov.holiday_pay_prior_year_part, max_abs=MAX_PAYROLL_AMOUNT
            )
            hp_same_raw = check_payroll_decimal(
                line_ov.holiday_pay_same_year_part, max_abs=MAX_PAYROLL_AMOUNT
            )
            if hp_prior_raw < ZERO or hp_same_raw < ZERO:
                raise InvalidPayrollDataError(
                    f"feriepengeutbetaling for {emp.full_name} kan ikke være negativ"
                )
            holiday_pay_payout = quantize_money(hp_prior_raw + hp_same_raw)
        elif is_june_settlement:
            holiday_pay_payout = prior_fp
        else:
            holiday_pay_payout = ZERO

        if employment is None and is_june_settlement and holiday_pay_payout > ZERO:
            warnings.append(
                f"{emp.full_name} har avsluttet arbeidsforholdet, men er tatt med i "
                f"feriepengeoppgjøret med utestående feriepenger fra {year - 1} "
                f"({holiday_pay_payout:.2f} kr)."
            )

        if (
            is_june_settlement
            and holiday_pay_payout > ZERO
            and base > ZERO
            and vacation_deduction == ZERO
        ):
            warnings.append(
                f"{emp.full_name} får utbetalt feriepenger ({holiday_pay_payout:.2f} kr) "
                f"samtidig med fastlønn ({base:.2f} kr) uten ferietrekk (trekk i lønn for "
                "ferie). Kontroller om det skal legges inn ferietrekk for feriedager i juni."
            )

        var_totals = summarize_variable_lines(emp_vars)
        net_deduction = var_totals.net_deduction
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
            + var_totals.timelonn
            + var_totals.extra_earnings
            - vacation_deduction
            - var_totals.gross_deductions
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

        resolved_card = resolve_effective_tax_card(emp, year=year, month=month)
        if resolved_card.warning is not None:
            warnings.append(resolved_card.warning)

        emp_ytd = ytd_by_emp.get(emp.id, {})
        prior_same_year_taxable_hp = holiday_state.same_year_taxable_paid.get((emp.id, year), ZERO)
        frikort_used_so_far = (
            resolved_card.frikort_brukt
            + emp_ytd.get("taxable_gross", ZERO)
            + emp_ytd.get("taxable_benefits", ZERO)
            + emp_ytd.get("travel_taxable", ZERO)
            + prior_same_year_taxable_hp
        )
        card_input = TaxCardInput(
            skattekort_type=resolved_card.card_type,
            tabellnummer=resolved_card.tabellnummer,
            prosent=resolved_card.prosent,
            frikort_belop=resolved_card.frikort_belop,
            frikort_brukt=frikort_used_so_far,
        )
        # Feriepenger accrual: earned on feriepenger-eligible wages (never on prior-year
        # holiday pay payout, travel reimbursements, naturalytelser, or ineligible lines).
        # Computed before holiday-pay split resolution so current-year accrual includes
        # this run (e.g. a leaver's final month in June or November).
        # ``is None``, not ``or``: a 0 % override is falsy and would fall back to the default.
        emp_base_fp_rate = (
            emp.feriepenger_rate
            if emp.feriepenger_rate is not None
            else settings_row.default_feriepenger_rate
        )
        fp_rate = feriepenger.effective_feriepenger_rate(
            emp_base_fp_rate, birth_date=emp.birth_date, year=year
        )
        # Store signed monthly basis (may be negative on 5-week June 30/26
        # holiday settlements); compute_feriepenger_accrual clamps >= 0 only on
        # cumulative YTD basis so June reduces prior accrual in sync with A07.
        fp_basis = quantize_money(
            base
            + bonus
            + other_taxable
            - vacation_deduction
            + var_totals.fp_earnings
            - var_totals.fp_deductions
        )
        fp_calc = feriepenger.compute_feriepenger_accrual(
            fp_basis,
            rate=fp_rate,
            ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", ZERO),
            year=year,
        )
        if fp_calc.supplement_amount > ZERO and feriepenger.is_grunnbelop_provisional(year):
            used_provisional_grunnbelop = True

        hp_split = resolve_holiday_pay_split(
            holiday_state,
            employee=emp,
            year=year,
            is_june_settlement=is_june_settlement,
            payout=holiday_pay_payout,
            current_run_fp_accrued=fp_calc.total_accrued,
            explicit_earning_year=line_ov.holiday_pay_earning_year if line_ov is not None else None,
            explicit_prior_part=(
                line_ov.holiday_pay_prior_year_part if line_ov is not None else None
            ),
            explicit_same_year_part=(
                line_ov.holiday_pay_same_year_part if line_ov is not None else None
            ),
        )
        if hp_split.warning is not None:
            warnings.append(hp_split.warning)
        tax_free_hp = hp_split.prior_year_part
        taxable_hp = hp_split.same_year_part
        regular_gross, extra_taxable = compute_regular_and_extra_taxable(
            base_salary=base,
            bonus=bonus,
            other_taxable=other_taxable,
            vacation_deduction=vacation_deduction,
            taxable_benefits=taxable_benefits,
            travel_taxable=travel_taxable,
            var_totals=var_totals,
        )
        prior_month = prior_monthly_tabell.get(emp.id)
        if prior_month is not None:
            prior_reg, prior_tbl_tax, prior_is_halved = prior_month.withholding_args(
                halv_skatt=halv_skatt
            )
        else:
            prior_reg, prior_tbl_tax, prior_is_halved = ZERO, ZERO, False

        withholding = skattetrekk.compute_withholding(
            regular_gross=regular_gross,
            extra_taxable=extra_taxable,
            holiday_pay_payout=tax_free_hp,
            taxable_holiday_pay=taxable_hp,
            card=card_input,
            year=year,
            halv_skatt=halv_skatt,
            prior_month_regular_gross=prior_reg,
            prior_month_table_tax=prior_tbl_tax,
            prior_month_table_tax_is_halved=prior_is_halved,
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

        # OTP (innskuddspensjonsloven § 5-5 / OTP-loven): calculated on positive
        # employment gross salary (excl. holiday pay, travel claims, naturalytelser,
        # and non-employee honoraria like styrehonorar/frilanser/kaar) and capped at
        # 12G per employee per calendar year. In June holiday-pay settlement months
        # where vacation_deduction offsets base_salary, gross_salary is 0 so monthly
        # OTP naturally accrues over the 11 salary months excl. feriepenger.
        raw_otp_basis = max(ZERO, gross_salary - var_totals.non_otp_earnings)
        if year in feriepenger.GRUNNBELOP_BY_YEAR:
            otp_cap = feriepenger.twelve_g_cap(year)
            remaining_otp_under_cap = max(
                ZERO, quantize_money(otp_cap - emp_ytd.get("otp_basis", ZERO))
            )
            otp_basis = min(raw_otp_basis, remaining_otp_under_cap)
            if otp_basis < raw_otp_basis and feriepenger.is_grunnbelop_provisional(year):
                used_provisional_grunnbelop = True
        else:
            otp_basis = raw_otp_basis
        otp_amount = quantize_money(otp_basis * otp_rate)

        # AGA: payable on AGA-liable gross salary + holiday pay payout + employer OTP +
        # taxable travel excess + non-cash taxable benefits (naturalytelser).
        aga_basis = (
            gross_salary
            - var_totals.non_aga_earnings
            + var_totals.non_aga_gross_deductions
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
        running_zone_1a_basis += aga_basis

        # Accrued AGA on newly accrued feriepenger (2780 / 5401).
        aga_fp_accrued = quantize_money(fp_calc.total_accrued * nominal_aga_rate)

        # Release accrued AGA from 2780 whenever holiday pay is paid out (June OR
        # non-June, e.g. leaver final settlement) so 5400/5401 is never double-expensed.
        prior_aga_released = compute_accrued_aga_released(
            holiday_state,
            employee_id=emp.id,
            year=year,
            holiday_pay_payout=holiday_pay_payout,
            prior_year_part=ZERO if hp_split.requires_year_choice else hp_split.prior_year_part,
            same_year_part=ZERO if hp_split.requires_year_choice else hp_split.same_year_part,
            line_feriepenger_accrued=fp_calc.total_accrued,
            line_aga_feriepenger_accrued=aga_fp_accrued,
            nominal_aga_rate=nominal_aga_rate,
        )

        persisted_prior_part = (
            None
            if (holiday_pay_payout <= ZERO or hp_split.requires_year_choice)
            else hp_split.prior_year_part
        )
        persisted_same_part = (
            None
            if (holiday_pay_payout <= ZERO or hp_split.requires_year_choice)
            else hp_split.same_year_part
        )

        computed_lines.append(
            ComputedRunLine(
                employee_id=emp.id,
                employment_id=employment.id if employment is not None else None,
                employee_name=emp.full_name,
                fnr_masked=emp.fnr_masked,
                skattekort_type=resolved_card.card_type.value,
                skattekort_tabell=resolved_card.tabellnummer,
                skattekort_prosent=resolved_card.prosent,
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
                taxable_holiday_pay=taxable_hp,
                holiday_pay_prior_year_part=persisted_prior_part,
                holiday_pay_same_year_part=persisted_same_part,
                requires_holiday_pay_year_choice=hp_split.requires_year_choice,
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

    warnings.extend(negative_net_pay_warnings(computed_lines))

    if used_provisional_benefit_rates:
        warnings.append(
            f"Satser for naturalytelser (firmabil/EKOM) for {year} er ikke bekreftet ennå; "
            f"foreløpige {benefits.LATEST_CONFIRMED_BENEFIT_YEAR}-satser er brukt."
        )
    if used_provisional_grunnbelop:
        g_val = feriepenger.grunnbelop(year)
        warnings.append(
            f"Grunnbeløpet (1G) for {year} er foreløpig ({g_val:.2f} kr) frem til "
            f"trygdeoppgjøret 1. mai {year}."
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
        holiday_pay_year_required=any(ln.requires_holiday_pay_year_choice for ln in computed_lines),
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
    draft_run_id: int | None = None,
) -> PayrollPreview:
    """Compute a complete payroll run and its double-entry voucher without writing anything."""
    allow_run_id: int | None = None
    if draft_run_id is not None:
        if not is_valid_pg_int32(draft_run_id):
            raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
        draft_run = await db.scalar(
            select(PayrollRun).where(
                PayrollRun.id == draft_run_id,
                PayrollRun.company_id == company.id,
            )
        )
        if draft_run is None:
            raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
        if draft_run.status != PayrollRunStatus.UTKAST.value:
            raise PayrollRunStateError(
                "bare et utkast til lønnskjøring kan forhåndsvises som utkast"
            )
        allow_run_id = draft_run.id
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
        allow_run_id=allow_run_id,
        allow_draft_period=(year, month) if allow_run_id is None else None,
    )
    return preview

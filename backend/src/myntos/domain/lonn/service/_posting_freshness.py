"""Pre-posting freshness verification for payroll drafts.

Draft payroll runs snapshot withholding tax, frikort remaining balance,
cumulative monthly tabelltrekk, zone 1a AGA allowance, 12G OTP cap, and 6G
senior feriepenger supplement cap at creation/update time. Before posting a
draft into the immutable general ledger, we recompute all statutory figures
against the live posted state, current tax cards, and current payroll settings.
If any figure has moved, posting is refused with ``PayrollRunConflictError``
(HTTP 409) so the user refreshes and reviews the updated draft before booking.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga, feriepenger, skattetrekk
from myntos.domain.lonn.errors import InvalidPayrollDataError, PayrollRunConflictError
from myntos.domain.lonn.models import Employee, PayrollRun
from myntos.domain.lonn.skattetrekk import TaxCardInput

from ._holiday_pay import HolidayPayBalanceState, compute_holiday_pay_state
from ._monthly_tax import (
    compute_regular_and_extra_taxable,
    prior_monthly_tabelltrekk_totals,
    summarize_variable_lines,
)
from ._preview_rules import _ytd_totals_for_year, resolve_effective_tax_card
from .settings import get_settings_for_company

STALE_PAYROLL_DRAFT_ERROR = (
    "skattetrekk, arbeidsgiveravgift, OTP eller feriepenger har endret seg siden "
    "lønnsutkastet ble opprettet (for eksempel på grunn av bokførte lønnskjøringer, "
    "oppdaterte skattekort eller endrede innstillinger). Oppdater utkastet før bokføring."
)


def _norm_opt_pct(val: Decimal | None) -> Decimal | None:
    return quantize_money(val) if val is not None else None


async def assert_payroll_draft_figures_fresh(
    db: AsyncSession,
    *,
    company: Company,
    run: PayrollRun,
    holiday_state: HolidayPayBalanceState | None,
    resolved_hp_splits: Mapping[int, tuple[Decimal, Decimal]],
) -> None:
    """Refuse posting with :class:`PayrollRunConflictError` if statutory figures are stale."""
    settings_row = await get_settings_for_company(db, company)
    zone = settings_row.aga_zone
    rule = settings_row.aga_beregningsregel
    nominal_aga_rate = aga.aga_rate(zone, year=run.year, beregningsregel=rule)
    otp_rate = settings_row.otp_rate

    if (
        run.aga_zone != zone
        or run.aga_beregningsregel != rule
        or run.aga_rate != nominal_aga_rate
        or run.otp_rate != otp_rate
    ):
        raise PayrollRunConflictError(STALE_PAYROLL_DRAFT_ERROR)

    emp_ids = sorted({ln.employee_id for ln in run.lines})
    # Always reload employees with per-year tax_cards so newly registered or
    # updated tax cards are never missed via SQLAlchemy's identity-map cache.
    emp_rows = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.tax_cards))
            .where(Employee.company_id == company.id, Employee.id.in_(emp_ids))
            .execution_options(populate_existing=True)
        )
    )
    emp_by_id = {emp.id: emp for emp in emp_rows}

    ytd_by_emp, ytd_company_aga_basis = await _ytd_totals_for_year(db, company, run.year)
    effective_holiday_state = (
        holiday_state
        if holiday_state is not None
        else await compute_holiday_pay_state(
            db, company, up_to_year=run.year, exclude_run_id=run.id
        )
    )
    prior_monthly_tabell = await prior_monthly_tabelltrekk_totals(
        db,
        company,
        year=run.year,
        month=run.month,
        holiday_state=effective_holiday_state,
        exclude_run_id=run.id,
    )

    running_zone_1a_basis = ytd_company_aga_basis
    for ln in run.lines:
        emp = emp_by_id.get(ln.employee_id)
        if emp is None:
            raise PayrollRunConflictError(STALE_PAYROLL_DRAFT_ERROR)

        resolved_card = resolve_effective_tax_card(emp, year=run.year, month=run.month)
        if (
            ln.skattekort_type != resolved_card.card_type.value
            or ln.skattekort_tabell != resolved_card.tabellnummer
            or _norm_opt_pct(ln.skattekort_prosent) != _norm_opt_pct(resolved_card.prosent)
        ):
            raise PayrollRunConflictError(STALE_PAYROLL_DRAFT_ERROR)

        var_totals = summarize_variable_lines(ln.variable_lines)
        emp_ytd = ytd_by_emp.get(ln.employee_id, {})
        prior_same_year_taxable_hp = effective_holiday_state.same_year_taxable_paid.get(
            (ln.employee_id, run.year), ZERO
        )
        frikort_used_so_far = (
            resolved_card.frikort_brukt
            + emp_ytd.get("gross", ZERO)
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

        if ln.holiday_pay_payout > ZERO:
            tax_free_hp, taxable_hp = resolved_hp_splits.get(
                ln.employee_id,
                (
                    quantize_money(ln.holiday_pay_prior_year_part or ZERO),
                    quantize_money(ln.holiday_pay_same_year_part or ZERO),
                ),
            )
        else:
            tax_free_hp, taxable_hp = ZERO, ZERO

        regular_gross, extra_taxable = compute_regular_and_extra_taxable(
            base_salary=ln.base_salary,
            bonus=ln.bonus,
            other_taxable=ln.other_taxable,
            vacation_deduction=ln.vacation_deduction,
            taxable_benefits=ln.taxable_benefits,
            travel_taxable=ln.travel_taxable,
            var_totals=var_totals,
        )
        prior_month = prior_monthly_tabell.get(ln.employee_id)
        if prior_month is not None:
            prior_reg, prior_tbl_tax, prior_is_halved = prior_month.withholding_args(
                halv_skatt=run.halv_skatt
            )
        else:
            prior_reg, prior_tbl_tax, prior_is_halved = ZERO, ZERO, False

        withholding = skattetrekk.compute_withholding(
            regular_gross=regular_gross,
            extra_taxable=extra_taxable,
            holiday_pay_payout=tax_free_hp,
            taxable_holiday_pay=taxable_hp,
            card=card_input,
            year=run.year,
            halv_skatt=run.halv_skatt,
            prior_month_regular_gross=prior_reg,
            prior_month_table_tax=prior_tbl_tax,
            prior_month_table_tax_is_halved=prior_is_halved,
        )

        skip_standing_extra = run.halv_skatt or withholding.taxable_basis <= ZERO
        eff_extra_amount = (
            ln.extra_tax_override_amount
            if ln.extra_tax_override_amount is not None
            else (ZERO if skip_standing_extra else (emp.extra_tax_amount or ZERO))
        )
        eff_extra_min_percent = (
            (
                ln.extra_tax_override_min_percent
                if ln.extra_tax_override_min_percent > ZERO
                else None
            )
            if ln.extra_tax_override_min_percent is not None
            else (None if skip_standing_extra else emp.extra_tax_min_percent)
        )
        cash_before_tax = (
            ln.gross_salary
            + ln.holiday_pay_payout
            + ln.travel_tax_free
            + ln.travel_taxable
            - ln.net_deduction
            - ln.garnishment_deduction
        )
        try:
            extra_tax_res = skattetrekk.apply_voluntary_extra_withholding(
                base_tax=withholding.amount,
                taxable_base=withholding.taxable_basis,
                extra_tax_amount=eff_extra_amount,
                extra_tax_min_percent=eff_extra_min_percent,
                target_total_tax=ln.target_forskuddstrekk_override,
                employee_name=emp.full_name,
                max_payable_before_tax=cash_before_tax,
            )
        except InvalidPayrollDataError as exc:
            # A previously valid target_forskuddstrekk_override is now below the
            # recalculated statutory skattekort floor.
            raise PayrollRunConflictError(STALE_PAYROLL_DRAFT_ERROR) from exc

        expected_forskuddstrekk = extra_tax_res.total_tax
        expected_extra_forskuddstrekk = extra_tax_res.extra_tax
        expected_net_pay = cash_before_tax - expected_forskuddstrekk

        # OTP (12G annual cap per employee).
        raw_otp_basis = max(ZERO, ln.gross_salary - var_totals.non_otp_earnings)
        if run.year in feriepenger.GRUNNBELOP_BY_YEAR:
            otp_cap = feriepenger.twelve_g_cap(run.year)
            remaining_otp_under_cap = max(
                ZERO, quantize_money(otp_cap - emp_ytd.get("otp_basis", ZERO))
            )
            expected_otp_basis = min(raw_otp_basis, remaining_otp_under_cap)
        else:
            expected_otp_basis = raw_otp_basis
        expected_otp_amount = quantize_money(expected_otp_basis * otp_rate)

        # AGA (zone 1a fribelop and current rate).
        expected_aga_basis = (
            ln.gross_salary
            - var_totals.non_aga_earnings
            + var_totals.non_aga_gross_deductions
            + ln.holiday_pay_payout
            + expected_otp_amount
            + ln.travel_taxable
            + ln.taxable_benefits
        )
        aga_calc = aga.compute_aga(
            expected_aga_basis,
            zone=zone,
            year=run.year,
            beregningsregel=rule,
            ytd_zone_1a_basis=running_zone_1a_basis,
        )
        running_zone_1a_basis += max(ZERO, expected_aga_basis)
        expected_aga_amount = aga_calc.amount

        # Feriepenger (6G senior supplement cap and current rate).
        emp_base_fp_rate = (
            emp.feriepenger_rate
            if emp.feriepenger_rate is not None
            else settings_row.default_feriepenger_rate
        )
        fp_rate = feriepenger.effective_feriepenger_rate(
            emp_base_fp_rate, birth_date=emp.birth_date, year=run.year
        )
        fp_calc = feriepenger.compute_feriepenger_accrual(
            ln.feriepenger_basis,
            rate=fp_rate,
            ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", ZERO),
            year=run.year,
        )
        expected_fp_accrued = fp_calc.total_accrued
        expected_aga_fp_accrued = quantize_money(expected_fp_accrued * nominal_aga_rate)

        if (
            quantize_money(ln.forskuddstrekk) != quantize_money(expected_forskuddstrekk)
            or quantize_money(ln.extra_forskuddstrekk)
            != quantize_money(expected_extra_forskuddstrekk)
            or quantize_money(ln.net_pay) != quantize_money(expected_net_pay)
            or quantize_money(ln.otp_basis) != quantize_money(expected_otp_basis)
            or quantize_money(ln.otp_amount) != quantize_money(expected_otp_amount)
            or quantize_money(ln.aga_basis) != quantize_money(expected_aga_basis)
            or quantize_money(ln.aga_amount) != quantize_money(expected_aga_amount)
            or quantize_money(ln.feriepenger_accrued) != quantize_money(expected_fp_accrued)
            or quantize_money(ln.aga_feriepenger_accrued) != quantize_money(expected_aga_fp_accrued)
        ):
            raise PayrollRunConflictError(STALE_PAYROLL_DRAFT_ERROR)

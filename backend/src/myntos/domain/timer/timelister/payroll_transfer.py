"""1-click transfer of approved timesheet periods into draft payroll runs."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.lonn import service as lonn_service
from myntos.domain.lonn.errors import PayrollRunStateError
from myntos.domain.lonn.models import (
    Employee,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableKind,
    PayrollVariableLine,
)
from myntos.domain.reise.models import TravelClaim
from myntos.domain.timer.errors import (
    InvalidTimerDataError,
    TimesheetAlreadyTransferredError,
    TimesheetStateError,
)
from myntos.domain.timer.models import TimeEntry, TimesheetPeriod, TimesheetStatus

from ._common import (
    _EVENING_WEEKEND_MULT,
    _MONTHS_PER_YEAR,
    _OVERTIME_50_MULT,
    _OVERTIME_100_MULT,
    _TWO_DECIMALS,
    _WEEKS_PER_YEAR,
    ZERO,
    EmployeeTimeSettingsView,
    TimesheetHoursBreakdown,
    TimesheetPayrollTransferResult,
    TransferredVariableLineSummary,
    _summarize_entries,
    logger,
)
from .periods import get_timesheet_period
from .settings import get_employee_time_settings


def _derive_hourly_wage(employee: Employee, settings: EmployeeTimeSettingsView) -> Decimal:
    if settings.hourly_wage_rate is not None and settings.hourly_wage_rate > ZERO:
        return settings.hourly_wage_rate
    if employee.employments:
        primary = [e for e in employee.employments if e.is_primary]
        emp = primary[0] if primary else employee.employments[0]
        if emp.monthly_salary > ZERO and emp.hours_per_week > ZERO:
            # Standard Norwegian monthly divisor: hours_per_week * 52 / 12 (162.50 h for 37.5 h/wk).
            monthly_hours = emp.hours_per_week * _WEEKS_PER_YEAR / _MONTHS_PER_YEAR
            return (emp.monthly_salary / monthly_hours).quantize(
                _TWO_DECIMALS, rounding=ROUND_HALF_UP
            )
    return ZERO


def _is_hourly_salaried(employee: Employee, settings: EmployeeTimeSettingsView) -> bool:
    if settings.hourly_wage_rate is not None and settings.hourly_wage_rate > ZERO:
        return True
    if employee.employments:
        primary = [e for e in employee.employments if e.is_primary]
        emp = primary[0] if primary else employee.employments[0]
        return emp.salary_type == "timeloenn"
    return False


def _build_payroll_variable_lines(
    *,
    period: TimesheetPeriod,
    employee: Employee,
    settings: EmployeeTimeSettingsView,
    breakdown: TimesheetHoursBreakdown,
    include_normal_hours: bool | None,
) -> list[lonn_service.VariableLineInput]:
    """Convert approved timesheet hours into ``lonn_service.VariableLineInput`` rows."""
    base_hourly = _derive_hourly_wage(employee, settings)
    transfer_normal = (
        include_normal_hours
        if include_normal_hours is not None
        else _is_hourly_salaried(employee, settings)
    )
    span = f"{period.period_start.isoformat()} - {period.period_end.isoformat()}"
    lines: list[lonn_service.VariableLineInput] = []

    if transfer_normal and breakdown.normal_hours > ZERO:
        if base_hourly <= ZERO:
            raise InvalidTimerDataError(
                "mangler timelønnssats (hourly_wage_rate) eller månedslønn for å overføre "
                "normaltimer til lønn"
            )
        lines.append(
            lonn_service.VariableLineInput(
                employee_id=employee.id,
                kind=PayrollVariableKind.TIMELONN.value,
                description=f"Timelønn fra timeliste ({span})",
                hours=breakdown.normal_hours,
                rate=base_hourly,
                amount=_q2(breakdown.normal_hours * base_hourly),
                feriepenger_eligible=True,
                is_net_deduction=False,
            )
        )

    if breakdown.overtime_50_hours > ZERO:
        ot50_rate = (
            settings.overtime_50_rate
            if settings.overtime_50_rate is not None and settings.overtime_50_rate > ZERO
            else (_q2(base_hourly * _OVERTIME_50_MULT) if base_hourly > ZERO else ZERO)
        )
        if ot50_rate <= ZERO:
            raise InvalidTimerDataError(
                "mangler overtidssats 50 % (eller grunnlag for timesats) i ansattinnstillingene"
            )
        lines.append(
            lonn_service.VariableLineInput(
                employee_id=employee.id,
                kind=PayrollVariableKind.OVERTID.value,
                description=f"Overtid 50 % fra timeliste ({span})",
                hours=breakdown.overtime_50_hours,
                rate=ot50_rate,
                amount=_q2(breakdown.overtime_50_hours * ot50_rate),
                feriepenger_eligible=True,
                is_net_deduction=False,
            )
        )

    if breakdown.overtime_100_hours > ZERO:
        ot100_rate = (
            settings.overtime_100_rate
            if settings.overtime_100_rate is not None and settings.overtime_100_rate > ZERO
            else (_q2(base_hourly * _OVERTIME_100_MULT) if base_hourly > ZERO else ZERO)
        )
        if ot100_rate <= ZERO:
            raise InvalidTimerDataError(
                "mangler overtidssats 100 % (eller grunnlag for timesats) i ansattinnstillingene"
            )
        lines.append(
            lonn_service.VariableLineInput(
                employee_id=employee.id,
                kind=PayrollVariableKind.OVERTID.value,
                description=f"Overtid 100 % fra timeliste ({span})",
                hours=breakdown.overtime_100_hours,
                rate=ot100_rate,
                amount=_q2(breakdown.overtime_100_hours * ot100_rate),
                feriepenger_eligible=True,
                is_net_deduction=False,
            )
        )

    if breakdown.evening_weekend_hours > ZERO:
        kveld_rate = (
            settings.overtime_50_rate
            if settings.overtime_50_rate is not None and settings.overtime_50_rate > ZERO
            else (_q2(base_hourly * _EVENING_WEEKEND_MULT) if base_hourly > ZERO else ZERO)
        )
        if kveld_rate <= ZERO:
            raise InvalidTimerDataError("mangler timesats for kveld/helg i ansattinnstillingene")
        lines.append(
            lonn_service.VariableLineInput(
                employee_id=employee.id,
                kind=PayrollVariableKind.TILLEGG.value,
                description=f"Kvelds-/helgetillegg fra timeliste ({span})",
                hours=breakdown.evening_weekend_hours,
                rate=kveld_rate,
                amount=_q2(breakdown.evening_weekend_hours * kveld_rate),
                feriepenger_eligible=True,
                is_net_deduction=False,
            )
        )

    return lines


async def _append_variable_lines_to_draft_run(
    db: AsyncSession,
    *,
    company: Company,
    run: PayrollRun,
    new_var_lines: Sequence[lonn_service.VariableLineInput],
) -> None:
    """Append variable lines to an existing ``utkast`` PayrollRun and recompute its totals."""
    overrides: list[lonn_service.LineOverrideInput] = [
        lonn_service.LineOverrideInput(
            employee_id=ln.employee_id,
            base_salary=ln.base_salary,
            bonus=ln.bonus,
            other_taxable=ln.other_taxable,
            vacation_deduction=ln.vacation_deduction,
            holiday_pay_payout=ln.holiday_pay_payout,
        )
        for ln in run.lines
    ]
    all_vars: list[lonn_service.VariableLineInput] = [
        lonn_service.VariableLineInput(
            employee_id=vl.employee_id,
            kind=vl.kind,
            description=vl.description,
            hours=vl.hours,
            rate=vl.rate,
            amount=vl.amount,
            feriepenger_eligible=vl.feriepenger_eligible,
            is_net_deduction=vl.is_net_deduction,
        )
        for ln in run.lines
        for vl in ln.variable_lines
    ]
    all_vars.extend(new_var_lines)

    # Include any travel claims already attached to this draft during recalculation.
    linked_claims = list(
        await db.scalars(
            select(TravelClaim).where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id == run.id,
            )
        )
    )
    claim_ids = [c.id for c in linked_claims]
    for claim in linked_claims:
        claim.payroll_run_id = None
    try:
        preview = await lonn_service.preview_payroll_run(
            db,
            company=company,
            year=run.year,
            month=run.month,
            payday=run.payday,
            is_june_settlement=run.is_june_settlement,
            halv_skatt=run.halv_skatt,
            overrides=overrides,
            variable_lines=all_vars,
            travel_claim_ids=claim_ids,
        )
    finally:
        for claim in linked_claims:
            claim.payroll_run_id = run.id

    existing_by_emp = {ln.employee_id: ln for ln in run.lines}
    for computed in preview.lines:
        row = existing_by_emp.get(computed.employee_id)
        if row is None:
            row = PayrollRunLine(
                company_id=company.id,
                payroll_run_id=run.id,
                employee_id=computed.employee_id,
                employment_id=computed.employment_id,
                employee_name=computed.employee_name,
                skattekort_type=computed.skattekort_type,
                skattekort_tabell=computed.skattekort_tabell,
                skattekort_prosent=computed.skattekort_prosent,
                base_salary=computed.base_salary,
                bonus=computed.bonus,
                other_taxable=computed.other_taxable,
                vacation_deduction=computed.vacation_deduction,
                holiday_pay_payout=computed.holiday_pay_payout,
                gross_salary=computed.gross_salary,
                forskuddstrekk=computed.forskuddstrekk,
                net_pay=computed.net_pay,
                feriepenger_basis=computed.feriepenger_basis,
                feriepenger_rate=computed.feriepenger_rate,
                feriepenger_accrued=computed.feriepenger_accrued,
                aga_basis=computed.aga_basis,
                aga_amount=computed.aga_amount,
                aga_feriepenger_accrued=computed.aga_feriepenger_accrued,
                otp_basis=computed.otp_basis,
                otp_amount=computed.otp_amount,
                travel_tax_free=computed.travel_tax_free,
                travel_taxable=computed.travel_taxable,
                net_deduction=computed.net_deduction,
            )
            run.lines.append(row)
            existing_by_emp[computed.employee_id] = row
        else:
            row.base_salary = computed.base_salary
            row.bonus = computed.bonus
            row.other_taxable = computed.other_taxable
            row.vacation_deduction = computed.vacation_deduction
            row.holiday_pay_payout = computed.holiday_pay_payout
            row.gross_salary = computed.gross_salary
            row.forskuddstrekk = computed.forskuddstrekk
            row.net_pay = computed.net_pay
            row.feriepenger_basis = computed.feriepenger_basis
            row.feriepenger_rate = computed.feriepenger_rate
            row.feriepenger_accrued = computed.feriepenger_accrued
            row.aga_basis = computed.aga_basis
            row.aga_amount = computed.aga_amount
            row.aga_feriepenger_accrued = computed.aga_feriepenger_accrued
            row.otp_basis = computed.otp_basis
            row.otp_amount = computed.otp_amount
            row.travel_tax_free = computed.travel_tax_free
            row.travel_taxable = computed.travel_taxable
            row.net_deduction = computed.net_deduction

    run.total_gross = preview.total_gross
    run.total_holiday_pay_payout = preview.total_holiday_pay_payout
    run.total_vacation_deduction = preview.total_vacation_deduction
    run.total_forskuddstrekk = preview.total_forskuddstrekk
    run.total_net = preview.total_net
    run.total_aga = preview.total_aga
    run.total_feriepenger_accrued = preview.total_feriepenger_accrued
    run.total_aga_feriepenger_accrued = preview.total_aga_feriepenger_accrued
    run.total_otp = preview.total_otp
    run.total_travel_tax_free = preview.total_travel_tax_free
    run.total_travel_taxable = preview.total_travel_taxable
    run.total_net_deduction = preview.total_net_deduction
    await db.flush()

    for vl in new_var_lines:
        target_line = existing_by_emp[vl.employee_id]
        assert vl.amount is not None  # noqa: S101 - always populated by _build_payroll_variable_lines
        db.add(
            PayrollVariableLine(
                company_id=company.id,
                payroll_run_id=run.id,
                payroll_run_line_id=target_line.id,
                employee_id=vl.employee_id,
                kind=vl.kind,
                description=vl.description,
                hours=vl.hours,
                rate=vl.rate,
                amount=vl.amount,
                feriepenger_eligible=(
                    True if vl.feriepenger_eligible is None else vl.feriepenger_eligible
                ),
                is_net_deduction=vl.is_net_deduction,
            )
        )
    await db.flush()


async def transfer_timesheet_to_payroll(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_id: int,
    payroll_run_id: int | None = None,
    year: int | None = None,
    month: int | None = None,
    include_normal_hours: bool | None = None,
) -> TimesheetPayrollTransferResult:
    """Transfer an approved timesheet period's hours & overtime into a draft ``PayrollRun``.

    Either appends ``PayrollVariableLine`` rows to an existing ``utkast`` run
    (``payroll_run_id``) and recomputes tax/AGA/OTP/feriepenger, or creates a
    new draft payroll run for ``(year, month)`` (defaulting to the period's
    end month). Stamps ``payroll_run_id`` atomically with conditional
    ``WHERE payroll_run_id IS NULL`` updates so hours can never be transferred
    twice.
    """
    await db.execute(
        select(TimesheetPeriod.id)
        .where(TimesheetPeriod.id == period_id, TimesheetPeriod.company_id == company.id)
        .with_for_update()
    )
    period = await get_timesheet_period(db, company=company, period_id=period_id)
    if period.status == TimesheetStatus.OVERFORT_LONN.value or period.payroll_run_id is not None:
        raise TimesheetAlreadyTransferredError(
            "timelisteperioden er allerede overført til en lønnskjøring"
        )
    if period.status != TimesheetStatus.GODKJENT.value:
        raise TimesheetStateError(
            "timelisten må godkjennes før den kan overføres til lønn "
            f"(nåværende status: «{period.status}»)"
        )

    if period.employee_id is None or period.employee is None:
        raise InvalidTimerDataError(
            "denne timelisten tilhører en bruker som ikke er koblet til en ansattprofil under "
            "Lønn ennå. Koble brukeren til en ansatt på /lonn/ før overføring til lønnskjøring."
        )

    entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                TimeEntry.employee_id == period.employee_id,
                TimeEntry.worked_on >= period.period_start,
                TimeEntry.worked_on <= period.period_end,
            )
        )
    )
    if not entries:
        raise InvalidTimerDataError("timelisteperioden har ingen timeregistreringer å overføre")
    if any(e.payroll_run_id is not None for e in entries):
        raise TimesheetAlreadyTransferredError(
            "en eller flere timeregistreringer i perioden er allerede overført til en lønnskjøring"
        )

    employee = period.employee
    settings_view = await get_employee_time_settings(db, company=company, employee_id=employee.id)
    breakdown = _summarize_entries(entries)
    new_var_lines = _build_payroll_variable_lines(
        period=period,
        employee=employee,
        settings=settings_view,
        breakdown=breakdown,
        include_normal_hours=include_normal_hours,
    )
    if not new_var_lines:
        raise InvalidTimerDataError(
            "ingen lønnslinjer å overføre for denne perioden. Fastlønnede ansatte uten overtid "
            "eller tillegg overfører kun når overtid er registrert eller «include_normal_hours» er "
            "slått på med gyldig timesats"
        )

    created_new_draft = False
    if payroll_run_id is not None:
        await db.execute(
            select(PayrollRun.id)
            .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
            .with_for_update()
        )
        run = await lonn_service.get_payroll_run(db, company, payroll_run_id)
        if run.status != PayrollRunStatus.UTKAST.value:
            raise PayrollRunStateError(
                "kan bare overføre timelister til en lønnskjøring med status «utkast»"
            )
        await _append_variable_lines_to_draft_run(
            db, company=company, run=run, new_var_lines=new_var_lines
        )
    else:
        target_year = year if year is not None else period.period_end.year
        target_month = month if month is not None else period.period_end.month
        run = await lonn_service.create_payroll_run_draft(
            db,
            company=company,
            user_id=user.id,
            year=target_year,
            month=target_month,
            variable_lines=new_var_lines,
        )
        created_new_draft = True

    # Atomic conditional stamp on both period and entries so concurrent transfers cannot double-pay.
    period_upd = await db.execute(
        update(TimesheetPeriod)
        .where(
            TimesheetPeriod.id == period.id,
            TimesheetPeriod.company_id == company.id,
            TimesheetPeriod.status == TimesheetStatus.GODKJENT.value,
            TimesheetPeriod.payroll_run_id.is_(None),
        )
        .values(status=TimesheetStatus.OVERFORT_LONN.value, payroll_run_id=run.id)
        .execution_options(synchronize_session="fetch")
    )
    if int(cast(CursorResult[Any], period_upd).rowcount or 0) != 1:
        raise TimesheetAlreadyTransferredError(
            "timelisteperioden ble allerede overført av en annen forespørsel"
        )

    entry_ids = [e.id for e in entries]
    entry_upd = await db.execute(
        update(TimeEntry)
        .where(
            TimeEntry.id.in_(entry_ids),
            TimeEntry.company_id == company.id,
            TimeEntry.payroll_run_id.is_(None),
        )
        .values(payroll_run_id=run.id, timesheet_period_id=period.id)
        .execution_options(synchronize_session="fetch")
    )
    if int(cast(CursorResult[Any], entry_upd).rowcount or 0) != len(entry_ids):
        raise TimesheetAlreadyTransferredError(
            "en eller flere timeregistreringer ble allerede overført av en annen forespørsel"
        )

    await db.flush()
    summaries = tuple(
        TransferredVariableLineSummary(
            kind=vl.kind,
            description=vl.description,
            hours=vl.hours or ZERO,
            rate=vl.rate or ZERO,
            amount=vl.amount or ZERO,
        )
        for vl in new_var_lines
    )
    total_amount = _q2(sum((s.amount for s in summaries), ZERO))
    logger.info(
        "Transferred timesheet period %s (%s entries, %s NOK) to payroll run %s in company %s",
        period.id,
        len(entry_ids),
        total_amount,
        run.id,
        company.id,
    )
    return TimesheetPayrollTransferResult(
        company_id=company.id,
        period_id=period.id,
        employee_id=employee.id,
        employee_name=employee.full_name,
        payroll_run_id=run.id,
        payroll_period=run.period,
        created_new_draft=created_new_draft,
        transferred_entry_count=len(entry_ids),
        variable_lines=summaries,
        total_transferred_amount=total_amount,
    )

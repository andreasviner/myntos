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
)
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


async def _posted_base_salary_employee_ids(
    db: AsyncSession, *, company: Company, year: int, month: int
) -> set[int]:
    """Return employee IDs that already received posted base salary in ``(year, month)``."""
    return set(
        await db.scalars(
            select(PayrollRunLine.employee_id)
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.month == month,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRunLine.base_salary > ZERO,
            )
        )
    )


async def _append_variable_lines_to_draft_run(
    db: AsyncSession,
    *,
    company: Company,
    run: PayrollRun,
    new_var_lines: Sequence[lonn_service.VariableLineInput],
    zero_base_employee_ids: set[int] | None = None,
) -> PayrollRun:
    """Append variable lines to an existing ``utkast`` PayrollRun via ``update_payroll_run_draft``.

    Delegates to :func:`lonn_service.update_payroll_run_draft` so every existing
    tax override (``extra_tax_override_amount``, ``extra_tax_override_min_percent``,
    ``target_forskuddstrekk_override``), salary/bonus override, custom pay-code
    metadata, benefit, garnishment, and travel claim on the draft is preserved
    intact.
    """
    all_vars: list[lonn_service.VariableLineInput] = []
    for ln in run.lines:
        for vl in ln.variable_lines:
            uses_hours_rate = vl.hours is not None and vl.rate is not None
            all_vars.append(
                lonn_service.VariableLineInput(
                    employee_id=vl.employee_id,
                    kind=vl.kind,
                    description=vl.description,
                    hours=vl.hours if uses_hours_rate else None,
                    rate=vl.rate if uses_hours_rate else None,
                    amount=None if uses_hours_rate else vl.amount,
                    feriepenger_eligible=vl.feriepenger_eligible,
                    is_net_deduction=vl.is_net_deduction,
                    pay_code_id=vl.pay_code_id,
                    gl_account=vl.gl_account,
                    aga_liable=vl.aga_liable,
                    taxable=vl.taxable,
                    amelding_beskrivelse=vl.amelding_beskrivelse,
                )
            )
    all_vars.extend(new_var_lines)

    # For supplementary drafts created after an ordinary run for the same month
    # was already posted, prevent newly added employees from pulling a duplicate
    # fixed monthly salary into the draft.
    existing_emp_ids = {ln.employee_id for ln in run.lines}
    extra_patches: list[lonn_service.DraftLineOverridePatch] | None = None
    if zero_base_employee_ids:
        missing_paid = sorted(zero_base_employee_ids - existing_emp_ids)
        if missing_paid:
            extra_patches = [
                lonn_service.DraftLineOverridePatch(employee_id=eid, base_salary=ZERO)
                for eid in missing_paid
            ]

    return await lonn_service.update_payroll_run_draft(
        db,
        company=company,
        payroll_run_id=run.id,
        overrides=extra_patches,
        variable_lines=all_vars,
    )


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
        paid_base_ids = await _posted_base_salary_employee_ids(
            db, company=company, year=run.year, month=run.month
        )
        run = await _append_variable_lines_to_draft_run(
            db,
            company=company,
            run=run,
            new_var_lines=new_var_lines,
            zero_base_employee_ids=paid_base_ids,
        )
    else:
        target_year = year if year is not None else period.period_end.year
        target_month = month if month is not None else period.period_end.month
        # Serialize per company before looking up an existing draft for this month
        # so repeated «Overfør til lønn» clicks accumulate into one draft instead
        # of creating duplicate runs with full monthly salaries.
        await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
        existing_draft_id = await db.scalar(
            select(PayrollRun.id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == target_year,
                PayrollRun.month == target_month,
                PayrollRun.status == PayrollRunStatus.UTKAST.value,
            )
            .order_by(PayrollRun.id.desc())
            .limit(1)
        )
        paid_base_ids = await _posted_base_salary_employee_ids(
            db, company=company, year=target_year, month=target_month
        )
        if existing_draft_id is not None:
            run = await lonn_service.get_payroll_run(db, company, int(existing_draft_id))
            run = await _append_variable_lines_to_draft_run(
                db,
                company=company,
                run=run,
                new_var_lines=new_var_lines,
                zero_base_employee_ids=paid_base_ids,
            )
        else:
            has_posted_month = bool(
                await db.scalar(
                    select(PayrollRun.id)
                    .where(
                        PayrollRun.company_id == company.id,
                        PayrollRun.year == target_year,
                        PayrollRun.month == target_month,
                        PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                    )
                    .limit(1)
                )
            )
            # If the month's ordinary run is already posted, create a supplementary
            # draft with base_salary=0 for every employee already paid base salary
            # so transferring late hours never duplicates fixed monthly salaries.
            supplementary_overrides = [
                lonn_service.LineOverrideInput(employee_id=eid, base_salary=ZERO)
                for eid in sorted(paid_base_ids)
            ]
            run = await lonn_service.create_payroll_run_draft(
                db,
                company=company,
                user_id=user.id,
                year=target_year,
                month=target_month,
                overrides=supplementary_overrides,
                variable_lines=new_var_lines,
                allow_duplicate=has_posted_month,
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

"""Per-employee time, internal cost, overtime rate, and flexitime settings."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.errors import InvalidTimerDataError
from myntos.domain.timer.models import EmployeeTimeSettings

from ._common import (
    _DEFAULT_WEEKLY_HOURS,
    ZERO,
    EmployeeTimeSettingsView,
    _checked_opt_money,
    _default_weekly_hours_for_employee,
)


async def get_employee_time_settings(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int,
    period_start: date | None = None,
    period_end: date | None = None,
) -> EmployeeTimeSettingsView:
    """Read per-employee weekly hours, cost rate, overtime rates, and opening flexitime."""
    employee = await timer_service._require_employee(db, company, employee_id)
    row = await db.scalar(
        select(EmployeeTimeSettings).where(
            EmployeeTimeSettings.company_id == company.id,
            EmployeeTimeSettings.employee_id == employee.id,
        )
    )
    if row is None:
        return EmployeeTimeSettingsView(
            company_id=company.id,
            employee_id=employee.id,
            employee_name=employee.full_name,
            normal_hours_per_week=_default_weekly_hours_for_employee(
                employee, period_start=period_start, period_end=period_end
            ),
            internal_cost_rate=ZERO,
            overtime_50_rate=None,
            overtime_100_rate=None,
            hourly_wage_rate=None,
            flexitime_opening_hours=ZERO,
            is_persisted=False,
            updated_at=None,
        )
    return EmployeeTimeSettingsView(
        company_id=company.id,
        employee_id=employee.id,
        employee_name=employee.full_name,
        normal_hours_per_week=_q2(row.normal_hours_per_week),
        internal_cost_rate=_q2(row.internal_cost_rate),
        overtime_50_rate=_q2(row.overtime_50_rate) if row.overtime_50_rate is not None else None,
        overtime_100_rate=_q2(row.overtime_100_rate) if row.overtime_100_rate is not None else None,
        hourly_wage_rate=_q2(row.hourly_wage_rate) if row.hourly_wage_rate is not None else None,
        flexitime_opening_hours=_q2(row.flexitime_opening_hours),
        is_persisted=True,
        updated_at=as_utc(row.updated_at),
    )


async def upsert_employee_time_settings(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int,
    normal_hours_per_week: Decimal = _DEFAULT_WEEKLY_HOURS,
    internal_cost_rate: Decimal = ZERO,
    overtime_50_rate: Decimal | None = None,
    overtime_100_rate: Decimal | None = None,
    hourly_wage_rate: Decimal | None = None,
    flexitime_opening_hours: Decimal = ZERO,
) -> EmployeeTimeSettingsView:
    """Create or update time, internal cost, overtime, and flexitime settings for an employee."""
    employee = await timer_service._require_employee(db, company, employee_id)

    checked_weekly = timer_service._quantize_2(
        normal_hours_per_week, field="normalarbeidstid per uke"
    )
    if checked_weekly <= ZERO or checked_weekly > Decimal("168.00"):
        raise InvalidTimerDataError(
            "normalarbeidstid per uke må være større enn 0 og høyst 168 timer"
        )
    checked_cost = timer_service._quantize_2(internal_cost_rate, field="intern kostpris per time")
    if checked_cost < ZERO:
        raise InvalidTimerDataError("intern kostpris per time kan ikke være negativ")

    checked_ot50 = _checked_opt_money(overtime_50_rate, field="overtidssats 50 %")
    checked_ot100 = _checked_opt_money(overtime_100_rate, field="overtidssats 100 %")
    checked_wage = _checked_opt_money(hourly_wage_rate, field="timelønnssats")
    checked_flex = timer_service._quantize_2(
        flexitime_opening_hours,
        field="inngående fleksitidssaldo",
        max_abs=timer_service.MAX_TIMER_HOURS,
    )

    # Serialize concurrent upserts per employee and recover via savepoint on
    # first-row unique races.
    await db.execute(
        select(Employee.id)
        .where(Employee.id == employee.id, Employee.company_id == company.id)
        .with_for_update()
    )
    now = utc_now()

    def _apply_settings(target: EmployeeTimeSettings) -> None:
        target.normal_hours_per_week = checked_weekly
        target.internal_cost_rate = checked_cost
        target.overtime_50_rate = checked_ot50
        target.overtime_100_rate = checked_ot100
        target.hourly_wage_rate = checked_wage
        target.flexitime_opening_hours = checked_flex
        target.updated_at = now
        target.updated_by_user_id = user.id

    row = await db.scalar(
        select(EmployeeTimeSettings)
        .where(
            EmployeeTimeSettings.company_id == company.id,
            EmployeeTimeSettings.employee_id == employee.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        candidate = EmployeeTimeSettings(
            company_id=company.id,
            employee_id=employee.id,
        )
        _apply_settings(candidate)
        try:
            async with db.begin_nested():
                db.add(candidate)
                await db.flush()
            row = candidate
        except IntegrityError:
            row = await db.scalar(
                select(EmployeeTimeSettings)
                .where(
                    EmployeeTimeSettings.company_id == company.id,
                    EmployeeTimeSettings.employee_id == employee.id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if row is None:  # pragma: no cover - defensive
                raise
            _apply_settings(row)
            await db.flush()
    else:
        _apply_settings(row)
        await db.flush()
    return EmployeeTimeSettingsView(
        company_id=company.id,
        employee_id=employee.id,
        employee_name=employee.full_name,
        normal_hours_per_week=_q2(row.normal_hours_per_week),
        internal_cost_rate=_q2(row.internal_cost_rate),
        overtime_50_rate=_q2(row.overtime_50_rate) if row.overtime_50_rate is not None else None,
        overtime_100_rate=_q2(row.overtime_100_rate) if row.overtime_100_rate is not None else None,
        hourly_wage_rate=_q2(row.hourly_wage_rate) if row.hourly_wage_rate is not None else None,
        flexitime_opening_hours=_q2(row.flexitime_opening_hours),
        is_persisted=True,
        updated_at=as_utc(row.updated_at),
    )

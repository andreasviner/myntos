"""Shared constants, ownership predicates, and non-financial views for self-service timelister."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.lonn.models import Employee
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.models import TimeEntry

ZERO = Decimal("0.00")
_TWO_DECIMALS = Decimal("0.01")
_DEFAULT_WEEKLY_HOURS = Decimal("37.50")
_WORKDAYS_PER_WEEK = Decimal("5")
_AML_DAILY_LIMIT_SECONDS = 9 * 3600
_AML_WEEKLY_LIMIT_SECONDS = 40 * 3600
_MAX_PERIOD_DAYS = 62


async def resolve_own_employee(
    db: AsyncSession,
    *,
    company_id: int,
    user_id: int,
    populate_existing: bool = False,
) -> Employee | None:
    """Return the signed-in user's linked ``Employee`` row on ``company_id``, or ``None``."""
    stmt = (
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.company_id == company_id, Employee.user_id == user_id)
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    emp: Employee | None = await db.scalar(stmt)
    return emp


def _own_entry_clause(user_id: int, own_emp_id: int | None) -> ColumnElement[bool]:
    # Require employee_id IS NULL on the user_id fallback branch so an entry
    # recorded for a colleague by an admin who later drops to `ansatt` is never
    # treated as the creator's own entry.
    if own_emp_id is not None:
        return or_(
            TimeEntry.employee_id == own_emp_id,
            TimeEntry.employee_id.is_(None) & (TimeEntry.user_id == user_id),
        )
    return TimeEntry.employee_id.is_(None) & (TimeEntry.user_id == user_id)


def _is_own_entry(entry: TimeEntry, *, user_id: int, own_emp_id: int | None) -> bool:
    if own_emp_id is not None and entry.employee_id == own_emp_id:
        return True
    return entry.employee_id is None and entry.user_id == user_id


# --- Value objects (strictly non-financial) ------------------------------------------


@dataclass(frozen=True)
class SelfActivityPresetView:
    id: int
    project_id: int | None
    name: str
    default_billable: bool
    sort_order: int


@dataclass(frozen=True)
class SelfProjectView:
    """Project metadata visible to an employee: zero rates, budgets, or customer financials."""

    id: int
    code: str
    name: str
    active: bool
    activities: tuple[SelfActivityPresetView, ...]


@dataclass(frozen=True)
class SelfWeeklyDayView:
    worked_on: date
    weekday_index: int
    is_public_holiday: bool
    holiday_name: str | None
    expected_hours: Decimal
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    total_worked_hours: Decimal
    flex_delta_hours: Decimal
    entries: tuple[TimeEntry, ...]
    total_worked_duration_seconds: int = 0


@dataclass(frozen=True)
class SelfWeeklyTimesheetView:
    company_id: int
    user_id: int
    employee_id: int | None
    display_name: str
    iso_year: int
    iso_week: int
    week_start: date
    week_end: date
    normal_hours_per_week: Decimal
    total_worked_hours: Decimal
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    delta_vs_normal_hours: Decimal
    week_flex_delta_hours: Decimal
    flexitime_opening_hours: Decimal
    flexitime_balance_hours: Decimal
    warnings: tuple[str, ...]
    period: timelister_service.TimesheetPeriodOverview | None
    days: tuple[SelfWeeklyDayView, ...]
    total_worked_duration_seconds: int = 0
    locked_dates: frozenset[date] = frozenset()


@dataclass(frozen=True)
class SelfProjectSummaryRow:
    project_id: int
    project_code: str
    project_name: str
    total_hours: Decimal
    billable_hours: Decimal
    non_billable_hours: Decimal
    entry_count: int
    total_duration_seconds: int = 0
    billable_duration_seconds: int = 0


@dataclass(frozen=True)
class SelfSummaryView:
    company_id: int
    date_from: date
    date_to: date
    total_worked_hours: Decimal
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    billable_hours: Decimal
    entry_count: int
    by_project: tuple[SelfProjectSummaryRow, ...]
    entries: tuple[TimeEntry, ...]
    total_worked_duration_seconds: int = 0
    billable_duration_seconds: int = 0


@dataclass(frozen=True)
class ProjectMemberView:
    user_id: int
    full_name: str
    email: str
    role: str


@dataclass(frozen=True)
class ProjectAccessView:
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    restrict_members: bool
    members: tuple[ProjectMemberView, ...]


@dataclass(frozen=True)
class TeamMemberWeekRow:
    user_id: int | None
    employee_id: int | None
    full_name: str
    email: str | None
    role: str | None
    normal_hours_per_week: Decimal
    total_worked_hours: Decimal
    normal_hours: Decimal
    overtime_hours: Decimal
    avspasering_hours: Decimal
    period_id: int | None
    period_status: str  # 'ikke_sendt' | TimesheetStatus
    total_worked_duration_seconds: int = 0


@dataclass(frozen=True)
class TeamWeeklyOverview:
    company_id: int
    iso_year: int
    iso_week: int
    week_start: date
    week_end: date
    submitted_count: int
    approved_count: int
    missing_count: int
    total_hours: Decimal
    members: tuple[TeamMemberWeekRow, ...]
    total_duration_seconds: int = 0

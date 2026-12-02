"""Self-scoped time tracking domain service for ``timelister.myntos.no``.

Every query and mutation here is strictly bounded to the signed-in caller
(``user.id`` and their optional linked ``Employee`` row on ``company.id``) and
returns ZERO financial or accounting figures: no hourly billing rates, no NOK
amounts, no internal cost rates, no invoice IDs, no payroll run IDs, and no
colleagues' entries.

Also hosts the manager-only helpers used by the approval & setup tab of
``timelister.myntos.no``: per-project member allow-lists, activity presets,
bulk timesheet approval, and team weekly overview.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.core.holidays import norwegian_public_holidays
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import CompanyMembership, OrganizationRole, User
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import service as timer_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.errors import (
    InvalidTimerDataError,
    ProjectInactiveError,
    ProjectNotFoundError,
    TimeEntryNotFoundError,
    TimesheetStateError,
)
from myntos.domain.timer.models import (
    VALID_TIMESHEET_STATUSES,
    Project,
    ProjectMember,
    TimeActivityPreset,
    TimeEntry,
    TimeEntryKind,
    TimesheetPeriod,
    TimesheetStatus,
)

_OSLO_TZ = ZoneInfo("Europe/Oslo")
ZERO = Decimal("0.00")
_TWO_DECIMALS = Decimal("0.01")
_DEFAULT_WEEKLY_HOURS = Decimal("37.50")
_WORKDAYS_PER_WEEK = Decimal("5")
_AML_DAILY_LIMIT = Decimal("9.00")
_AML_WEEKLY_LIMIT = Decimal("40.00")
_MAX_PERIOD_DAYS = 62


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)


async def resolve_own_employee(
    db: AsyncSession, *, company_id: int, user_id: int
) -> Employee | None:
    """Return the signed-in user's linked ``Employee`` row on ``company_id``, or ``None``."""
    emp: Employee | None = await db.scalar(
        select(Employee)
        .options(selectinload(Employee.employments))
        .where(Employee.company_id == company_id, Employee.user_id == user_id)
    )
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
    """Project metadata visible to an employee — zero rates, budgets, or customer financials."""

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


@dataclass(frozen=True)
class SelfProjectSummaryRow:
    project_id: int
    project_code: str
    project_name: str
    total_hours: Decimal
    billable_hours: Decimal
    non_billable_hours: Decimal
    entry_count: int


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


# --- Allowed projects & presets ------------------------------------------------------


async def list_allowed_projects(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
) -> list[SelfProjectView]:
    """Return active projects ``user`` is allowed to log hours on (strictly non-financial)."""
    projects = list(
        await db.scalars(
            select(Project)
            .where(Project.company_id == company.id, Project.active.is_(True))
            .order_by(Project.code.asc(), Project.id.asc())
        )
    )
    if not projects:
        return []

    is_manager = has_permission(role, Permission.LEDGER_CLOSE)
    if not is_manager:
        assigned_ids = set(
            await db.scalars(
                select(ProjectMember.project_id).where(
                    ProjectMember.company_id == company.id,
                    ProjectMember.user_id == user.id,
                )
            )
        )
        projects = [p for p in projects if not p.restrict_members or p.id in assigned_ids]

    presets = list(
        await db.scalars(
            select(TimeActivityPreset)
            .where(
                TimeActivityPreset.company_id == company.id,
                TimeActivityPreset.active.is_(True),
            )
            .order_by(TimeActivityPreset.sort_order.asc(), TimeActivityPreset.name.asc())
        )
    )
    global_presets = [
        SelfActivityPresetView(
            id=pr.id,
            project_id=None,
            name=pr.name,
            default_billable=pr.default_billable,
            sort_order=pr.sort_order,
        )
        for pr in presets
        if pr.project_id is None
    ]
    by_proj: dict[int, list[SelfActivityPresetView]] = defaultdict(list)
    for pr in presets:
        if pr.project_id is not None:
            by_proj[pr.project_id].append(
                SelfActivityPresetView(
                    id=pr.id,
                    project_id=pr.project_id,
                    name=pr.name,
                    default_billable=pr.default_billable,
                    sort_order=pr.sort_order,
                )
            )

    return [
        SelfProjectView(
            id=p.id,
            code=p.code,
            name=p.name,
            active=p.active,
            activities=tuple(by_proj.get(p.id, []) + global_presets),
        )
        for p in projects
    ]


async def assert_project_allowed(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    project_id: int,
) -> Project:
    """Return ``Project`` if active and accessible to ``user``, else 404 ``project_not_found``."""
    project = await db.scalar(
        select(Project).where(Project.id == project_id, Project.company_id == company.id)
    )
    if project is None:
        raise ProjectNotFoundError("finner ikke prosjektet")
    if project.restrict_members and not has_permission(role, Permission.LEDGER_CLOSE):
        member_row = await db.scalar(
            select(ProjectMember.id).where(
                ProjectMember.company_id == company.id,
                ProjectMember.project_id == project.id,
                ProjectMember.user_id == user.id,
            )
        )
        if member_row is None:
            # 404 rather than 403 so restricted project IDs cannot be enumerated.
            raise ProjectNotFoundError("finner ikke prosjektet")
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert og kan ikke føres timer på"
        )
    return project


# --- Self weekly timesheet, entries, copy week, periods, summary ---------------------


async def _load_own_overlapping_period(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int,
    own_emp_id: int | None,
    week_start: date,
    week_end: date,
) -> timelister_service.TimesheetPeriodOverview | None:
    if own_emp_id is not None:
        owner_filter = or_(
            TimesheetPeriod.employee_id == own_emp_id,
            (TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user_id)),
        )
    else:
        owner_filter = TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user_id)
    overlapping = await db.scalar(
        select(TimesheetPeriod)
        .options(selectinload(TimesheetPeriod.employee))
        .where(
            TimesheetPeriod.company_id == company.id,
            owner_filter,
            TimesheetPeriod.period_start <= week_end,
            TimesheetPeriod.period_end >= week_start,
        )
        .order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
    )
    if overlapping is None:
        return None
    return (await timelister_service._enrich_periods(db, company, [overlapping]))[0]


async def get_self_weekly_timesheet(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    week_date: date | None = None,
) -> SelfWeeklyTimesheetView:
    """Build the caller's own Monday-Sunday weekly grid with holidays, flexitime & aml warnings."""
    ref_date = week_date if week_date is not None else utc_now().astimezone(_OSLO_TZ).date()
    week_start = ref_date - timedelta(days=ref_date.weekday())
    week_end = week_start + timedelta(days=6)
    iso_year, iso_week, _ = week_start.isocalendar()

    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    display_name = own_emp.full_name if own_emp is not None else user.full_name
    normal_hours_per_week = _DEFAULT_WEEKLY_HOURS
    flexitime_opening = ZERO

    if own_emp_id is not None:
        settings_view = await timelister_service.get_employee_time_settings(
            db, company=company, employee_id=own_emp_id
        )
        normal_hours_per_week = settings_view.normal_hours_per_week
        flexitime_opening = settings_view.flexitime_opening_hours

    history_entries = list(
        await db.scalars(
            select(TimeEntry)
            .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
            .where(
                TimeEntry.company_id == company.id,
                _own_entry_clause(user.id, own_emp_id),
                TimeEntry.worked_on <= week_end,
            )
            .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
        )
    )

    expected_per_workday = (normal_hours_per_week / _WORKDAYS_PER_WEEK).quantize(
        _TWO_DECIMALS, rounding=ROUND_HALF_UP
    )
    by_date: dict[date, list[TimeEntry]] = defaultdict(list)
    for entry in history_entries:
        by_date[entry.worked_on].append(entry)

    # Cumulative flexitime balance through week_end (public holidays carry 0 expected hours).
    running_flex = flexitime_opening
    for day_date, day_entries in sorted(by_date.items()):
        breakdown = timelister_service._summarize_entries(day_entries)
        holidays = norwegian_public_holidays(day_date.year)
        is_workday = day_date.weekday() < 5 and day_date not in holidays
        expected_d = expected_per_workday if is_workday else ZERO
        running_flex += timelister_service._day_flex_delta(
            normal_hours=breakdown.normal_hours,
            avspasering_hours=breakdown.avspasering_hours,
            expected_hours=expected_d,
        )

    days: list[SelfWeeklyDayView] = []
    week_entries: list[TimeEntry] = []
    week_flex_delta = ZERO
    warnings: list[str] = []

    for offset in range(7):
        current = week_start + timedelta(days=offset)
        holidays = norwegian_public_holidays(current.year)
        holiday_name = holidays.get(current)
        is_holiday = holiday_name is not None
        day_entries = by_date.get(current, [])
        week_entries.extend(day_entries)
        breakdown = timelister_service._summarize_entries(day_entries)
        expected_d = expected_per_workday if (offset < 5 and not is_holiday) else ZERO
        day_flex = timelister_service._day_flex_delta(
            normal_hours=breakdown.normal_hours,
            avspasering_hours=breakdown.avspasering_hours,
            expected_hours=expected_d,
        )
        week_flex_delta += day_flex
        if breakdown.total_worked_hours > _AML_DAILY_LIMIT:
            warnings.append(
                f"{current.strftime('%d.%m.%Y')}: {breakdown.total_worked_hours} t overstiger "
                "alminnelig arbeidstid 9 t/dag (aml. § 10-4)."
            )
        days.append(
            SelfWeeklyDayView(
                worked_on=current,
                weekday_index=offset,
                is_public_holiday=is_holiday,
                holiday_name=holiday_name,
                expected_hours=expected_d,
                normal_hours=breakdown.normal_hours,
                overtime_50_hours=breakdown.overtime_50_hours,
                overtime_100_hours=breakdown.overtime_100_hours,
                evening_weekend_hours=breakdown.evening_weekend_hours,
                avspasering_hours=breakdown.avspasering_hours,
                total_worked_hours=breakdown.total_worked_hours,
                flex_delta_hours=day_flex,
                entries=tuple(day_entries),
            )
        )

    week_totals = timelister_service._summarize_entries(week_entries)
    if week_totals.total_worked_hours > _AML_WEEKLY_LIMIT:
        warnings.append(
            f"Uke {iso_week}: {week_totals.total_worked_hours} t overstiger alminnelig "
            "arbeidstid 40 t/uke (aml. § 10-4)."
        )

    period_overview = await _load_own_overlapping_period(
        db,
        company=company,
        user_id=user.id,
        own_emp_id=own_emp_id,
        week_start=week_start,
        week_end=week_end,
    )

    return SelfWeeklyTimesheetView(
        company_id=company.id,
        user_id=user.id,
        employee_id=own_emp_id,
        display_name=display_name,
        iso_year=iso_year,
        iso_week=iso_week,
        week_start=week_start,
        week_end=week_end,
        normal_hours_per_week=_q2(normal_hours_per_week),
        total_worked_hours=week_totals.total_worked_hours,
        normal_hours=week_totals.normal_hours,
        overtime_50_hours=week_totals.overtime_50_hours,
        overtime_100_hours=week_totals.overtime_100_hours,
        evening_weekend_hours=week_totals.evening_weekend_hours,
        avspasering_hours=week_totals.avspasering_hours,
        delta_vs_normal_hours=_q2(week_totals.total_worked_hours - normal_hours_per_week),
        week_flex_delta_hours=_q2(week_flex_delta),
        flexitime_opening_hours=_q2(flexitime_opening),
        flexitime_balance_hours=_q2(running_flex),
        warnings=tuple(warnings),
        period=period_overview,
        days=tuple(days),
    )


def compute_hours_from_range(
    *, started_at: datetime, ended_at: datetime, break_minutes: int
) -> Decimal:
    """Compute exact Decimal net hours from a start/end timestamp range and break minutes."""
    start_utc = as_utc(started_at)
    end_utc = as_utc(ended_at)
    if end_utc <= start_utc:
        raise InvalidTimerDataError("sluttidspunkt må være etter starttidspunkt")
    checked_break = timer_service._validate_break_minutes(break_minutes)
    net_seconds = Decimal(str((end_utc - start_utc).total_seconds())) - (
        Decimal(checked_break) * Decimal("60")
    )
    if net_seconds <= ZERO:
        raise InvalidTimerDataError("pausen kan ikke være lengre enn eller lik arbeidstiden")
    hours = (net_seconds / Decimal("3600")).quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)
    if hours <= ZERO or hours > timer_service.MAX_HOURS_PER_ENTRY:
        raise InvalidTimerDataError("beregnede timer må være mellom 0,01 og 24,00 timer")
    return hours


async def create_self_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    project_id: int,
    worked_on: date,
    hours: Decimal | None,
    activity: str,
    description: str = "",
    billable: bool = True,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    break_minutes: int = 0,
    entry_kind: str = TimeEntryKind.NORMAL.value,
) -> TimeEntry:
    """Create a time entry strictly for ``user`` on an allowed active project (no rate override)."""
    await assert_project_allowed(db, company=company, user=user, role=role, project_id=project_id)
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)

    resolved_hours: Decimal
    if hours is not None:
        resolved_hours = hours
    elif started_at is not None and ended_at is not None:
        resolved_hours = compute_hours_from_range(
            started_at=started_at, ended_at=ended_at, break_minutes=break_minutes
        )
    else:
        raise InvalidTimerDataError("oppgi enten antall timer eller både start- og sluttidspunkt")

    return await timer_service.create_time_entry(
        db,
        company=company,
        user=user,
        project_id=project_id,
        worked_on=worked_on,
        hours=resolved_hours,
        hourly_rate=None,  # Server derives rate internally; employee never sets or sees it.
        billable=billable,
        activity=activity,
        description=description,
        employee_id=own_emp.id if own_emp is not None else None,
        started_at=started_at,
        ended_at=ended_at,
        break_minutes=break_minutes,
        entry_kind=entry_kind,
    )


async def update_self_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    entry_id: int,
    worked_on: date | timer_service._Unset = timer_service.UNSET,
    hours: Decimal | timer_service._Unset = timer_service.UNSET,
    billable: bool | timer_service._Unset = timer_service.UNSET,
    activity: str | timer_service._Unset = timer_service.UNSET,
    description: str | timer_service._Unset = timer_service.UNSET,
    started_at: datetime | None | timer_service._Unset = timer_service.UNSET,
    ended_at: datetime | None | timer_service._Unset = timer_service.UNSET,
    break_minutes: int | timer_service._Unset = timer_service.UNSET,
    entry_kind: str | timer_service._Unset = timer_service.UNSET,
) -> TimeEntry:
    """Edit an unbilled, unlocked time entry strictly owned by ``user``."""
    del role
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    entry = await timer_service.get_time_entry(db, company=company, entry_id=entry_id)
    if not _is_own_entry(entry, user_id=user.id, own_emp_id=own_emp_id):
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")

    target_date = entry.worked_on if isinstance(worked_on, timer_service._Unset) else worked_on
    await timer_service.assert_date_not_in_locked_period(
        db, company=company, employee_id=entry.employee_id, worked_on=target_date, user_id=user.id
    )
    return await timer_service.update_time_entry(
        db,
        company=company,
        entry_id=entry.id,
        worked_on=worked_on,
        hours=hours,
        hourly_rate=timer_service.UNSET,  # Never alter billing rate from self-service.
        billable=billable,
        activity=activity,
        description=description,
        employee_id=timer_service.UNSET,  # Never re-assign to another employee.
        started_at=started_at,
        ended_at=ended_at,
        break_minutes=break_minutes,
        entry_kind=entry_kind,
    )


async def delete_self_time_entry(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    entry_id: int,
) -> None:
    """Delete an unbilled, unlocked time entry strictly owned by ``user``."""
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    entry = await timer_service.get_time_entry(db, company=company, entry_id=entry_id)
    if not _is_own_entry(entry, user_id=user.id, own_emp_id=own_emp_id):
        raise TimeEntryNotFoundError("finner ikke timeregistreringen")
    await timer_service.assert_date_not_in_locked_period(
        db,
        company=company,
        employee_id=entry.employee_id,
        worked_on=entry.worked_on,
        user_id=user.id,
    )
    await timer_service.delete_time_entry(db, company=company, entry_id=entry.id)


async def copy_previous_week(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    role: OrganizationRole,
    target_week_date: date,
) -> list[TimeEntry]:
    """Copy the caller's own time entries from the prior ISO week (+7 days) into target week.

    Skips projects that are no longer active or accessible to ``user``, skips
    public holidays in the target week, and refuses if the target week is locked.
    """
    week_start = target_week_date - timedelta(days=target_week_date.weekday())
    week_end = week_start + timedelta(days=6)
    prev_start = week_start - timedelta(days=7)
    prev_end = week_end - timedelta(days=7)

    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None

    for offset in range(7):
        await timer_service.assert_date_not_in_locked_period(
            db,
            company=company,
            employee_id=own_emp_id,
            worked_on=week_start + timedelta(days=offset),
            user_id=user.id,
        )

    prev_entries = list(
        await db.scalars(
            select(TimeEntry)
            .options(selectinload(TimeEntry.project))
            .where(
                TimeEntry.company_id == company.id,
                _own_entry_clause(user.id, own_emp_id),
                TimeEntry.worked_on >= prev_start,
                TimeEntry.worked_on <= prev_end,
            )
            .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
        )
    )
    if not prev_entries:
        raise InvalidTimerDataError("ingen timer funnet i forrige uke å kopiere")

    allowed_ids = {
        p.id for p in await list_allowed_projects(db, company=company, user=user, role=role)
    }
    created: list[TimeEntry] = []
    for src in prev_entries:
        if src.project_id not in allowed_ids:
            continue
        target_day = src.worked_on + timedelta(days=7)
        if target_day in norwegian_public_holidays(target_day.year):
            continue
        new_entry = await timer_service.create_time_entry(
            db,
            company=company,
            user=user,
            project_id=src.project_id,
            worked_on=target_day,
            hours=src.hours,
            hourly_rate=None,
            billable=src.billable,
            activity=src.activity,
            description=src.description,
            employee_id=own_emp_id,
            break_minutes=src.break_minutes,
            entry_kind=src.entry_kind,
        )
        created.append(new_entry)

    if not created:
        raise InvalidTimerDataError(
            "fant ingen aktive, tilgjengelige prosjekter eller arbeidsdager å kopiere fra "
            "forrige uke"
        )
    return created


async def list_self_timesheet_periods(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    status_filter: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[timelister_service.TimesheetPeriodOverview]:
    """List strictly the caller's own timesheet periods (payroll-linked or contractor)."""
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    if own_emp_id is not None:
        owner_filter = or_(
            TimesheetPeriod.employee_id == own_emp_id,
            (TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user.id)),
        )
    else:
        owner_filter = TimesheetPeriod.employee_id.is_(None) & (TimesheetPeriod.user_id == user.id)

    query = (
        select(TimesheetPeriod)
        .options(selectinload(TimesheetPeriod.employee))
        .where(TimesheetPeriod.company_id == company.id, owner_filter)
    )
    if status_filter is not None:
        cleaned = status_filter.strip().lower()
        if cleaned not in VALID_TIMESHEET_STATUSES:
            raise InvalidTimerDataError(
                "ugyldig statusfilter. Velg utkast, innsendt, godkjent, avvist eller overfort_lonn"
            )
        query = query.where(TimesheetPeriod.status == cleaned)
    if date_from is not None:
        query = query.where(TimesheetPeriod.period_end >= date_from)
    if date_to is not None:
        query = query.where(TimesheetPeriod.period_start <= date_to)

    periods = list(
        await db.scalars(
            query.order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
        )
    )
    return await timelister_service._enrich_periods(db, company, periods)


async def submit_self_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_start: date,
    period_end: date,
) -> timelister_service.TimesheetPeriodOverview:
    """Submit caller's own timesheet period for approval (with or without Employee row)."""
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    if own_emp is not None:
        # Ensure any entries logged by this user in the range carry their employee_id too.
        unlinked_entries = list(
            await db.scalars(
                select(TimeEntry).where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.user_id == user.id,
                    TimeEntry.employee_id.is_(None),
                    TimeEntry.worked_on >= period_start,
                    TimeEntry.worked_on <= period_end,
                )
            )
        )
        for entry in unlinked_entries:
            entry.employee_id = own_emp.id
        if unlinked_entries:
            await db.flush()
        return await timelister_service.submit_timesheet_period(
            db,
            company=company,
            user=user,
            employee_id=own_emp.id,
            period_start=period_start,
            period_end=period_end,
        )

    # Contractor / non-payroll time-logger path (employee_id=None, user_id=user.id).
    if period_end < period_start:
        raise InvalidTimerDataError("sluttdato kan ikke være før startdato")
    if (period_end - period_start).days > _MAX_PERIOD_DAYS:
        raise InvalidTimerDataError(
            f"en timelisteperiode kan dekke høyst {_MAX_PERIOD_DAYS} dager om gangen"
        )

    overlapping = list(
        await db.scalars(
            select(TimesheetPeriod).where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id.is_(None),
                TimesheetPeriod.user_id == user.id,
                TimesheetPeriod.period_start <= period_end,
                TimesheetPeriod.period_end >= period_start,
            )
        )
    )
    exact_period: TimesheetPeriod | None = None
    for existing in overlapping:
        if existing.period_start == period_start and existing.period_end == period_end:
            exact_period = existing
        else:
            raise TimesheetStateError(
                "det finnes allerede en overlappende timelisteperiode "
                f"({existing.period_start.isoformat()} - {existing.period_end.isoformat()})"
            )

    entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                TimeEntry.employee_id.is_(None),
                TimeEntry.user_id == user.id,
                TimeEntry.worked_on >= period_start,
                TimeEntry.worked_on <= period_end,
            )
        )
    )
    if not entries:
        raise InvalidTimerDataError("det finnes ingen timeregistreringer i valgt periode")

    now = utc_now()
    if exact_period is not None:
        if exact_period.status not in (TimesheetStatus.UTKAST.value, TimesheetStatus.AVVIST.value):
            raise TimesheetStateError(
                f"timelisteperioden er allerede i status «{exact_period.status}» og kan ikke "
                "sendes inn på nytt"
            )
        period = exact_period
        period.status = TimesheetStatus.INNSENDT.value
        period.submitted_at = now
        period.submitted_by_user_id = user.id
        period.rejection_reason = None
        period.approved_at = None
        period.approved_by_user_id = None
    else:
        period = TimesheetPeriod(
            company_id=company.id,
            employee_id=None,
            user_id=user.id,
            period_start=period_start,
            period_end=period_end,
            status=TimesheetStatus.INNSENDT.value,
            submitted_at=now,
            submitted_by_user_id=user.id,
            created_at=now,
        )
        db.add(period)
        await db.flush()

    for entry in entries:
        if entry.payroll_run_id is None:
            entry.timesheet_period_id = period.id
    await db.flush()

    loaded = await timelister_service.get_timesheet_period(db, company=company, period_id=period.id)
    return (await timelister_service._enrich_periods(db, company, [loaded]))[0]


async def get_self_summary(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    date_from: date,
    date_to: date,
) -> SelfSummaryView:
    """Aggregate the caller's own hours over ``[date_from, date_to]`` with zero financial data."""
    if date_to < date_from:
        raise InvalidTimerDataError("til-dato kan ikke være før fra-dato")
    own_emp = await resolve_own_employee(db, company_id=company.id, user_id=user.id)
    own_emp_id = own_emp.id if own_emp is not None else None
    entries = list(
        await db.scalars(
            select(TimeEntry)
            .options(selectinload(TimeEntry.project))
            .where(
                TimeEntry.company_id == company.id,
                _own_entry_clause(user.id, own_emp_id),
                TimeEntry.worked_on >= date_from,
                TimeEntry.worked_on <= date_to,
            )
            .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
        )
    )
    totals = timelister_service._summarize_entries(entries)
    billable_total = _q2(sum((e.hours for e in entries if e.billable), ZERO))

    grouped: dict[int, list[TimeEntry]] = defaultdict(list)
    for entry in entries:
        grouped[entry.project_id].append(entry)

    by_project: list[SelfProjectSummaryRow] = []
    for pid, proj_entries in grouped.items():
        first = proj_entries[0]
        p_total = _q2(sum((e.hours for e in proj_entries), ZERO))
        p_billable = _q2(sum((e.hours for e in proj_entries if e.billable), ZERO))
        by_project.append(
            SelfProjectSummaryRow(
                project_id=pid,
                project_code=first.project.code,
                project_name=first.project.name,
                total_hours=p_total,
                billable_hours=p_billable,
                non_billable_hours=_q2(p_total - p_billable),
                entry_count=len(proj_entries),
            )
        )
    by_project.sort(key=lambda r: (r.project_code, r.project_name))

    return SelfSummaryView(
        company_id=company.id,
        date_from=date_from,
        date_to=date_to,
        total_worked_hours=totals.total_worked_hours,
        normal_hours=totals.normal_hours,
        overtime_50_hours=totals.overtime_50_hours,
        overtime_100_hours=totals.overtime_100_hours,
        evening_weekend_hours=totals.evening_weekend_hours,
        avspasering_hours=totals.avspasering_hours,
        billable_hours=billable_total,
        entry_count=totals.entry_count,
        by_project=tuple(by_project),
        entries=tuple(entries),
    )


def render_self_summary_csv(summary: SelfSummaryView) -> bytes:
    """Render caller's own hours as Norwegian Excel CSV (UTF-8 BOM, ``;``) — zero NOK/rates."""
    from myntos.domain.ledger.report_csv import _safe_text

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "Dato",
            "Prosjektkode",
            "Prosjekt",
            "Aktivitet",
            "Timetype",
            "Timer",
            "Pause (min)",
            "Fakturerbar",
            "Beskrivelse",
        ]
    )
    for e in summary.entries:
        writer.writerow(
            [
                e.worked_on.isoformat(),
                _safe_text(e.project.code),
                _safe_text(e.project.name),
                _safe_text(e.activity),
                _safe_text(e.entry_kind),
                str(e.hours).replace(".", ","),
                str(e.break_minutes),
                "Ja" if e.billable else "Nei",
                _safe_text(e.description),
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# --- Manager helpers: project members, activity presets, bulk approve, team week -----


async def get_project_access(
    db: AsyncSession, *, company: Company, project_id: int
) -> ProjectAccessView:
    """Read project member restriction flag and assigned users (manager-only)."""
    project = await timer_service.get_project(db, company=company, project_id=project_id)
    rows = (
        await db.execute(
            select(ProjectMember.user_id, User.full_name, User.email, CompanyMembership.role)
            .join(User, User.id == ProjectMember.user_id)
            .join(
                CompanyMembership,
                (CompanyMembership.company_id == company.id)
                & (CompanyMembership.user_id == ProjectMember.user_id),
            )
            .where(
                ProjectMember.company_id == company.id,
                ProjectMember.project_id == project.id,
            )
            .order_by(User.full_name.asc(), User.id.asc())
        )
    ).all()
    members = tuple(
        ProjectMemberView(
            user_id=int(uid),
            full_name=str(name),
            email=str(email),
            role=role.value if isinstance(role, OrganizationRole) else str(role),
        )
        for uid, name, email, role in rows
    )
    return ProjectAccessView(
        company_id=company.id,
        project_id=project.id,
        project_code=project.code,
        project_name=project.name,
        restrict_members=bool(project.restrict_members),
        members=members,
    )


async def set_project_access(
    db: AsyncSession,
    *,
    company: Company,
    project_id: int,
    restrict_members: bool,
    user_ids: Sequence[int],
) -> ProjectAccessView:
    """Update a project's member allow-list (validating every user belongs to ``company``)."""
    project = await timer_service.get_project(db, company=company, project_id=project_id)
    unique_ids = sorted(set(user_ids))
    if unique_ids:
        valid_ids = set(
            await db.scalars(
                select(CompanyMembership.user_id).where(
                    CompanyMembership.company_id == company.id,
                    CompanyMembership.user_id.in_(unique_ids),
                )
            )
        )
        unknown = [uid for uid in unique_ids if uid not in valid_ids]
        if unknown:
            raise InvalidTimerDataError("en eller flere valgte brukere er ikke medlem av selskapet")

    project.restrict_members = restrict_members
    await db.execute(
        delete(ProjectMember).where(
            ProjectMember.company_id == company.id,
            ProjectMember.project_id == project.id,
        )
    )
    now = utc_now()
    for uid in unique_ids:
        db.add(
            ProjectMember(
                company_id=company.id,
                project_id=project.id,
                user_id=uid,
                created_at=now,
            )
        )
    await db.flush()
    return await get_project_access(db, company=company, project_id=project.id)


async def list_activity_presets(
    db: AsyncSession, *, company: Company, project_id: int | None = None
) -> list[TimeActivityPreset]:
    query = select(TimeActivityPreset).where(
        TimeActivityPreset.company_id == company.id,
        TimeActivityPreset.active.is_(True),
    )
    if project_id is not None:
        await timer_service.get_project(db, company=company, project_id=project_id)
        query = query.where(
            or_(
                TimeActivityPreset.project_id == project_id,
                TimeActivityPreset.project_id.is_(None),
            )
        )
    return list(
        await db.scalars(
            query.order_by(
                TimeActivityPreset.project_id.is_not(None).desc(),
                TimeActivityPreset.sort_order.asc(),
                TimeActivityPreset.name.asc(),
            )
        )
    )


async def create_activity_preset(
    db: AsyncSession,
    *,
    company: Company,
    name: str,
    project_id: int | None = None,
    default_billable: bool = True,
    sort_order: int = 0,
) -> TimeActivityPreset:
    cleaned = " ".join(name.split()).strip()
    if not cleaned:
        raise InvalidTimerDataError("aktivitetsnavn må fylles ut")
    if len(cleaned) > 80:
        raise InvalidTimerDataError("aktivitetsnavn kan ha høyst 80 tegn")
    if sort_order < 0:
        raise InvalidTimerDataError("sorteringsrekkefølge kan ikke være negativ")
    if project_id is not None:
        await timer_service.get_project(db, company=company, project_id=project_id)

    preset = TimeActivityPreset(
        company_id=company.id,
        project_id=project_id,
        name=cleaned,
        default_billable=default_billable,
        sort_order=sort_order,
        active=True,
        created_at=utc_now(),
    )
    db.add(preset)
    await db.flush()
    return preset


async def delete_activity_preset(db: AsyncSession, *, company: Company, preset_id: int) -> None:
    preset = await db.scalar(
        select(TimeActivityPreset).where(
            TimeActivityPreset.id == preset_id,
            TimeActivityPreset.company_id == company.id,
        )
    )
    if preset is None:
        raise ProjectNotFoundError("finner ikke aktivitetsmalen")
    await db.delete(preset)
    await db.flush()


async def bulk_approve_timesheet_periods(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_ids: Sequence[int],
) -> list[timelister_service.TimesheetPeriodOverview]:
    """Approve multiple submitted timesheet periods atomically inside one request."""
    unique_ids = list(dict.fromkeys(period_ids))
    if not unique_ids:
        raise InvalidTimerDataError("velg minst én timeliste å godkjenne")
    results: list[timelister_service.TimesheetPeriodOverview] = []
    for pid in unique_ids:
        results.append(
            await timelister_service.approve_timesheet_period(
                db, company=company, user=user, period_id=pid
            )
        )
    return results


async def get_team_weekly_overview(
    db: AsyncSession,
    *,
    company: Company,
    week_date: date | None = None,
) -> TeamWeeklyOverview:
    """Manager overview of every team member's hours and submission status for one ISO week."""
    ref_date = week_date if week_date is not None else utc_now().astimezone(_OSLO_TZ).date()
    week_start = ref_date - timedelta(days=ref_date.weekday())
    week_end = week_start + timedelta(days=6)
    iso_year, iso_week, _ = week_start.isocalendar()

    member_rows = (
        await db.execute(
            select(CompanyMembership, User)
            .join(User, User.id == CompanyMembership.user_id)
            .where(CompanyMembership.company_id == company.id)
            .order_by(User.full_name.asc(), User.id.asc())
        )
    ).all()
    employees = list(
        await db.scalars(
            select(Employee)
            .options(selectinload(Employee.employments))
            .where(Employee.company_id == company.id, Employee.is_active.is_(True))
            .order_by(Employee.full_name.asc(), Employee.id.asc())
        )
    )
    emp_by_user: dict[int, Employee] = {e.user_id: e for e in employees if e.user_id is not None}

    entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                TimeEntry.worked_on >= week_start,
                TimeEntry.worked_on <= week_end,
            )
        )
    )
    periods = list(
        await db.scalars(
            select(TimesheetPeriod).where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.period_start <= week_end,
                TimesheetPeriod.period_end >= week_start,
            )
        )
    )

    seen_emp_ids: set[int] = set()
    rows: list[TeamMemberWeekRow] = []

    def _build_row(
        *,
        uid: int | None,
        emp: Employee | None,
        full_name: str,
        email: str | None,
        role: str | None,
    ) -> TeamMemberWeekRow:
        emp_id = emp.id if emp is not None else None
        matched_entries = [
            e
            for e in entries
            if (emp_id is not None and e.employee_id == emp_id)
            or (uid is not None and e.user_id == uid)
        ]
        # Deduplicate in case both user_id and employee_id matched
        unique_entries = list({e.id: e for e in matched_entries}.values())
        breakdown = timelister_service._summarize_entries(unique_entries)
        matched_period = next(
            (
                p
                for p in periods
                if (emp_id is not None and p.employee_id == emp_id)
                or (emp_id is None and uid is not None and p.user_id == uid)
            ),
            None,
        )
        expected_wk = (
            timelister_service._default_weekly_hours_for_employee(emp)
            if emp is not None
            else _DEFAULT_WEEKLY_HOURS
        )
        ot = _q2(
            breakdown.overtime_50_hours
            + breakdown.overtime_100_hours
            + breakdown.evening_weekend_hours
        )
        return TeamMemberWeekRow(
            user_id=uid,
            employee_id=emp_id,
            full_name=full_name,
            email=email,
            role=role,
            normal_hours_per_week=expected_wk,
            total_worked_hours=breakdown.total_worked_hours,
            normal_hours=breakdown.normal_hours,
            overtime_hours=ot,
            avspasering_hours=breakdown.avspasering_hours,
            period_id=matched_period.id if matched_period is not None else None,
            period_status=matched_period.status if matched_period is not None else "ikke_sendt",
        )

    for membership, usr in member_rows:
        emp = emp_by_user.get(usr.id)
        if emp is not None:
            seen_emp_ids.add(emp.id)
        rows.append(
            _build_row(
                uid=usr.id,
                emp=emp,
                full_name=usr.full_name,
                email=usr.email,
                role=membership.role.value,
            )
        )

    for emp in employees:
        if emp.id not in seen_emp_ids:
            rows.append(
                _build_row(
                    uid=emp.user_id,
                    emp=emp,
                    full_name=emp.full_name,
                    email=emp.email,
                    role=None,
                )
            )

    submitted_count = sum(1 for r in rows if r.period_status == TimesheetStatus.INNSENDT.value)
    approved_count = sum(
        1
        for r in rows
        if r.period_status in (TimesheetStatus.GODKJENT.value, TimesheetStatus.OVERFORT_LONN.value)
    )
    missing_count = sum(
        1 for r in rows if r.period_status in ("ikke_sendt", TimesheetStatus.UTKAST.value)
    )
    total_hours = _q2(sum((r.total_worked_hours for r in rows), ZERO))

    return TeamWeeklyOverview(
        company_id=company.id,
        iso_year=iso_year,
        iso_week=iso_week,
        week_start=week_start,
        week_end=week_end,
        submitted_count=submitted_count,
        approved_count=approved_count,
        missing_count=missing_count,
        total_hours=total_hours,
        members=tuple(rows),
    )

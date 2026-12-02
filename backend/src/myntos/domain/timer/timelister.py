"""Employee timesheets (timelister), live clock-in/out (stempling), flexitime & payroll transfer.

Every lookup is strictly scoped to ``company.id`` (docs/company-isolation.md),
every hour, rate, and balance uses exact ``Decimal``, and transferring approved
hours into a draft ``/lonn/`` payroll run stamps ``payroll_run_id`` atomically
so hours can never be transferred twice.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import as_utc, utc_now
from myntos.domain.identity.models import User
from myntos.domain.ledger.models import Company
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
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.errors import (
    ActiveClockExistsError,
    ActiveClockNotFoundError,
    InvalidTimerDataError,
    ProjectInactiveError,
    TimesheetAlreadyTransferredError,
    TimesheetPeriodNotFoundError,
    TimesheetStateError,
)
from myntos.domain.timer.models import (
    VALID_TIMESHEET_STATUSES,
    ActiveClockIn,
    EmployeeTimeSettings,
    TimeEntry,
    TimeEntryKind,
    TimesheetPeriod,
    TimesheetStatus,
)

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")
_TWO_DECIMALS = Decimal("0.01")
_DEFAULT_WEEKLY_HOURS = Decimal("37.50")
_WORKDAYS_PER_WEEK = Decimal("5")
_SECONDS_PER_HOUR = Decimal("3600")
_WEEKS_PER_YEAR = Decimal("52")
_MONTHS_PER_YEAR = Decimal("12")
_OVERTIME_50_MULT = Decimal("1.50")
_OVERTIME_100_MULT = Decimal("2.00")
_EVENING_WEEKEND_MULT = Decimal("1.40")
_MAX_PERIOD_DAYS = 62
_OSLO_TZ = ZoneInfo("Europe/Oslo")


@dataclass(frozen=True)
class EmployeeTimeSettingsView:
    """Effective time-tracking, cost, wage, and flexitime settings for one employee."""

    company_id: int
    employee_id: int
    employee_name: str
    normal_hours_per_week: Decimal
    internal_cost_rate: Decimal
    overtime_50_rate: Decimal | None
    overtime_100_rate: Decimal | None
    hourly_wage_rate: Decimal | None
    flexitime_opening_hours: Decimal
    is_persisted: bool
    updated_at: datetime | None


@dataclass(frozen=True)
class TimesheetHoursBreakdown:
    """Exact hour breakdown by entry kind."""

    total_worked_hours: Decimal
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    entry_count: int


@dataclass(frozen=True)
class TimesheetPeriodOverview:
    """One timesheet period paired with its employee info and live hour totals."""

    period: TimesheetPeriod
    employee_name: str
    submitted_by_name: str | None
    approved_by_name: str | None
    hours: TimesheetHoursBreakdown


@dataclass(frozen=True)
class WeeklyDaySummary:
    """One calendar day inside the Monday-Sunday weekly timesheet grid."""

    worked_on: date
    weekday_index: int  # 0 = Monday .. 6 = Sunday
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
class WeeklyTimesheetView:
    """Monday-Sunday «Min uke» grid with overtime totals and running flexitime balance."""

    company_id: int
    employee_id: int | None
    employee_name: str | None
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
    period: TimesheetPeriodOverview | None
    days: tuple[WeeklyDaySummary, ...]


@dataclass(frozen=True)
class TransferredVariableLineSummary:
    """One variable payroll line generated from an approved timesheet period."""

    kind: str
    description: str
    hours: Decimal
    rate: Decimal
    amount: Decimal


@dataclass(frozen=True)
class TimesheetPayrollTransferResult:
    """Summary returned after transferring an approved timesheet period to a draft payroll run."""

    company_id: int
    period_id: int
    employee_id: int
    employee_name: str
    payroll_run_id: int
    payroll_period: str
    created_new_draft: bool
    transferred_entry_count: int
    variable_lines: tuple[TransferredVariableLineSummary, ...]
    total_transferred_amount: Decimal


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)


def _checked_opt_money(value: Decimal | None, *, field: str) -> Decimal | None:
    if value is None:
        return None
    checked = timer_service._quantize_2(value, field=field)
    if checked < ZERO:
        raise InvalidTimerDataError(f"{field} kan ikke være negativ")
    return checked


def _default_weekly_hours_for_employee(employee: Employee) -> Decimal:
    if employee.employments:
        primary = [e for e in employee.employments if e.is_primary]
        chosen = primary[0] if primary else employee.employments[0]
        if chosen.hours_per_week > ZERO:
            return _q2(chosen.hours_per_week)
    return _DEFAULT_WEEKLY_HOURS


def _day_flex_delta(
    *,
    normal_hours: Decimal,
    avspasering_hours: Decimal,
    expected_hours: Decimal,
) -> Decimal:
    """Compute one day's contribution to the employee's flexitime bank.

    Paid overtime (``overtid_50``, ``overtid_100``, ``kveld_helg``) is settled
    in payroll and never added to flexitime. When normal hours are logged on a
    workday, surplus/deficit relative to ``expected_hours`` drives flexitime
    without double-counting explicit ``avspasering`` covering the same deficit.
    """
    if normal_hours > ZERO:
        base_delta = normal_hours - expected_hours
        if avspasering_hours > ZERO:
            if base_delta < ZERO:
                return _q2(min(base_delta, -avspasering_hours))
            return _q2(base_delta - avspasering_hours)
        return _q2(base_delta)
    if avspasering_hours > ZERO:
        return _q2(-avspasering_hours)
    return ZERO


def _summarize_entries(entries: Sequence[TimeEntry]) -> TimesheetHoursBreakdown:
    normal = ZERO
    ot50 = ZERO
    ot100 = ZERO
    kveld = ZERO
    avsp = ZERO
    for entry in entries:
        if entry.entry_kind == TimeEntryKind.NORMAL.value:
            normal += entry.hours
        elif entry.entry_kind == TimeEntryKind.OVERTID_50.value:
            ot50 += entry.hours
        elif entry.entry_kind == TimeEntryKind.OVERTID_100.value:
            ot100 += entry.hours
        elif entry.entry_kind == TimeEntryKind.KVELD_HELG.value:
            kveld += entry.hours
        elif entry.entry_kind == TimeEntryKind.AVSPASERING.value:
            avsp += entry.hours
    worked = normal + ot50 + ot100 + kveld
    return TimesheetHoursBreakdown(
        total_worked_hours=_q2(worked),
        normal_hours=_q2(normal),
        overtime_50_hours=_q2(ot50),
        overtime_100_hours=_q2(ot100),
        evening_weekend_hours=_q2(kveld),
        avspasering_hours=_q2(avsp),
        entry_count=len(entries),
    )


# --- Employee time & cost settings ---------------------------------------------------


async def get_employee_time_settings(
    db: AsyncSession, *, company: Company, employee_id: int
) -> EmployeeTimeSettingsView:
    """Read per-employee weekly hours, cost rate, overtime rates, and opening flexitime."""
    employee = await lonn_service.get_employee(db, company, employee_id)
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
            normal_hours_per_week=_default_weekly_hours_for_employee(employee),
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
    employee = await lonn_service.get_employee(db, company, employee_id)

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
        flexitime_opening_hours, field="inngående fleksitidssaldo"
    )

    now = utc_now()
    row = await db.scalar(
        select(EmployeeTimeSettings).where(
            EmployeeTimeSettings.company_id == company.id,
            EmployeeTimeSettings.employee_id == employee.id,
        )
    )
    if row is None:
        row = EmployeeTimeSettings(
            company_id=company.id,
            employee_id=employee.id,
            normal_hours_per_week=checked_weekly,
            internal_cost_rate=checked_cost,
            overtime_50_rate=checked_ot50,
            overtime_100_rate=checked_ot100,
            hourly_wage_rate=checked_wage,
            flexitime_opening_hours=checked_flex,
            updated_at=now,
            updated_by_user_id=user.id,
        )
        db.add(row)
    else:
        row.normal_hours_per_week = checked_weekly
        row.internal_cost_rate = checked_cost
        row.overtime_50_rate = checked_ot50
        row.overtime_100_rate = checked_ot100
        row.hourly_wage_rate = checked_wage
        row.flexitime_opening_hours = checked_flex
        row.updated_at = now
        row.updated_by_user_id = user.id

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


# --- Live clock-in / clock-out (Stempling) -------------------------------------------


async def get_active_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int | None = None,
) -> ActiveClockIn | None:
    """Return the active clock-in for ``employee_id`` (if given) or ``user`` in ``company``."""
    query = (
        select(ActiveClockIn)
        .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
        .where(ActiveClockIn.company_id == company.id)
    )
    if employee_id is not None:
        await lonn_service.get_employee(db, company, employee_id)
        query = query.where(ActiveClockIn.employee_id == employee_id)
    else:
        query = query.where(
            ActiveClockIn.employee_id.is_(None),
            ActiveClockIn.user_id == user.id,
        )
    row: ActiveClockIn | None = await db.scalar(
        query.order_by(ActiveClockIn.started_at.desc(), ActiveClockIn.id.desc())
    )
    return row


async def start_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    project_id: int,
    activity: str,
    description: str = "",
    billable: bool = True,
    employee_id: int | None = None,
    entry_kind: str = TimeEntryKind.NORMAL.value,
    started_at: datetime | None = None,
) -> ActiveClockIn:
    """Start a live clock-in (stempling) on an active project."""
    project = await timer_service.get_project(db, company=company, project_id=project_id)
    if not project.active:
        raise ProjectInactiveError(
            f"prosjektet «{project.name}» er deaktivert. Aktiver det igjen før du stempler inn"
        )

    if employee_id is not None:
        await lonn_service.get_employee(db, company, employee_id)

    checked_kind = timer_service._validate_entry_kind(entry_kind)
    cleaned_activity = activity.strip()
    if not cleaned_activity:
        raise InvalidTimerDataError("aktivitet må fylles ut")
    if len(cleaned_activity) > 80:
        raise InvalidTimerDataError("aktivitet kan ha høyst 80 tegn")
    cleaned_desc = description.strip()
    if len(cleaned_desc) > 500:
        raise InvalidTimerDataError("beskrivelsen kan ha høyst 500 tegn")

    existing = await get_active_clock(db, company=company, user=user, employee_id=employee_id)
    if existing is not None:
        raise ActiveClockExistsError(
            "det pågår allerede en aktiv stempling. Stopp den før du starter en ny"
        )

    clock = ActiveClockIn(
        company_id=company.id,
        user_id=user.id,
        employee_id=employee_id,
        project_id=project.id,
        activity=cleaned_activity,
        description=cleaned_desc,
        billable=billable,
        entry_kind=checked_kind,
        started_at=as_utc(started_at) if started_at is not None else utc_now(),
    )
    db.add(clock)
    await db.flush()
    loaded = await db.scalar(
        select(ActiveClockIn)
        .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
        .where(ActiveClockIn.id == clock.id, ActiveClockIn.company_id == company.id)
    )
    assert loaded is not None  # noqa: S101 - just flushed
    return loaded


def clock_elapsed_seconds(clock: ActiveClockIn, *, now: datetime | None = None) -> int:
    """Compute active (non-paused) elapsed seconds for a live stopwatch."""
    ref = as_utc(now) if now is not None else utc_now()
    start = as_utc(clock.started_at)
    gross = max(0, int((ref - start).total_seconds()))
    paused = max(0, int(clock.paused_seconds or 0))
    if clock.paused_at is not None:
        paused += max(0, int((ref - as_utc(clock.paused_at)).total_seconds()))
    return max(0, gross - paused)


async def pause_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    clock_id: int | None = None,
    employee_id: int | None = None,
    own_only: bool = False,
) -> ActiveClockIn:
    """Pause a running live stopwatch without losing accumulated time."""
    if clock_id is not None:
        clock = await db.scalar(
            select(ActiveClockIn)
            .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
            .where(ActiveClockIn.id == clock_id, ActiveClockIn.company_id == company.id)
            .with_for_update()
        )
        if clock is not None and own_only:
            is_own = (employee_id is not None and clock.employee_id == employee_id) or (
                clock.employee_id is None and clock.user_id == user.id
            )
            if not is_own:
                clock = None
    else:
        clock = await get_active_clock(db, company=company, user=user, employee_id=employee_id)
        if clock is not None:
            clock = await db.scalar(
                select(ActiveClockIn)
                .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
                .where(ActiveClockIn.id == clock.id, ActiveClockIn.company_id == company.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
    if clock is None:
        raise ActiveClockNotFoundError("finner ikke noen aktiv stempling å sette på pause")
    if clock.paused_at is not None:
        raise InvalidTimerDataError("stemplingen er allerede satt på pause")
    clock.paused_at = utc_now()
    await db.flush()
    return clock


async def resume_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    clock_id: int | None = None,
    employee_id: int | None = None,
    own_only: bool = False,
) -> ActiveClockIn:
    """Resume a paused live stopwatch and accumulate its paused duration."""
    if clock_id is not None:
        clock = await db.scalar(
            select(ActiveClockIn)
            .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
            .where(ActiveClockIn.id == clock_id, ActiveClockIn.company_id == company.id)
            .with_for_update()
        )
        if clock is not None and own_only:
            is_own = (employee_id is not None and clock.employee_id == employee_id) or (
                clock.employee_id is None and clock.user_id == user.id
            )
            if not is_own:
                clock = None
    else:
        clock = await get_active_clock(db, company=company, user=user, employee_id=employee_id)
        if clock is not None:
            clock = await db.scalar(
                select(ActiveClockIn)
                .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
                .where(ActiveClockIn.id == clock.id, ActiveClockIn.company_id == company.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
    if clock is None:
        raise ActiveClockNotFoundError("finner ikke noen aktiv stempling å gjenoppta")
    if clock.paused_at is None:
        raise InvalidTimerDataError("stemplingen er ikke satt på pause")
    now = utc_now()
    delta = max(0, int((now - as_utc(clock.paused_at)).total_seconds()))
    clock.paused_seconds = int(clock.paused_seconds or 0) + delta
    clock.paused_at = None
    await db.flush()
    return clock


async def stop_clock(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    clock_id: int | None = None,
    employee_id: int | None = None,
    break_minutes: int = 0,
    ended_at: datetime | None = None,
    activity: str | None = None,
    description: str | None = None,
    billable: bool | None = None,
    entry_kind: str | None = None,
    hourly_rate: Decimal | None = None,
    own_only: bool = False,
) -> TimeEntry:
    """Stop an active clock-in and persist a rounded ``Decimal`` :class:`TimeEntry`."""
    if clock_id is not None:
        clock = await db.scalar(
            select(ActiveClockIn)
            .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
            .where(ActiveClockIn.id == clock_id, ActiveClockIn.company_id == company.id)
            .with_for_update()
        )
        if clock is not None and own_only:
            is_own = (employee_id is not None and clock.employee_id == employee_id) or (
                clock.employee_id is None and clock.user_id == user.id
            )
            if not is_own:
                clock = None
    else:
        clock = await get_active_clock(db, company=company, user=user, employee_id=employee_id)
        if clock is not None:
            clock = await db.scalar(
                select(ActiveClockIn)
                .options(selectinload(ActiveClockIn.project), selectinload(ActiveClockIn.employee))
                .where(ActiveClockIn.id == clock.id, ActiveClockIn.company_id == company.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )

    if clock is None:
        raise ActiveClockNotFoundError("finner ikke noen aktiv stempling å stoppe")

    checked_break = timer_service._validate_break_minutes(break_minutes)
    start_utc = as_utc(clock.started_at)
    stop_utc = as_utc(ended_at) if ended_at is not None else utc_now()
    if stop_utc < start_utc:
        raise InvalidTimerDataError("sluttidspunkt kan ikke være før starttidspunkt")

    total_paused_seconds = Decimal(max(0, int(clock.paused_seconds or 0)))
    if clock.paused_at is not None:
        paused_since = as_utc(clock.paused_at)
        if stop_utc > paused_since:
            total_paused_seconds += Decimal(str((stop_utc - paused_since).total_seconds()))

    elapsed_seconds = Decimal(str((stop_utc - start_utc).total_seconds())) - total_paused_seconds
    net_seconds = elapsed_seconds - (Decimal(checked_break) * Decimal("60"))
    if net_seconds <= ZERO:
        raise InvalidTimerDataError(
            "pausen kan ikke være lengre enn eller lik den stemplede arbeidstiden"
        )

    computed_hours = (net_seconds / _SECONDS_PER_HOUR).quantize(
        _TWO_DECIMALS, rounding=ROUND_HALF_UP
    )
    if computed_hours == ZERO:
        # Sub-18-second live click still records minimum 0.01 h instead of failing hours > 0.
        computed_hours = Decimal("0.01")
    if computed_hours > timer_service.MAX_HOURS_PER_ENTRY:
        raise InvalidTimerDataError(
            "stemplet tid overstiger 24 timer. Korriger sluttidspunkt eller pause"
        )

    worked_on = start_utc.astimezone(_OSLO_TZ).date()
    resolved_activity = activity if activity is not None else clock.activity
    resolved_desc = description if description is not None else clock.description
    resolved_billable = billable if billable is not None else clock.billable
    resolved_kind = entry_kind if entry_kind is not None else clock.entry_kind
    effective_break = checked_break + int(total_paused_seconds // Decimal("60"))
    if effective_break > 1440:
        effective_break = 1440

    entry = await timer_service.create_time_entry(
        db,
        company=company,
        user=user,
        project_id=clock.project_id,
        worked_on=worked_on,
        hours=computed_hours,
        hourly_rate=hourly_rate,
        billable=resolved_billable,
        activity=resolved_activity,
        description=resolved_desc,
        employee_id=clock.employee_id,
        started_at=start_utc,
        ended_at=stop_utc,
        break_minutes=effective_break,
        entry_kind=resolved_kind,
    )
    await db.delete(clock)
    await db.flush()
    return entry


# --- Timesheet periods helpers -------------------------------------------------------


async def _enrich_periods(
    db: AsyncSession, company: Company, periods: Sequence[TimesheetPeriod]
) -> list[TimesheetPeriodOverview]:
    if not periods:
        return []
    user_ids = [
        uid
        for p in periods
        for uid in (p.user_id, p.submitted_by_user_id, p.approved_by_user_id)
        if uid is not None
    ]
    user_names = await timer_service.resolve_user_names(db, user_ids)

    min_start = min(p.period_start for p in periods)
    max_end = max(p.period_end for p in periods)
    emp_ids = sorted({p.employee_id for p in periods if p.employee_id is not None})
    contractor_uids = sorted(
        {p.user_id for p in periods if p.employee_id is None and p.user_id is not None}
    )

    entries_by_emp: dict[int, list[TimeEntry]] = defaultdict(list)
    if emp_ids:
        emp_entries = list(
            await db.scalars(
                select(TimeEntry).where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id.in_(emp_ids),
                    TimeEntry.worked_on >= min_start,
                    TimeEntry.worked_on <= max_end,
                )
            )
        )
        for entry in emp_entries:
            if entry.employee_id is not None:
                entries_by_emp[entry.employee_id].append(entry)

    entries_by_user: dict[int, list[TimeEntry]] = defaultdict(list)
    if contractor_uids:
        user_entries = list(
            await db.scalars(
                select(TimeEntry).where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id.is_(None),
                    TimeEntry.user_id.in_(contractor_uids),
                    TimeEntry.worked_on >= min_start,
                    TimeEntry.worked_on <= max_end,
                )
            )
        )
        for entry in user_entries:
            if entry.user_id is not None:
                entries_by_user[entry.user_id].append(entry)

    result: list[TimesheetPeriodOverview] = []
    for period in periods:
        if period.employee_id is not None:
            pool = entries_by_emp.get(period.employee_id, ())
            display_name = (
                period.employee.full_name
                if period.employee is not None
                else (
                    user_names.get(period.user_id, f"Ansatt #{period.employee_id}")
                    if period.user_id is not None
                    else f"Ansatt #{period.employee_id}"
                )
            )
        else:
            pool = entries_by_user.get(period.user_id, ()) if period.user_id is not None else ()
            display_name = (
                user_names.get(period.user_id, "Bruker")
                if period.user_id is not None
                else "Slettet bruker"
            )
        matching = [e for e in pool if period.period_start <= e.worked_on <= period.period_end]
        result.append(
            TimesheetPeriodOverview(
                period=period,
                employee_name=display_name,
                submitted_by_name=(
                    user_names.get(period.submitted_by_user_id)
                    if period.submitted_by_user_id is not None
                    else None
                ),
                approved_by_name=(
                    user_names.get(period.approved_by_user_id)
                    if period.approved_by_user_id is not None
                    else None
                ),
                hours=_summarize_entries(matching),
            )
        )
    return result


async def get_timesheet_period(
    db: AsyncSession, *, company: Company, period_id: int
) -> TimesheetPeriod:
    """Load one timesheet period strictly scoped to ``company``; 404 otherwise."""
    period = await db.scalar(
        select(TimesheetPeriod)
        .options(selectinload(TimesheetPeriod.employee).selectinload(Employee.employments))
        .where(TimesheetPeriod.id == period_id, TimesheetPeriod.company_id == company.id)
    )
    if period is None:
        raise TimesheetPeriodNotFoundError("finner ikke timelisteperioden")
    return period


# --- Weekly «Min uke» grid & flexitime balance ---------------------------------------


async def get_weekly_timesheet(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int | None = None,
    week_date: date | None = None,
) -> WeeklyTimesheetView:
    """Build Monday-Sunday weekly timesheet summary with overtime and running flexitime."""
    ref_date = week_date if week_date is not None else utc_now().astimezone(_OSLO_TZ).date()
    week_start = ref_date - timedelta(days=ref_date.weekday())
    week_end = week_start + timedelta(days=6)
    iso_year, iso_week, _ = week_start.isocalendar()

    employee_name: str | None = None
    normal_hours_per_week = _DEFAULT_WEEKLY_HOURS
    flexitime_opening = ZERO

    if employee_id is not None:
        settings_view = await get_employee_time_settings(
            db, company=company, employee_id=employee_id
        )
        employee_name = settings_view.employee_name
        normal_hours_per_week = settings_view.normal_hours_per_week
        flexitime_opening = settings_view.flexitime_opening_hours

        history_entries = list(
            await db.scalars(
                select(TimeEntry)
                .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.employee_id == employee_id,
                    TimeEntry.worked_on <= week_end,
                )
                .order_by(TimeEntry.worked_on.asc(), TimeEntry.id.asc())
            )
        )
    else:
        history_entries = list(
            await db.scalars(
                select(TimeEntry)
                .options(selectinload(TimeEntry.project), selectinload(TimeEntry.employee))
                .where(
                    TimeEntry.company_id == company.id,
                    TimeEntry.user_id == user.id,
                    TimeEntry.employee_id.is_(None),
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

    # Cache Norwegian public holidays per year so flexitime matches self_service.py.
    from myntos.core.holidays import norwegian_public_holidays

    holiday_cache: dict[int, set[date]] = {}

    def _expected_for_day(d: date) -> Decimal:
        if d.weekday() >= 5:
            return ZERO
        holidays = holiday_cache.get(d.year)
        if holidays is None:
            holidays = set(norwegian_public_holidays(d.year))
            holiday_cache[d.year] = holidays
        return ZERO if d in holidays else expected_per_workday

    # Running cumulative flexitime balance through week_end.
    running_flex = flexitime_opening
    for day_date, day_entries in sorted(by_date.items()):
        breakdown = _summarize_entries(day_entries)
        expected_d = _expected_for_day(day_date)
        running_flex += _day_flex_delta(
            normal_hours=breakdown.normal_hours,
            avspasering_hours=breakdown.avspasering_hours,
            expected_hours=expected_d,
        )

    days: list[WeeklyDaySummary] = []
    week_entries: list[TimeEntry] = []
    week_flex_delta = ZERO
    for offset in range(7):
        current = week_start + timedelta(days=offset)
        day_entries = by_date.get(current, [])
        week_entries.extend(day_entries)
        breakdown = _summarize_entries(day_entries)
        expected_d = _expected_for_day(current)
        day_flex = _day_flex_delta(
            normal_hours=breakdown.normal_hours,
            avspasering_hours=breakdown.avspasering_hours,
            expected_hours=expected_d,
        )
        week_flex_delta += day_flex
        days.append(
            WeeklyDaySummary(
                worked_on=current,
                weekday_index=offset,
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

    week_totals = _summarize_entries(week_entries)
    period_overview: TimesheetPeriodOverview | None = None
    if employee_id is not None:
        overlapping = await db.scalar(
            select(TimesheetPeriod)
            .options(selectinload(TimesheetPeriod.employee))
            .where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id == employee_id,
                TimesheetPeriod.period_start <= week_end,
                TimesheetPeriod.period_end >= week_start,
            )
            .order_by(TimesheetPeriod.period_start.desc(), TimesheetPeriod.id.desc())
        )
        if overlapping is not None:
            period_overview = (await _enrich_periods(db, company, [overlapping]))[0]

    return WeeklyTimesheetView(
        company_id=company.id,
        employee_id=employee_id,
        employee_name=employee_name,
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
        period=period_overview,
        days=tuple(days),
    )


# --- Timesheet Period Workflow: List, Submit, Approve, Reject ------------------------


async def list_timesheet_periods(
    db: AsyncSession,
    *,
    company: Company,
    employee_id: int | None = None,
    status_filter: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[TimesheetPeriodOverview]:
    """List company timesheet periods, newest period first."""
    query = (
        select(TimesheetPeriod)
        .options(selectinload(TimesheetPeriod.employee))
        .where(TimesheetPeriod.company_id == company.id)
    )
    if employee_id is not None:
        await lonn_service.get_employee(db, company, employee_id)
        query = query.where(TimesheetPeriod.employee_id == employee_id)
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
    return await _enrich_periods(db, company, periods)


async def submit_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    employee_id: int,
    period_start: date,
    period_end: date,
) -> TimesheetPeriodOverview:
    """Submit an employee's timesheet period for manager approval."""
    employee = await lonn_service.get_employee(db, company, employee_id)
    if period_end < period_start:
        raise InvalidTimerDataError("sluttdato kan ikke være før startdato")
    if (period_end - period_start).days > _MAX_PERIOD_DAYS:
        raise InvalidTimerDataError(
            f"en timelisteperiode kan dekke høyst {_MAX_PERIOD_DAYS} dager om gangen"
        )

    overlapping = list(
        await db.scalars(
            select(TimesheetPeriod)
            .options(selectinload(TimesheetPeriod.employee))
            .where(
                TimesheetPeriod.company_id == company.id,
                TimesheetPeriod.employee_id == employee.id,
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
                "det finnes allerede en overlappende timelisteperiode for denne ansatte "
                f"({existing.period_start.isoformat()} - {existing.period_end.isoformat()})"
            )

    entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                TimeEntry.employee_id == employee.id,
                TimeEntry.worked_on >= period_start,
                TimeEntry.worked_on <= period_end,
            )
        )
    )
    if not entries:
        raise InvalidTimerDataError(
            "det finnes ingen timeregistreringer for den ansatte i valgt periode"
        )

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
            employee_id=employee.id,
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

    loaded = await get_timesheet_period(db, company=company, period_id=period.id)
    return (await _enrich_periods(db, company, [loaded]))[0]


async def approve_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_id: int,
) -> TimesheetPeriodOverview:
    """Approve a submitted timesheet period and lock its entries against edits/deletes."""
    await db.execute(
        select(TimesheetPeriod.id)
        .where(TimesheetPeriod.id == period_id, TimesheetPeriod.company_id == company.id)
        .with_for_update()
    )
    period = await get_timesheet_period(db, company=company, period_id=period_id)
    if period.status != TimesheetStatus.INNSENDT.value:
        raise TimesheetStateError(
            f"bare innsendte timelister kan godkjennes (nåværende status: «{period.status}»)"
        )

    # Link any entries in the date window that were added prior to approval.
    if period.employee_id is not None:
        entry_filter = TimeEntry.employee_id == period.employee_id
    elif period.user_id is not None:
        entry_filter = (TimeEntry.employee_id.is_(None)) & (TimeEntry.user_id == period.user_id)
    else:
        entry_filter = TimeEntry.timesheet_period_id == period.id

    entries = list(
        await db.scalars(
            select(TimeEntry).where(
                TimeEntry.company_id == company.id,
                entry_filter,
                TimeEntry.worked_on >= period.period_start,
                TimeEntry.worked_on <= period.period_end,
                TimeEntry.payroll_run_id.is_(None),
            )
        )
    )
    if not entries:
        raise InvalidTimerDataError(
            "timelisteperioden inneholder ingen timeregistreringer å godkjenne"
        )
    for entry in entries:
        entry.timesheet_period_id = period.id

    period.status = TimesheetStatus.GODKJENT.value
    period.approved_at = utc_now()
    period.approved_by_user_id = user.id
    period.rejection_reason = None
    await db.flush()

    loaded = await get_timesheet_period(db, company=company, period_id=period.id)
    return (await _enrich_periods(db, company, [loaded]))[0]


async def reject_timesheet_period(
    db: AsyncSession,
    *,
    company: Company,
    user: User,
    period_id: int,
    reason: str,
) -> TimesheetPeriodOverview:
    """Reject a submitted or approved (not yet transferred) timesheet with a written reason."""
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 3:
        raise InvalidTimerDataError(
            "avvisning av timeliste krever en skriftlig begrunnelse (minst 3 tegn)"
        )
    if len(cleaned_reason) > 1000:
        raise InvalidTimerDataError("begrunnelsen kan ha høyst 1000 tegn")

    await db.execute(
        select(TimesheetPeriod.id)
        .where(TimesheetPeriod.id == period_id, TimesheetPeriod.company_id == company.id)
        .with_for_update()
    )
    period = await get_timesheet_period(db, company=company, period_id=period_id)
    if period.status == TimesheetStatus.OVERFORT_LONN.value or period.payroll_run_id is not None:
        raise TimesheetAlreadyTransferredError(
            "timelisten er allerede overført til en lønnskjøring og kan ikke avvises"
        )
    if period.status not in (TimesheetStatus.INNSENDT.value, TimesheetStatus.GODKJENT.value):
        raise TimesheetStateError(f"timelisten i status «{period.status}» kan ikke avvises")

    period.status = TimesheetStatus.AVVIST.value
    period.rejection_reason = cleaned_reason
    period.approved_at = None
    period.approved_by_user_id = None
    await db.flush()
    logger.info(
        "Timesheet period %s rejected in company %s by user %s",
        period.id,
        company.id,
        user.id,
    )

    loaded = await get_timesheet_period(db, company=company, period_id=period.id)
    return (await _enrich_periods(db, company, [loaded]))[0]


# --- 1-click Transfer Approved Timesheet -> Draft PayrollRun -------------------------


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

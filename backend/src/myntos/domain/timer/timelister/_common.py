"""Shared constants, dataclasses, and hour/flexitime calculations for timelister."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from myntos.domain.ledger.posting import quantize_money as _q2
from myntos.domain.lonn.models import Employee
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.errors import InvalidTimerDataError
from myntos.domain.timer.models import TimeEntry, TimeEntryKind, TimesheetPeriod

logger = logging.getLogger("myntos.domain.timer.timelister")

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

"""Employee timesheets (timelister), live clock-in/out (stempling), flexitime & payroll transfer.

Every lookup is strictly scoped to ``company.id`` (docs/company-isolation.md),
every hour, rate, and balance uses exact ``Decimal``, and transferring approved
hours into a draft ``/lonn/`` payroll run stamps ``payroll_run_id`` atomically
so hours can never be transferred twice.
"""

from __future__ import annotations

from ._common import (
    _OSLO_TZ,
    ZERO,
    EmployeeTimeSettingsView,
    TimesheetHoursBreakdown,
    TimesheetPayrollTransferResult,
    TimesheetPeriodOverview,
    TransferredVariableLineSummary,
    WeeklyDaySummary,
    WeeklyTimesheetView,
    _day_flex_delta_seconds,
    _default_weekly_hours_for_employee,
    _summarize_entries,
    logger,
)
from .clock import (
    clock_elapsed_seconds,
    get_active_clock,
    pause_clock,
    resume_clock,
    start_clock,
    stop_clock,
)
from .payroll_transfer import transfer_timesheet_to_payroll
from .periods import (
    _enrich_periods,
    approve_timesheet_period,
    get_timesheet_period,
    get_weekly_timesheet,
    list_timesheet_periods,
    reject_timesheet_period,
    submit_timesheet_period,
)
from .settings import (
    get_employee_time_settings,
    upsert_employee_time_settings,
)

__all__ = [
    "ZERO",
    "_OSLO_TZ",
    "EmployeeTimeSettingsView",
    "TimesheetHoursBreakdown",
    "TimesheetPayrollTransferResult",
    "TimesheetPeriodOverview",
    "TransferredVariableLineSummary",
    "WeeklyDaySummary",
    "WeeklyTimesheetView",
    "_day_flex_delta_seconds",
    "_default_weekly_hours_for_employee",
    "_enrich_periods",
    "_summarize_entries",
    "approve_timesheet_period",
    "clock_elapsed_seconds",
    "get_active_clock",
    "get_employee_time_settings",
    "get_timesheet_period",
    "get_weekly_timesheet",
    "list_timesheet_periods",
    "logger",
    "pause_clock",
    "reject_timesheet_period",
    "resume_clock",
    "start_clock",
    "stop_clock",
    "submit_timesheet_period",
    "transfer_timesheet_to_payroll",
    "upsert_employee_time_settings",
]

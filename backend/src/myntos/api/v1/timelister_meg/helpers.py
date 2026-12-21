"""Response serializers for self-scoped timelister endpoints (zero financial fields)."""

from __future__ import annotations

from myntos.core.clock import as_utc
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.duration import format_duration, seconds_to_exact_minutes
from myntos.domain.timer.models import ActiveClockIn, TimeEntry

from .schemas import (
    SelfActiveClockResponse,
    SelfTimeEntryResponse,
    SelfTimesheetHoursBreakdownResponse,
    SelfTimesheetPeriodResponse,
)


def _self_entry(entry: TimeEntry) -> SelfTimeEntryResponse:
    is_locked = bool(entry.invoiced_document_id is not None or entry.payroll_run_id is not None)
    return SelfTimeEntryResponse(
        id=entry.id,
        company_id=entry.company_id,
        project_id=entry.project_id,
        project_code=entry.project.code,
        project_name=entry.project.name,
        worked_on=entry.worked_on,
        started_at=as_utc(entry.started_at) if entry.started_at is not None else None,
        ended_at=as_utc(entry.ended_at) if entry.ended_at is not None else None,
        break_minutes=entry.break_minutes,
        hours=entry.hours,
        duration_seconds=entry.duration_seconds,
        duration_minutes=seconds_to_exact_minutes(entry.duration_seconds),
        duration_display=format_duration(entry.duration_seconds),
        billable=entry.billable,
        entry_kind=entry.entry_kind,
        activity=entry.activity,
        description=entry.description,
        locked=is_locked,
        timesheet_period_id=entry.timesheet_period_id,
        created_at=as_utc(entry.created_at),
    )


def _self_clock(clock: ActiveClockIn) -> SelfActiveClockResponse:
    return SelfActiveClockResponse(
        id=clock.id,
        company_id=clock.company_id,
        project_id=clock.project_id,
        project_code=clock.project.code,
        project_name=clock.project.name,
        activity=clock.activity,
        description=clock.description,
        billable=clock.billable,
        entry_kind=clock.entry_kind,
        started_at=as_utc(clock.started_at),
        paused_at=as_utc(clock.paused_at) if clock.paused_at is not None else None,
        paused_seconds=int(clock.paused_seconds or 0),
        elapsed_seconds=timelister_service.clock_elapsed_seconds(clock),
        is_paused=clock.paused_at is not None,
    )


def _self_period(
    overview: timelister_service.TimesheetPeriodOverview,
) -> SelfTimesheetPeriodResponse:
    p = overview.period
    return SelfTimesheetPeriodResponse(
        id=p.id,
        company_id=p.company_id,
        period_start=p.period_start,
        period_end=p.period_end,
        status=p.status,
        submitted_at=as_utc(p.submitted_at) if p.submitted_at is not None else None,
        approved_at=as_utc(p.approved_at) if p.approved_at is not None else None,
        rejection_reason=p.rejection_reason,
        created_at=as_utc(p.created_at),
        hours=SelfTimesheetHoursBreakdownResponse(
            total_worked_hours=overview.hours.total_worked_hours,
            normal_hours=overview.hours.normal_hours,
            overtime_50_hours=overview.hours.overtime_50_hours,
            overtime_100_hours=overview.hours.overtime_100_hours,
            evening_weekend_hours=overview.hours.evening_weekend_hours,
            avspasering_hours=overview.hours.avspasering_hours,
            entry_count=overview.hours.entry_count,
            total_worked_duration_seconds=overview.hours.total_worked_duration_seconds,
            total_worked_duration_display=format_duration(
                overview.hours.total_worked_duration_seconds
            ),
        ),
    )

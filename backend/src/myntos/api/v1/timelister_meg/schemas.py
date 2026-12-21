"""Strictly non-financial Pydantic schemas for ``timelister.myntos.no``."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from myntos.domain.timer.models import TimeEntryKind

EntryKindLiteral = Literal["normal", "overtid_50", "overtid_100", "kveld_helg", "avspasering"]


class SelfActivityPresetResponse(BaseModel):
    id: int
    project_id: int | None
    name: str
    default_billable: bool
    sort_order: int


class SelfProjectResponse(BaseModel):
    """Project visible to a time-logger: identity & activity presets only, zero pricing."""

    id: int
    company_id: int
    code: str
    name: str
    active: bool
    activities: list[SelfActivityPresetResponse]


class SelfTimeEntryResponse(BaseModel):
    """One of the caller's own time entries: zero hourly rate, NOK amount, or invoice refs."""

    id: int
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    worked_on: date
    started_at: datetime | None
    ended_at: datetime | None
    break_minutes: int
    hours: Decimal
    duration_seconds: int
    duration_minutes: int | None
    duration_display: str
    billable: bool
    entry_kind: str
    activity: str
    description: str
    locked: bool
    timesheet_period_id: int | None
    created_at: datetime


class SelfActiveClockResponse(BaseModel):
    id: int
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    activity: str
    description: str
    billable: bool
    entry_kind: str
    started_at: datetime
    paused_at: datetime | None
    paused_seconds: int
    elapsed_seconds: int
    is_paused: bool


class SelfActiveClockStatusResponse(BaseModel):
    company_id: int
    clock: SelfActiveClockResponse | None


class SelfTimesheetHoursBreakdownResponse(BaseModel):
    total_worked_hours: Decimal
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    entry_count: int
    total_worked_duration_seconds: int = 0
    total_worked_duration_display: str = "0 t 00 min"


class SelfTimesheetPeriodResponse(BaseModel):
    id: int
    company_id: int
    period_start: date
    period_end: date
    status: str
    submitted_at: datetime | None
    approved_at: datetime | None
    rejection_reason: str | None
    created_at: datetime
    hours: SelfTimesheetHoursBreakdownResponse


class SelfWeeklyDayResponse(BaseModel):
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
    total_worked_duration_seconds: int = 0
    total_worked_duration_display: str = "0 t 00 min"
    flex_delta_hours: Decimal
    entries: list[SelfTimeEntryResponse]


class SelfWeeklyTimesheetResponse(BaseModel):
    company_id: int
    display_name: str
    has_employee_profile: bool
    iso_year: int
    iso_week: int
    week_start: date
    week_end: date
    normal_hours_per_week: Decimal
    total_worked_hours: Decimal
    total_worked_duration_seconds: int = 0
    total_worked_duration_display: str = "0 t 00 min"
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    delta_vs_normal_hours: Decimal
    week_flex_delta_hours: Decimal
    flexitime_opening_hours: Decimal
    flexitime_balance_hours: Decimal
    warnings: list[str]
    period: SelfTimesheetPeriodResponse | None
    days: list[SelfWeeklyDayResponse]


class SelfProjectSummaryResponse(BaseModel):
    project_id: int
    project_code: str
    project_name: str
    total_hours: Decimal
    billable_hours: Decimal
    non_billable_hours: Decimal
    entry_count: int
    total_duration_seconds: int = 0
    total_duration_display: str = "0 t 00 min"
    billable_duration_seconds: int = 0


class SelfSummaryResponse(BaseModel):
    company_id: int
    date_from: date
    date_to: date
    total_worked_hours: Decimal
    total_worked_duration_seconds: int = 0
    total_worked_duration_display: str = "0 t 00 min"
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    billable_hours: Decimal
    billable_duration_seconds: int = 0
    entry_count: int
    by_project: list[SelfProjectSummaryResponse]


class CreateSelfTimeEntryRequest(BaseModel):
    project_id: int
    worked_on: date
    hours: Decimal | None = Field(default=None, gt=0, le=24)
    duration: str | None = Field(default=None, max_length=16)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)
    billable: bool = True
    activity: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    break_minutes: int = Field(default=0, ge=0, le=1440)
    entry_kind: EntryKindLiteral = TimeEntryKind.NORMAL.value


class UpdateSelfTimeEntryRequest(BaseModel):
    worked_on: date | None = None
    hours: Decimal | None = Field(default=None, gt=0, le=24)
    duration: str | None = Field(default=None, max_length=16)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)
    billable: bool | None = None
    activity: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    break_minutes: int | None = Field(default=None, ge=0, le=1440)
    entry_kind: EntryKindLiteral | None = None


class StartSelfClockRequest(BaseModel):
    project_id: int
    activity: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    billable: bool = True
    entry_kind: EntryKindLiteral = TimeEntryKind.NORMAL.value
    started_at: datetime | None = None


class StopSelfClockRequest(BaseModel):
    break_minutes: int = Field(default=0, ge=0, le=1440)
    ended_at: datetime | None = None
    activity: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    billable: bool | None = None
    entry_kind: EntryKindLiteral | None = None


class CopyPreviousWeekRequest(BaseModel):
    target_date: date


class CopyPreviousWeekResponse(BaseModel):
    company_id: int
    copied_count: int
    entries: list[SelfTimeEntryResponse]


class SubmitSelfTimesheetPeriodRequest(BaseModel):
    period_start: date
    period_end: date

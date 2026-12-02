"""Self-scoped Timelister endpoints for ``timelister.myntos.no``.

Every route here serves strictly the signed-in user's own time entries, active
stopwatch (with pause/resume), weekly timesheet grid (with Norwegian public
holidays and arbeidsmiljøloven § 10-4/10-7 reminders), own timesheet periods
(both payroll-linked employees and contractors without a payroll row), and
strictly non-financial project lists.

Security invariant: ZERO financial or accounting figures ever leave these
endpoints — no hourly billing rates, no NOK totals, no internal cost rates, no
invoice IDs, no payroll run IDs, and no colleagues' entries. Open to the
zero-books ``ansatt`` role (and their own AI agents when allowed) as well as
accounting roles.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.timer import self_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.models import ActiveClockIn, TimeEntry, TimeEntryKind

router = APIRouter(tags=["timelister-meg"])

EntryKindLiteral = Literal["normal", "overtid_50", "overtid_100", "kveld_helg", "avspasering"]


# --- Strictly non-financial schemas --------------------------------------------------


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
    """One of the caller's own time entries — zero hourly rate, NOK amount, or invoice refs."""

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


class SelfSummaryResponse(BaseModel):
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
    by_project: list[SelfProjectSummaryResponse]


class CreateSelfTimeEntryRequest(BaseModel):
    project_id: int
    worked_on: date
    hours: Decimal | None = Field(default=None, gt=0, le=24)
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


# --- Serializers ---------------------------------------------------------------------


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
        ),
    )


# --- Routes --------------------------------------------------------------------------


@router.get(
    "/companies/{company_id}/timelister/meg/prosjekter",
    summary="List active projects allowed for the signed-in user",
    openapi_extra=KEY_READ,
)
async def list_my_projects(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> list[SelfProjectResponse]:
    """List active projects the signed-in person is allowed to log hours against.

    Returns strictly non-financial fields (``id``, ``code``, ``name``,
    ``active``, and reusable ``activities`` presets) — never hourly billing
    rates, fixed-price contract totals, NOK budgets, or customer billing sums.
    Projects with ``restrict_members=true`` are returned only when the caller is
    explicitly assigned (or is an admin/owner). Requires ``time:self:read``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_READ)
    items = await self_service.list_allowed_projects(
        db, company=context.company, user=user, role=context.membership.role
    )
    return [
        SelfProjectResponse(
            id=p.id,
            company_id=context.company.id,
            code=p.code,
            name=p.name,
            active=p.active,
            activities=[
                SelfActivityPresetResponse(
                    id=a.id,
                    project_id=a.project_id,
                    name=a.name,
                    default_billable=a.default_billable,
                    sort_order=a.sort_order,
                )
                for a in p.activities
            ],
        )
        for p in items
    ]


@router.get(
    "/companies/{company_id}/timelister/meg/uke",
    summary="Get own weekly timesheet grid, holidays, flexitime & aml warnings",
    openapi_extra=KEY_READ,
)
async def get_my_week(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    dato: Annotated[date | None, Query()] = None,
) -> SelfWeeklyTimesheetResponse:
    """Return the signed-in person's own Monday-Sunday timesheet grid (Min uke).

    Includes Norwegian public holiday markers, cumulative flexitime balance,
    advisory arbeidsmiljøloven § 10-4 daily/weekly hours warnings, and the
    current week's timesheet period status. Strictly scoped to the caller's own
    entries with zero hourly rates, NOK amounts, or invoice references. Requires
    ``time:self:read``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_READ)
    weekly = await self_service.get_self_weekly_timesheet(
        db, company=context.company, user=user, week_date=dato
    )
    locked_period = weekly.period is not None and weekly.period.period.status in (
        "godkjent",
        "overfort_lonn",
    )
    return SelfWeeklyTimesheetResponse(
        company_id=weekly.company_id,
        display_name=weekly.display_name,
        has_employee_profile=weekly.employee_id is not None,
        iso_year=weekly.iso_year,
        iso_week=weekly.iso_week,
        week_start=weekly.week_start,
        week_end=weekly.week_end,
        normal_hours_per_week=weekly.normal_hours_per_week,
        total_worked_hours=weekly.total_worked_hours,
        normal_hours=weekly.normal_hours,
        overtime_50_hours=weekly.overtime_50_hours,
        overtime_100_hours=weekly.overtime_100_hours,
        evening_weekend_hours=weekly.evening_weekend_hours,
        avspasering_hours=weekly.avspasering_hours,
        delta_vs_normal_hours=weekly.delta_vs_normal_hours,
        week_flex_delta_hours=weekly.week_flex_delta_hours,
        flexitime_opening_hours=weekly.flexitime_opening_hours,
        flexitime_balance_hours=weekly.flexitime_balance_hours,
        warnings=list(weekly.warnings),
        period=_self_period(weekly.period) if weekly.period is not None else None,
        days=[
            SelfWeeklyDayResponse(
                worked_on=d.worked_on,
                weekday_index=d.weekday_index,
                is_public_holiday=d.is_public_holiday,
                holiday_name=d.holiday_name,
                expected_hours=d.expected_hours,
                normal_hours=d.normal_hours,
                overtime_50_hours=d.overtime_50_hours,
                overtime_100_hours=d.overtime_100_hours,
                evening_weekend_hours=d.evening_weekend_hours,
                avspasering_hours=d.avspasering_hours,
                total_worked_hours=d.total_worked_hours,
                flex_delta_hours=d.flex_delta_hours,
                entries=[
                    _self_entry(e).model_copy(
                        update={"locked": _self_entry(e).locked or locked_period}
                    )
                    for e in d.entries
                ],
            )
            for d in weekly.days
        ],
    )


@router.post(
    "/companies/{company_id}/timelister/meg/registreringer",
    status_code=status.HTTP_201_CREATED,
    summary="Log own hours on an allowed active project",
    openapi_extra=key_write("registrere egne timer på et prosjekt"),
)
async def create_my_time_entry(
    payload: CreateSelfTimeEntryRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SelfTimeEntryResponse:
    """Log hours for the signed-in person on an active, allowed project.

    Supply either explicit decimal ``hours`` (``0.01`` to ``24.00``) or both
    ``started_at`` and ``ended_at`` (plus optional ``break_minutes``) to compute
    exact ``Decimal`` hours server-side. Project billing rates are applied
    internally and never exposed in the response. Refusals: 404
    ``project_not_found`` (also for restricted projects not assigned to the
    caller); 409 ``project_inactive`` or ``timesheet_period_locked``; 422
    ``invalid_timer_data``. Requires ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    entry = await self_service.create_self_time_entry(
        db,
        company=context.company,
        user=user,
        role=context.membership.role,
        project_id=payload.project_id,
        worked_on=payload.worked_on,
        hours=payload.hours,
        activity=payload.activity,
        description=payload.description,
        billable=payload.billable,
        started_at=payload.started_at,
        ended_at=payload.ended_at,
        break_minutes=payload.break_minutes,
        entry_kind=payload.entry_kind,
    )
    return _self_entry(entry)


@router.patch(
    "/companies/{company_id}/timelister/meg/registreringer/{entry_id}",
    summary="Edit own unlocked, unbilled time entry",
    openapi_extra=key_write("endre egen timeregistrering"),
)
async def update_my_time_entry(
    entry_id: int,
    payload: UpdateSelfTimeEntryRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SelfTimeEntryResponse:
    """Edit one of the signed-in person's own unlocked, unbilled time entries.

    Returns 404 ``time_entry_not_found`` if ``entry_id`` belongs to another user
    or another company. Refuses with 409 ``entry_already_invoiced`` or
    ``timesheet_period_locked`` once locked. Requires ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    fields = payload.model_fields_set
    from myntos.domain.timer import service as timer_service

    entry = await self_service.update_self_time_entry(
        db,
        company=context.company,
        user=user,
        role=context.membership.role,
        entry_id=entry_id,
        worked_on=(
            payload.worked_on
            if "worked_on" in fields and payload.worked_on is not None
            else timer_service.UNSET
        ),
        hours=(
            payload.hours
            if "hours" in fields and payload.hours is not None
            else timer_service.UNSET
        ),
        billable=(
            payload.billable
            if "billable" in fields and payload.billable is not None
            else timer_service.UNSET
        ),
        activity=(
            payload.activity
            if "activity" in fields and payload.activity is not None
            else timer_service.UNSET
        ),
        description=(
            payload.description
            if "description" in fields and payload.description is not None
            else timer_service.UNSET
        ),
        started_at=payload.started_at if "started_at" in fields else timer_service.UNSET,
        ended_at=payload.ended_at if "ended_at" in fields else timer_service.UNSET,
        break_minutes=(
            payload.break_minutes
            if "break_minutes" in fields and payload.break_minutes is not None
            else timer_service.UNSET
        ),
        entry_kind=(
            payload.entry_kind
            if "entry_kind" in fields and payload.entry_kind is not None
            else timer_service.UNSET
        ),
    )
    return _self_entry(entry)


@router.delete(
    "/companies/{company_id}/timelister/meg/registreringer/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete own unlocked, unbilled time entry",
    openapi_extra=key_write("slette egen timeregistrering"),
)
async def delete_my_time_entry(
    entry_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> None:
    """Delete one of the signed-in person's own unlocked, unbilled time entries.

    Returns 404 ``time_entry_not_found`` for entries owned by anyone else or in
    another company. Refuses with 409 ``entry_already_invoiced`` or
    ``timesheet_period_locked`` once locked. Requires ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    await self_service.delete_self_time_entry(
        db, company=context.company, user=user, entry_id=entry_id
    )


@router.post(
    "/companies/{company_id}/timelister/meg/kopier-forrige-uke",
    status_code=status.HTTP_201_CREATED,
    summary="Copy own previous week entries into target week",
    openapi_extra=key_write("kopiere egne timer fra forrige uke"),
)
async def copy_my_previous_week(
    payload: CopyPreviousWeekRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CopyPreviousWeekResponse:
    """Copy the signed-in person's own entries from the preceding ISO week (+7 days).

    Automatically skips Norwegian public holidays in the target week and any
    projects that are no longer active or assigned to the caller. Refuses with
    409 ``timesheet_period_locked`` if the target week is approved or 422
    ``invalid_timer_data`` if the prior week had no copyable entries. Requires
    ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    created = await self_service.copy_previous_week(
        db,
        company=context.company,
        user=user,
        role=context.membership.role,
        target_week_date=payload.target_date,
    )
    return CopyPreviousWeekResponse(
        company_id=context.company.id,
        copied_count=len(created),
        entries=[_self_entry(e) for e in created],
    )


# --- Live Stopwatch (Stempling with Pause/Resume) ------------------------------------


@router.get(
    "/companies/{company_id}/timelister/meg/stempling",
    summary="Get own active live stopwatch",
    openapi_extra=KEY_READ,
)
async def get_my_clock(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SelfActiveClockStatusResponse:
    """Return the signed-in person's active live stopwatch (stempling), or null.

    Includes pause state (``is_paused``, ``paused_at``, ``paused_seconds``) and
    server-computed active ``elapsed_seconds``. Requires ``time:self:read``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_READ)
    own_emp = await self_service.resolve_own_employee(
        db, company_id=context.company.id, user_id=user.id
    )
    clock = await timelister_service.get_active_clock(
        db,
        company=context.company,
        user=user,
        employee_id=own_emp.id if own_emp is not None else None,
    )
    if clock is None and own_emp is not None:
        clock = await timelister_service.get_active_clock(
            db, company=context.company, user=user, employee_id=None
        )
    return SelfActiveClockStatusResponse(
        company_id=context.company.id,
        clock=_self_clock(clock) if clock is not None else None,
    )


@router.post(
    "/companies/{company_id}/timelister/meg/stempling/start",
    status_code=status.HTTP_201_CREATED,
    summary="Start own live stopwatch",
    openapi_extra=key_write("starte egen stempling på et prosjekt"),
)
async def start_my_clock(
    payload: StartSelfClockRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SelfActiveClockResponse:
    """Start a live stopwatch (stempling) for the signed-in person on an allowed project.

    Refuses with 404 ``project_not_found`` for unassigned restricted projects
    and 409 ``active_clock_exists`` if a stopwatch is already running. Requires
    ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    await self_service.assert_project_allowed(
        db,
        company=context.company,
        user=user,
        role=context.membership.role,
        project_id=payload.project_id,
    )
    own_emp = await self_service.resolve_own_employee(
        db, company_id=context.company.id, user_id=user.id
    )
    clock = await timelister_service.start_clock(
        db,
        company=context.company,
        user=user,
        project_id=payload.project_id,
        activity=payload.activity,
        description=payload.description,
        billable=payload.billable,
        employee_id=own_emp.id if own_emp is not None else None,
        entry_kind=payload.entry_kind,
        started_at=payload.started_at,
    )
    return _self_clock(clock)


@router.post(
    "/companies/{company_id}/timelister/meg/stempling/pause",
    summary="Pause own running stopwatch",
    openapi_extra=key_write("sette egen stempling på pause"),
)
async def pause_my_clock(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SelfActiveClockResponse:
    """Pause the signed-in person's running stopwatch without losing elapsed time.

    Refuses with 404 ``active_clock_not_found`` when no clock is running or 422
    ``invalid_timer_data`` if already paused. Requires ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    own_emp = await self_service.resolve_own_employee(
        db, company_id=context.company.id, user_id=user.id
    )
    clock = await timelister_service.pause_clock(
        db,
        company=context.company,
        user=user,
        employee_id=own_emp.id if own_emp is not None else None,
        own_only=True,
    )
    return _self_clock(clock)


@router.post(
    "/companies/{company_id}/timelister/meg/stempling/gjenoppta",
    summary="Resume own paused stopwatch",
    openapi_extra=key_write("gjenoppta egen pauset stempling"),
)
async def resume_my_clock(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SelfActiveClockResponse:
    """Resume the signed-in person's paused stopwatch and bank its paused duration.

    Refuses with 404 ``active_clock_not_found`` when no clock exists or 422
    ``invalid_timer_data`` if not paused. Requires ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    own_emp = await self_service.resolve_own_employee(
        db, company_id=context.company.id, user_id=user.id
    )
    clock = await timelister_service.resume_clock(
        db,
        company=context.company,
        user=user,
        employee_id=own_emp.id if own_emp is not None else None,
        own_only=True,
    )
    return _self_clock(clock)


@router.post(
    "/companies/{company_id}/timelister/meg/stempling/stopp",
    status_code=status.HTTP_201_CREATED,
    summary="Stop own stopwatch and save time entry",
    openapi_extra=key_write("stoppe egen stempling og lagre timeregistrering"),
)
async def stop_my_clock(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: StopSelfClockRequest | None = None,
) -> SelfTimeEntryResponse:
    """Stop the signed-in person's active stopwatch and persist a rounded ``TimeEntry``.

    Automatically subtracts any paused intervals plus extra ``break_minutes``
    and applies the project's billing rate internally without exposing NOK
    figures. Refuses with 404 ``active_clock_not_found`` or 409
    ``timesheet_period_locked``. Requires ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    body = payload or StopSelfClockRequest()
    own_emp = await self_service.resolve_own_employee(
        db, company_id=context.company.id, user_id=user.id
    )
    entry = await timelister_service.stop_clock(
        db,
        company=context.company,
        user=user,
        employee_id=own_emp.id if own_emp is not None else None,
        break_minutes=body.break_minutes,
        ended_at=body.ended_at,
        activity=body.activity,
        description=body.description,
        billable=body.billable,
        entry_kind=body.entry_kind,
        hourly_rate=None,
        own_only=True,
    )
    return _self_entry(entry)


# --- Own Timesheet Periods & Personal Summary / CSV ----------------------------------


@router.get(
    "/companies/{company_id}/timelister/meg/perioder",
    summary="List own timesheet periods",
    openapi_extra=KEY_READ,
)
async def list_my_periods(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
) -> list[SelfTimesheetPeriodResponse]:
    """List strictly the signed-in person's own submitted, approved, and rejected periods.

    Never reveals colleagues' timesheets or internal payroll run IDs. Requires
    ``time:self:read``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_READ)
    items = await self_service.list_self_timesheet_periods(
        db,
        company=context.company,
        user=user,
        status_filter=status_filter,
        date_from=fra,
        date_to=til,
    )
    return [_self_period(item) for item in items]


@router.post(
    "/companies/{company_id}/timelister/meg/perioder",
    status_code=status.HTTP_201_CREATED,
    summary="Submit own timesheet period for approval",
    openapi_extra=key_write("sende inn egen timeliste til godkjenning"),
)
async def submit_my_period(
    payload: SubmitSelfTimesheetPeriodRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> SelfTimesheetPeriodResponse:
    """Submit the signed-in person's own timesheet period for manager approval.

    Works seamlessly both for payroll-linked employees and for invited
    contractors / time-loggers without a payroll ``Employee`` row. Refuses with
    409 ``timesheet_state`` or 422 ``invalid_timer_data`` when no entries exist.
    Requires ``time:self:write``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_WRITE)
    overview = await self_service.submit_self_timesheet_period(
        db,
        company=context.company,
        user=user,
        period_start=payload.period_start,
        period_end=payload.period_end,
    )
    return _self_period(overview)


@router.get(
    "/companies/{company_id}/timelister/meg/oppsummering",
    summary="Get own personal hours summary for a date range",
    openapi_extra=KEY_READ,
)
async def get_my_summary(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    fra: Annotated[date, Query()],
    til: Annotated[date, Query()],
) -> SelfSummaryResponse:
    """Summarize the signed-in person's own hours by project and entry kind over ``[fra, til]``.

    Returns hours only — zero billing rates or NOK amounts. Requires
    ``time:self:read``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_READ)
    summary = await self_service.get_self_summary(
        db, company=context.company, user=user, date_from=fra, date_to=til
    )
    return SelfSummaryResponse(
        company_id=summary.company_id,
        date_from=summary.date_from,
        date_to=summary.date_to,
        total_worked_hours=summary.total_worked_hours,
        normal_hours=summary.normal_hours,
        overtime_50_hours=summary.overtime_50_hours,
        overtime_100_hours=summary.overtime_100_hours,
        evening_weekend_hours=summary.evening_weekend_hours,
        avspasering_hours=summary.avspasering_hours,
        billable_hours=summary.billable_hours,
        entry_count=summary.entry_count,
        by_project=[
            SelfProjectSummaryResponse(
                project_id=r.project_id,
                project_code=r.project_code,
                project_name=r.project_name,
                total_hours=r.total_hours,
                billable_hours=r.billable_hours,
                non_billable_hours=r.non_billable_hours,
                entry_count=r.entry_count,
            )
            for r in summary.by_project
        ],
    )


@router.get(
    "/companies/{company_id}/timelister/meg/oppsummering.csv",
    summary="Export own logged hours as CSV",
    openapi_extra=KEY_READ,
)
async def export_my_summary_csv(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    fra: Annotated[date, Query()],
    til: Annotated[date, Query()],
) -> Response:
    """Download the signed-in person's own logged hours over ``[fra, til]`` as Norwegian CSV.

    UTF-8 with BOM, semicolon delimiters, and comma decimals — strictly hours
    and descriptions, zero rates or NOK amounts. Requires ``time:self:read``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_READ)
    summary = await self_service.get_self_summary(
        db, company=context.company, user=user, date_from=fra, date_to=til
    )
    content = self_service.render_self_summary_csv(summary)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="mine-timer-{fra.isoformat()}-{til.isoformat()}.csv"'
            ),
            "Cache-Control": "private, no-store",
        },
    )

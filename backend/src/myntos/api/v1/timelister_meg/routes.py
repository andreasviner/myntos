"""Self-scoped Timelister routes for ``timelister.myntos.no``."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.api.files import file_response
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.timer import self_service
from myntos.domain.timer import service as timer_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.duration import format_duration

from .helpers import _self_clock, _self_entry, _self_period
from .schemas import (
    CopyPreviousWeekRequest,
    CopyPreviousWeekResponse,
    CreateSelfTimeEntryRequest,
    SelfActiveClockResponse,
    SelfActiveClockStatusResponse,
    SelfActivityPresetResponse,
    SelfProjectResponse,
    SelfProjectSummaryResponse,
    SelfSummaryResponse,
    SelfTimeEntryResponse,
    SelfTimesheetPeriodResponse,
    SelfWeeklyDayResponse,
    SelfWeeklyTimesheetResponse,
    StartSelfClockRequest,
    StopSelfClockRequest,
    SubmitSelfTimesheetPeriodRequest,
    UpdateSelfTimeEntryRequest,
)

router = APIRouter(tags=["timelister-meg"])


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
    ``active``, and reusable ``activities`` presets), never hourly billing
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
        total_worked_duration_seconds=weekly.total_worked_duration_seconds,
        total_worked_duration_display=format_duration(weekly.total_worked_duration_seconds),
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
                total_worked_duration_seconds=d.total_worked_duration_seconds,
                total_worked_duration_display=format_duration(d.total_worked_duration_seconds),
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

    Supply one duration input: ``duration`` (``"H:MM"`` / ``"HH:MM"`` such as
    ``"1:20"`` or decimal string ``"1.5"`` / ``"1,5"``), ``duration_minutes``
    (integer ``1..1440``), explicit decimal ``hours`` (``0.01`` to ``24.00``),
    or both ``started_at`` and ``ended_at`` (plus optional ``break_minutes``)
    to compute exact integer ``duration_seconds`` server-side. Project billing
    rates are applied internally and never exposed in the response. Refusals:
    404 ``project_not_found`` (also for restricted projects not assigned to the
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
        duration=payload.duration,
        duration_minutes=payload.duration_minutes,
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
        duration=(
            payload.duration
            if "duration" in fields and payload.duration is not None
            else timer_service.UNSET
        ),
        duration_minutes=(
            payload.duration_minutes
            if "duration_minutes" in fields and payload.duration_minutes is not None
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
    """Stop the signed-in person's active stopwatch and persist a ``TimeEntry``.

    Automatically subtracts any paused intervals plus extra ``break_minutes``,
    stores exact ``duration_seconds`` alongside 2-decimal ``hours``, and applies
    the project's billing rate internally without exposing NOK figures. Refuses
    with 404 ``active_clock_not_found`` or 409 ``timesheet_period_locked``.
    Requires ``time:self:write``.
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

    Returns hours only: zero billing rates or NOK amounts. Requires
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
        total_worked_duration_seconds=summary.total_worked_duration_seconds,
        total_worked_duration_display=format_duration(summary.total_worked_duration_seconds),
        normal_hours=summary.normal_hours,
        overtime_50_hours=summary.overtime_50_hours,
        overtime_100_hours=summary.overtime_100_hours,
        evening_weekend_hours=summary.evening_weekend_hours,
        avspasering_hours=summary.avspasering_hours,
        billable_hours=summary.billable_hours,
        billable_duration_seconds=summary.billable_duration_seconds,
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
                total_duration_seconds=r.total_duration_seconds,
                total_duration_display=format_duration(r.total_duration_seconds),
                billable_duration_seconds=r.billable_duration_seconds,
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

    UTF-8 with BOM, semicolon delimiters, and comma decimals. Strictly hours
    and descriptions, zero rates or NOK amounts. Requires ``time:self:read``.
    """
    require_permission(context.membership.role, Permission.TIME_SELF_READ)
    summary = await self_service.get_self_summary(
        db, company=context.company, user=user, date_from=fra, date_to=til
    )
    content = self_service.render_self_summary_csv(summary)
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename=f"mine-timer-{fra.isoformat()}-{til.isoformat()}.csv",
        fallback="mine-timer.csv",
        extra_headers={"Cache-Control": "private, no-store"},
    )

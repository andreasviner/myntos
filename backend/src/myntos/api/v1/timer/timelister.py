"""Employee time settings, live clock-in (stempling), weekly grid, and timesheet periods."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
    key_write,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.timer import service as timer_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.duration import format_duration

from .helpers import _clock_response, _entry_response, _period_response, _settings_response
from .schemas import (
    ActiveClockResponse,
    ActiveClockStatusResponse,
    BulkApprovePeriodsRequest,
    EmployeeTimeSettingsResponse,
    RejectTimesheetPeriodRequest,
    StartClockRequest,
    StopClockRequest,
    SubmitTimesheetPeriodRequest,
    TeamMemberWeekResponse,
    TeamWeeklyOverviewResponse,
    TimeEntryResponse,
    TimesheetPeriodResponse,
    TransferredVariableLineResponse,
    TransferTimesheetToPayrollRequest,
    TransferTimesheetToPayrollResponse,
    UpsertEmployeeTimeSettingsRequest,
    WeeklyDayResponse,
    WeeklyTimesheetResponse,
)

router = APIRouter(tags=["timer"])
_MAX_PG_INT32 = 2_147_483_647


# --- Employee Time Settings (Ansattinnstillinger) ------------------------------------


@router.get(
    "/companies/{company_id}/timer/ansatt-innstillinger/{employee_id}",
    summary="Get employee time and cost settings",
    openapi_extra=KEY_READ,
)
async def get_ansatt_timeinnstillinger(
    employee_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> EmployeeTimeSettingsResponse:
    """Read an employee's weekly normal hours, internal cost rate, overtime rates, and flexitime.

    Returns defaults derived from the employee's primary employment (e.g.
    ``37.50`` hours/week, ``0.00`` cost rate, ``0.00`` opening flexitime) when
    no custom settings have been saved yet (``is_persisted=false``).
    ``internal_cost_rate`` drives internal labor cost in project profitability,
    while ``hourly_wage_rate``, ``overtime_50_rate``, and ``overtime_100_rate``
    control rates used when transferring approved timesheets to payroll.

    Refusals: 404 ``employee_not_found``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await timelister_service.get_employee_time_settings(
        db, company=context.company, employee_id=employee_id
    )
    return _settings_response(view)


@router.put(
    "/companies/{company_id}/timer/ansatt-innstillinger/{employee_id}",
    summary="Update employee time and cost settings",
    openapi_extra=key_write("oppdatere time- og kostnadssatser for en ansatt"),
)
async def upsert_ansatt_timeinnstillinger(
    employee_id: int,
    payload: UpsertEmployeeTimeSettingsRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> EmployeeTimeSettingsResponse:
    """Save an employee's normal weekly hours, internal cost rate, wage/overtime rates & flexitime.

    Changes nothing in the general ledger. ``flexitime_opening_hours`` may be
    positive or negative to carry over an existing flexitime balance from a
    prior system.

    Refusals: 404 ``employee_not_found``; 422 ``invalid_timer_data``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await timelister_service.upsert_employee_time_settings(
        db,
        company=context.company,
        user=user,
        employee_id=employee_id,
        normal_hours_per_week=payload.normal_hours_per_week,
        internal_cost_rate=payload.internal_cost_rate,
        overtime_50_rate=payload.overtime_50_rate,
        overtime_100_rate=payload.overtime_100_rate,
        hourly_wage_rate=payload.hourly_wage_rate,
        flexitime_opening_hours=payload.flexitime_opening_hours,
    )
    return _settings_response(view)


# --- Live Clock-In / Clock-Out (Stempling) -------------------------------------------


@router.get(
    "/companies/{company_id}/timer/stempling",
    summary="Get active clock-in session",
    openapi_extra=KEY_READ,
)
async def get_stempling(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
) -> ActiveClockStatusResponse:
    """Return the active live stopwatch (stempling) for the current user or ``employee_id``.

    Returns ``{"company_id": ..., "clock": null}`` when no stopwatch is
    currently running. Pass ``employee_id`` to check a specific employee's
    clock-in.

    Refusals: 404 ``employee_not_found``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    clock = await timelister_service.get_active_clock(
        db, company=context.company, user=user, employee_id=employee_id
    )
    return ActiveClockStatusResponse(
        company_id=context.company.id,
        clock=_clock_response(clock) if clock is not None else None,
    )


@router.post(
    "/companies/{company_id}/timer/stempling/start",
    status_code=status.HTTP_201_CREATED,
    summary="Start live clock-in",
    openapi_extra=key_write("starte stempling på et prosjekt"),
)
async def start_stempling(
    payload: StartClockRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ActiveClockResponse:
    """Start a live clock-in (stempling) against an active project.

    Refuses with 409 ``active_clock_exists`` if the user (or selected employee)
    already has a running stopwatch in this company. Stop it via
    ``POST .../timer/stempling/stopp`` to create the resulting ``TimeEntry``.

    Refusals: 404 ``project_not_found`` or ``employee_not_found``; 409
    ``project_inactive`` or ``active_clock_exists``; 422
    ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    clock = await timelister_service.start_clock(
        db,
        company=context.company,
        user=user,
        project_id=payload.project_id,
        activity=payload.activity,
        description=payload.description,
        billable=payload.billable,
        employee_id=payload.employee_id,
        entry_kind=payload.entry_kind,
        started_at=payload.started_at,
    )
    return _clock_response(clock)


@router.post(
    "/companies/{company_id}/timer/stempling/stopp",
    status_code=status.HTTP_201_CREATED,
    summary="Stop active clock-in and log hours",
    openapi_extra=key_write("stoppe stempling og lagre timeregistrering"),
)
async def stopp_stempling(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: StopClockRequest | None = None,
) -> TimeEntryResponse:
    """Stop the running clock-in (stempling) and save the elapsed time as a ``TimeEntry``.

    Subtracts ``break_minutes`` (and any paused intervals) from the elapsed
    duration and stores exact integer ``duration_seconds`` alongside 2-decimal
    ``hours`` (minimum ``1`` second / ``0.01`` h for a brief positive session,
    maximum ``24:00`` / ``86400`` s). Refuses with 409
    ``timesheet_period_locked`` if the workday falls inside an already approved
    or payroll-transferred timesheet period for that employee.

    Refusals: 404 ``active_clock_not_found``; 409 ``project_inactive`` or
    ``timesheet_period_locked``; 422 ``invalid_timer_data``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or StopClockRequest()
    entry = await timelister_service.stop_clock(
        db,
        company=context.company,
        user=user,
        clock_id=body.clock_id,
        employee_id=body.employee_id,
        break_minutes=body.break_minutes,
        ended_at=body.ended_at,
        activity=body.activity,
        description=body.description,
        billable=body.billable,
        entry_kind=body.entry_kind,
        hourly_rate=body.hourly_rate,
    )
    names = await timer_service.resolve_user_names(db, [entry.user_id])
    return _entry_response(entry, names)


# --- Weekly «Min uke» Grid & Timesheet Periods ---------------------------------------


@router.get(
    "/companies/{company_id}/timer/timelister/uke",
    summary="Get weekly timesheet grid and flexitime balance",
    openapi_extra=KEY_READ,
)
async def get_timeliste_uke(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    dato: Annotated[date | None, Query()] = None,
    employee_id: Annotated[int | None, Query()] = None,
) -> WeeklyTimesheetResponse:
    """Return the Monday-Sunday weekly timesheet grid (Min uke) and running flexitime balance.

    Pass ``dato=YYYY-MM-DD`` to pick any date inside the target ISO week
    (defaults to today in Europe/Oslo) and ``employee_id`` to inspect a
    specific employee's hours, normal weekly hours, overtime breakdown
    (``overtid_50``, ``overtid_100``, ``kveld_helg``), ``avspasering``,
    cumulative flexitime balance (including ``flexitime_opening_hours``), and
    overlapping ``timesheet_period`` status. When ``employee_id`` is omitted,
    summarizes entries logged by the signed-in user.

    Refusals: 404 ``employee_not_found``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    weekly = await timelister_service.get_weekly_timesheet(
        db,
        company=context.company,
        user=user,
        employee_id=employee_id,
        week_date=dato,
    )
    all_entries = [entry for day in weekly.days for entry in day.entries]
    names = await timer_service.resolve_user_names(db, [e.user_id for e in all_entries])
    return WeeklyTimesheetResponse(
        company_id=weekly.company_id,
        employee_id=weekly.employee_id,
        employee_name=weekly.employee_name,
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
        period=_period_response(weekly.period) if weekly.period is not None else None,
        days=[
            WeeklyDayResponse(
                worked_on=day.worked_on,
                weekday_index=day.weekday_index,
                expected_hours=day.expected_hours,
                normal_hours=day.normal_hours,
                overtime_50_hours=day.overtime_50_hours,
                overtime_100_hours=day.overtime_100_hours,
                evening_weekend_hours=day.evening_weekend_hours,
                avspasering_hours=day.avspasering_hours,
                total_worked_hours=day.total_worked_hours,
                total_worked_duration_seconds=day.total_worked_duration_seconds,
                total_worked_duration_display=format_duration(day.total_worked_duration_seconds),
                flex_delta_hours=day.flex_delta_hours,
                entries=[_entry_response(e, names) for e in day.entries],
            )
            for day in weekly.days
        ],
    )


@router.get(
    "/companies/{company_id}/timer/timelister/perioder",
    summary="List timesheet periods",
    openapi_extra=KEY_READ,
)
async def list_timeliste_perioder(
    context: CurrentCompany,
    db: DbSession,
    employee_id: Annotated[int | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[TimesheetPeriodResponse]:
    """List submitted, approved, rejected, and payroll-transferred timesheet periods.

    Optional query filters: ``employee_id``, ``status`` (``utkast``,
    ``innsendt``, ``godkjent``, ``avvist``, ``overfort_lonn``), ``fra``, and
    ``til`` (ISO dates). Paginate with ``limit`` (1 to 500, default 100) and
    ``offset``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await timelister_service.list_timesheet_periods(
        db,
        company=context.company,
        employee_id=employee_id,
        status_filter=status_filter,
        date_from=fra,
        date_to=til,
        limit=limit,
        offset=offset,
    )
    return [_period_response(item) for item in items]


@router.post(
    "/companies/{company_id}/timer/timelister/perioder",
    status_code=status.HTTP_201_CREATED,
    summary="Submit timesheet period for approval",
    openapi_extra=key_write("sende inn en timeliste til godkjenning"),
)
async def submit_timeliste_periode(
    payload: SubmitTimesheetPeriodRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> TimesheetPeriodResponse:
    """Submit an employee's timesheet period (e.g. Monday-Sunday) for manager approval.

    Links all logged ``TimeEntry`` rows for ``employee_id`` within
    ``[period_start, period_end]`` and marks the period ``innsendt``. A
    previously rejected (``avvist``) period with the same dates may be
    re-submitted after fixing entries.

    Refusals: 404 ``employee_not_found``; 409 ``timesheet_state`` when already
    submitted/approved or overlapping another period; 422 ``invalid_timer_data``
    when no entries exist in the period or dates are invalid. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    overview = await timelister_service.submit_timesheet_period(
        db,
        company=context.company,
        user=user,
        employee_id=payload.employee_id,
        period_start=payload.period_start,
        period_end=payload.period_end,
    )
    return _period_response(overview)


@router.post(
    "/companies/{company_id}/timer/timelister/perioder/{period_id}/godkjenn",
    summary="Approve submitted timesheet period",
    openapi_extra=key_post("godkjenne en innsendt timeliste"),
)
async def godkjenn_timeliste_periode(
    period_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> TimesheetPeriodResponse:
    """Approve a submitted (``innsendt``) timesheet period and lock all entries in the period.

    Once approved (``godkjent``), time entries in the period can no longer be
    edited or deleted (409 ``timesheet_period_locked``) and the period becomes
    eligible for 1-click transfer to a draft ``/lonn/`` payroll run. Requires
    manager permission ``ledger:close`` (admin or owner) and ``post`` scope for
    API keys.

    Refusals: 403 ``permission_denied``; 404 ``timesheet_period_not_found``;
    409 ``timesheet_state``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    overview = await timelister_service.approve_timesheet_period(
        db, company=context.company, user=user, period_id=period_id
    )
    return _period_response(overview)


@router.post(
    "/companies/{company_id}/timer/timelister/perioder/{period_id}/avvis",
    summary="Reject timesheet period with reason",
    openapi_extra=key_write("avvise en innsendt timeliste med begrunnelse"),
)
async def avvis_timeliste_periode(
    period_id: int,
    payload: RejectTimesheetPeriodRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> TimesheetPeriodResponse:
    """Reject a submitted or approved (not yet payroll-transferred) timesheet with a written reason.

    Sets status to ``avvist``, records ``rejection_reason``, and unlocks the
    entries so the employee can correct and re-submit the period. Refuses with
    409 ``timesheet_already_transferred`` once transferred to payroll. Requires
    ``ledger:close`` (admin or owner).

    Refusals: 403 ``permission_denied``; 404 ``timesheet_period_not_found``;
    409 ``timesheet_state`` or ``timesheet_already_transferred``; 422
    ``invalid_timer_data``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    overview = await timelister_service.reject_timesheet_period(
        db,
        company=context.company,
        user=user,
        period_id=period_id,
        reason=payload.reason,
    )
    return _period_response(overview)


@router.post(
    "/companies/{company_id}/timer/timelister/perioder/{period_id}/overfor-lonn",
    summary="Transfer approved timesheet to draft payroll run",
    openapi_extra=key_post("overføre godkjent timeliste til utkast for lønnskjøring"),
)
async def overfor_timeliste_til_lonn(
    period_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: TransferTimesheetToPayrollRequest | None = None,
) -> TransferTimesheetToPayrollResponse:
    """Transfer approved timesheet hours & overtime into a draft ``/lonn/`` payroll run.

    Generates ``PayrollVariableLine`` rows (``timelonn`` for hourly employees
    or when ``include_normal_hours=true``, ``overtid`` for ``overtid_50`` /
    ``overtid_100``, and ``tillegg`` for ``kveld_helg``; ``avspasering``
    adjusts flexitime only). Pass ``payroll_run_id`` to append to a specific
    ``utkast`` payroll run and recalculate withholding tax, feriepenger, OTP,
    and AGA while preserving existing draft tax and line overrides. When
    ``payroll_run_id`` is omitted (optionally supplying ``year`` / ``month``),
    automatically reuses an existing ``utkast`` draft for that month if one
    exists; otherwise creates a new draft (or a supplementary 0-base-salary
    draft if the month's ordinary payroll was already posted) so repeated
    transfers never duplicate fixed monthly salaries.

    Stamps ``payroll_run_id`` on the period and every included ``TimeEntry``
    atomically with conditional ``WHERE payroll_run_id IS NULL`` updates so
    hours can never be transferred twice. Never posts the payroll run
    automatically. Requires ``ledger:close`` (admin or owner) and ``post``
    scope for API keys.

    Refusals: 403 ``permission_denied``; 404 ``timesheet_period_not_found`` or
    ``payroll_run_not_found``; 409 ``timesheet_state``,
    ``timesheet_already_transferred``, or ``payroll_run_state``; 422
    ``invalid_timer_data``.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    body = payload or TransferTimesheetToPayrollRequest()
    result = await timelister_service.transfer_timesheet_to_payroll(
        db,
        company=context.company,
        user=user,
        period_id=period_id,
        payroll_run_id=body.payroll_run_id,
        year=body.year,
        month=body.month,
        include_normal_hours=body.include_normal_hours,
    )
    return TransferTimesheetToPayrollResponse(
        company_id=result.company_id,
        period_id=result.period_id,
        employee_id=result.employee_id,
        employee_name=result.employee_name,
        payroll_run_id=result.payroll_run_id,
        payroll_period=result.payroll_period,
        created_new_draft=result.created_new_draft,
        transferred_entry_count=result.transferred_entry_count,
        variable_lines=[
            TransferredVariableLineResponse(
                kind=vl.kind,
                description=vl.description,
                hours=vl.hours,
                rate=vl.rate,
                amount=vl.amount,
            )
            for vl in result.variable_lines
        ],
        total_transferred_amount=result.total_transferred_amount,
    )


# --- Team Weekly Overview & Bulk Approve ---------------------------------------------


@router.get(
    "/companies/{company_id}/timer/timelister/team",
    summary="Get manager weekly overview of all team members' hours (human-only)",
)
async def get_timelister_team(
    context: CurrentCompany,
    db: DbSession,
    dato: Annotated[date | None, Query()] = None,
) -> TeamWeeklyOverviewResponse:
    """Return every company member's and employee's weekly hour totals and submission status.

    Used by the manager approval dashboard in ``timelister.myntos.no`` to spot
    missing or submitted timesheets across the whole team. Requires
    ``ledger:close`` (admin or owner).
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    overview = await timer_self_service.get_team_weekly_overview(
        db, company=context.company, week_date=dato
    )
    return TeamWeeklyOverviewResponse(
        company_id=overview.company_id,
        iso_year=overview.iso_year,
        iso_week=overview.iso_week,
        week_start=overview.week_start,
        week_end=overview.week_end,
        submitted_count=overview.submitted_count,
        approved_count=overview.approved_count,
        missing_count=overview.missing_count,
        total_hours=overview.total_hours,
        total_duration_seconds=overview.total_duration_seconds,
        total_duration_display=format_duration(overview.total_duration_seconds),
        members=[
            TeamMemberWeekResponse(
                user_id=m.user_id,
                employee_id=m.employee_id,
                full_name=m.full_name,
                email=m.email,
                role=m.role,
                normal_hours_per_week=m.normal_hours_per_week,
                total_worked_hours=m.total_worked_hours,
                total_worked_duration_seconds=m.total_worked_duration_seconds,
                total_worked_duration_display=format_duration(m.total_worked_duration_seconds),
                normal_hours=m.normal_hours,
                overtime_hours=m.overtime_hours,
                avspasering_hours=m.avspasering_hours,
                period_id=m.period_id,
                period_status=m.period_status,
            )
            for m in overview.members
        ],
    )


@router.post(
    "/companies/{company_id}/timer/timelister/perioder/godkjenn-flere",
    summary="Bulk approve submitted timesheet periods",
    openapi_extra=key_post("godkjenne flere innsendte timelister samtidig"),
)
async def godkjenn_flere_timelister(
    payload: BulkApprovePeriodsRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> list[TimesheetPeriodResponse]:
    """Approve multiple submitted (``innsendt``) timesheet periods atomically.

    Locks all entries in each approved period. If any period is missing or not
    in ``innsendt`` state, the entire transaction rolls back. Requires
    ``ledger:close`` (admin or owner) and ``post`` scope for API keys.
    """
    require_permission(context.membership.role, Permission.LEDGER_CLOSE)
    approved = await timer_self_service.bulk_approve_timesheet_periods(
        db, company=context.company, user=user, period_ids=payload.period_ids
    )
    return [_period_response(item) for item in approved]

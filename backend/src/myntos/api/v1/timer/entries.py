"""Time entry, rebill expense, and reusable activity preset routes."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, status

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_write,
)
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.timer import service as timer_service

from .helpers import _entry_response, _expense_response
from .schemas import (
    ActivityPresetResponse,
    CreateActivityPresetRequest,
    CreateRebillExpenseRequest,
    CreateTimeEntryRequest,
    EntryKindLiteral,
    RebillExpenseResponse,
    TimeEntryResponse,
    UpdateTimeEntryRequest,
)

router = APIRouter(tags=["timer"])
_MAX_PG_INT32 = 2_147_483_647


# --- Time Entries (Timeregistreringer) -----------------------------------------------


@router.get("/companies/{company_id}/timer/registreringer", openapi_extra=KEY_READ)
async def list_registreringer(
    context: CurrentCompany,
    db: DbSession,
    project_id: Annotated[int | None, Query()] = None,
    employee_id: Annotated[int | None, Query()] = None,
    entry_kind: Annotated[EntryKindLiteral | None, Query()] = None,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    ufakturert_only: Annotated[bool, Query()] = False,
    billable_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[TimeEntryResponse]:
    """List time entries (timeregistreringer) for the company, newest date first.

    Optional filters: ``project_id`` (404 if not in this company),
    ``employee_id`` (404 if not in this company), ``entry_kind`` (``normal``,
    ``overtid_50``, ``overtid_100``, ``kveld_helg``, ``avspasering``), date
    range ``fra`` / ``til`` (ISO ``YYYY-MM-DD``), ``ufakturert_only=true``
    (entries not yet linked to an invoice), and ``billable_only=true``.
    Paginate with ``limit`` (1 to 500, default 100) and ``offset``.
    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    entries = await timer_service.list_time_entries(
        db,
        company=context.company,
        project_id=project_id,
        employee_id=employee_id,
        entry_kind=entry_kind,
        date_from=fra,
        date_to=til,
        unbilled_only=ufakturert_only,
        billable_only=billable_only,
        limit=limit,
        offset=offset,
    )
    names = await timer_service.resolve_user_names(db, [item.user_id for item in entries])
    return [_entry_response(item, names) for item in entries]


@router.post(
    "/companies/{company_id}/timer/registreringer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere timer på et prosjekt"),
)
async def create_registrering(
    payload: CreateTimeEntryRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> TimeEntryResponse:
    """Log hours (timeregistrering) against an active project.

    Supply one duration input: ``duration`` (``"H:MM"`` / ``"HH:MM"`` such as
    ``"1:20"`` or decimal string such as ``"1.5"`` / ``"1,5"``),
    ``duration_minutes`` (integer ``1..1440``), ``hours`` (decimal string
    ``0.01`` to ``24.00`` with at most two decimals), or both ``started_at``
    and ``ended_at`` (minus optional ``break_minutes``). Exact duration is
    stored in integer ``duration_seconds`` alongside 2-decimal ``hours`` so
    non-terminating durations like ``1:20`` never lose precision in reports or
    invoicing.

    When ``hourly_rate`` is omitted, the project's ``default_hourly_rate`` is
    copied onto the entry so later rate changes on the project do not rewrite
    past hours. Optionally attach ``employee_id``, ``entry_kind`` (``normal``,
    ``overtid_50``, ``overtid_100``, ``kveld_helg``, ``avspasering``),
    ``started_at`` / ``ended_at``, and ``break_minutes`` for employee
    timesheets and project labor costing.

    Refusals: 404 ``project_not_found`` or ``employee_not_found``; 409
    ``project_inactive`` or ``timesheet_period_locked``; 422
    ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    entry = await timer_service.create_time_entry(
        db,
        company=context.company,
        user=user,
        project_id=payload.project_id,
        worked_on=payload.worked_on,
        hours=payload.hours,
        duration=payload.duration,
        duration_minutes=payload.duration_minutes,
        hourly_rate=payload.hourly_rate,
        billable=payload.billable,
        activity=payload.activity,
        description=payload.description,
        employee_id=payload.employee_id,
        started_at=payload.started_at,
        ended_at=payload.ended_at,
        break_minutes=payload.break_minutes,
        entry_kind=payload.entry_kind,
    )
    names = await timer_service.resolve_user_names(db, [entry.user_id])
    return _entry_response(entry, names)


@router.patch(
    "/companies/{company_id}/timer/registreringer/{entry_id}",
    openapi_extra=key_write("endre en timeregistrering"),
)
async def update_registrering(
    entry_id: int,
    payload: UpdateTimeEntryRequest,
    context: CurrentCompany,
    db: DbSession,
) -> TimeEntryResponse:
    """Edit an unbilled, unlocked time entry.

    Refuses with 409 ``entry_already_invoiced`` once billed onto a draft or
    issued invoice, and with 409 ``timesheet_period_locked`` once the entry
    belongs to an approved or payroll-transferred timesheet period.

    Refusals: 404 ``time_entry_not_found`` or ``employee_not_found``; 409
    ``entry_already_invoiced`` or ``timesheet_period_locked``; 422
    ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    entry = await timer_service.update_time_entry(
        db,
        company=context.company,
        entry_id=entry_id,
        worked_on=payload.worked_on
        if "worked_on" in fields and payload.worked_on is not None
        else timer_service.UNSET,
        hours=payload.hours
        if "hours" in fields and payload.hours is not None
        else timer_service.UNSET,
        duration=payload.duration
        if "duration" in fields and payload.duration is not None
        else timer_service.UNSET,
        duration_minutes=payload.duration_minutes
        if "duration_minutes" in fields and payload.duration_minutes is not None
        else timer_service.UNSET,
        hourly_rate=payload.hourly_rate
        if "hourly_rate" in fields and payload.hourly_rate is not None
        else timer_service.UNSET,
        billable=payload.billable
        if "billable" in fields and payload.billable is not None
        else timer_service.UNSET,
        activity=payload.activity
        if "activity" in fields and payload.activity is not None
        else timer_service.UNSET,
        description=payload.description
        if "description" in fields and payload.description is not None
        else timer_service.UNSET,
        employee_id=payload.employee_id if "employee_id" in fields else timer_service.UNSET,
        started_at=payload.started_at if "started_at" in fields else timer_service.UNSET,
        ended_at=payload.ended_at if "ended_at" in fields else timer_service.UNSET,
        break_minutes=payload.break_minutes
        if "break_minutes" in fields and payload.break_minutes is not None
        else timer_service.UNSET,
        entry_kind=payload.entry_kind
        if "entry_kind" in fields and payload.entry_kind is not None
        else timer_service.UNSET,
    )
    names = await timer_service.resolve_user_names(db, [entry.user_id])
    return _entry_response(entry, names)


@router.delete(
    "/companies/{company_id}/timer/registreringer/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette en timeregistrering"),
)
async def delete_registrering(
    entry_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete an unbilled, unlocked time entry.

    Refuses with 409 ``entry_already_invoiced`` if linked to a draft or issued
    invoice, and with 409 ``timesheet_period_locked`` if inside an approved or
    payroll-transferred timesheet period.

    Refusals: 404 ``time_entry_not_found``; 409 ``entry_already_invoiced`` or
    ``timesheet_period_locked``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await timer_service.delete_time_entry(db, company=context.company, entry_id=entry_id)


# --- Rebill Expenses (Viderefakturering) ---------------------------------------------


@router.get("/companies/{company_id}/timer/viderefakturering", openapi_extra=KEY_READ)
async def list_viderefakturering(
    context: CurrentCompany,
    db: DbSession,
    project_id: Annotated[int | None, Query()] = None,
    ufakturert_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0, le=_MAX_PG_INT32)] = 0,
) -> list[RebillExpenseResponse]:
    """List project outlays marked for re-invoicing (viderefakturering).

    Each item includes ``cost_amount``, ``markup_percent``, the computed
    ``billable_amount`` ex VAT, ``tax_code``, optional ``transaction_pk``
    pointing at the underlying ledger voucher, and ``invoiced_document_id``
    once billed. Paginate with ``limit`` (1 to 500, default 100) and
    ``offset``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await timer_service.list_rebill_expenses(
        db,
        company=context.company,
        project_id=project_id,
        unbilled_only=ufakturert_only,
        limit=limit,
        offset=offset,
    )
    return [_expense_response(item) for item in items]


@router.post(
    "/companies/{company_id}/timer/viderefakturering",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("registrere et utlegg til viderefakturering"),
)
async def create_viderefakturering(
    payload: CreateRebillExpenseRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> RebillExpenseResponse:
    """Mark a project cost for re-invoicing (viderefakturering) with optional percentage markup.

    ``cost_amount`` is a positive decimal string in NOK ex VAT; ``markup_percent``
    defaults to ``"0.00"`` (for example ``"15.00"`` adds 15 % markup). Optionally
    link ``transaction_pk`` to a posted voucher in this company's ledger so the
    billed outlay traces back to its original purchase.

    Refusals: 404 ``project_not_found`` or ``voucher_not_found``; 409
    ``project_inactive``; 422 ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    expense = await timer_service.create_rebill_expense(
        db,
        company=context.company,
        user=user,
        project_id=payload.project_id,
        transaction_pk=payload.transaction_pk,
        description=payload.description,
        cost_amount=payload.cost_amount,
        markup_percent=payload.markup_percent,
        tax_code=payload.tax_code,
    )
    return _expense_response(expense)


@router.delete(
    "/companies/{company_id}/timer/viderefakturering/{expense_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et utlegg til viderefakturering"),
)
async def delete_viderefakturering(
    expense_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Remove an unbilled project rebill outlay.

    Refuses with 409 ``expense_already_invoiced`` once the outlay has been
    linked to an invoice draft or issued invoice.

    Refusals: 404 ``rebill_expense_not_found``; 409
    ``expense_already_invoiced``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await timer_service.delete_rebill_expense(db, company=context.company, expense_id=expense_id)


# --- Activity Presets (Aktivitetsmaler) ----------------------------------------------


@router.get(
    "/companies/{company_id}/timer/aktiviteter",
    summary="List reusable activity presets for timelister",
    openapi_extra=KEY_READ,
)
async def list_aktiviteter(
    context: CurrentCompany,
    db: DbSession,
    project_id: Annotated[int | None, Query()] = None,
) -> list[ActivityPresetResponse]:
    """List reusable company-wide and project-specific activity presets for timelister.

    Pass ``project_id`` to narrow to presets relevant to one project (including
    company-wide defaults). Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    presets = await timer_self_service.list_activity_presets(
        db, company=context.company, project_id=project_id
    )
    return [
        ActivityPresetResponse(
            id=p.id,
            company_id=p.company_id,
            project_id=p.project_id,
            name=p.name,
            default_billable=p.default_billable,
            sort_order=p.sort_order,
            active=p.active,
        )
        for p in presets
    ]


@router.post(
    "/companies/{company_id}/timer/aktiviteter",
    status_code=status.HTTP_201_CREATED,
    summary="Create reusable activity preset",
    openapi_extra=key_write("opprette aktivitetsmal for timeregistrering"),
)
async def create_aktivitet(
    payload: CreateActivityPresetRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ActivityPresetResponse:
    """Create a reusable activity preset (company-wide when ``project_id`` is null).

    Shown as quick-pick chips in ``timelister.myntos.no``. Refusals: 404
    ``project_not_found``; 422 ``invalid_timer_data``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    preset = await timer_self_service.create_activity_preset(
        db,
        company=context.company,
        name=payload.name,
        project_id=payload.project_id,
        default_billable=payload.default_billable,
        sort_order=payload.sort_order,
    )
    return ActivityPresetResponse(
        id=preset.id,
        company_id=preset.company_id,
        project_id=preset.project_id,
        name=preset.name,
        default_billable=preset.default_billable,
        sort_order=preset.sort_order,
        active=preset.active,
    )


@router.delete(
    "/companies/{company_id}/timer/aktiviteter/{preset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete activity preset",
    openapi_extra=key_write("slette aktivitetsmal for timeregistrering"),
)
async def delete_aktivitet(
    preset_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete an activity preset without affecting existing logged time entries.

    Refusals: 404 ``project_not_found``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await timer_self_service.delete_activity_preset(
        db, company=context.company, preset_id=preset_id
    )

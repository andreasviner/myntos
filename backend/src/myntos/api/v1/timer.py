"""Time tracking, projects, and re-invoicing endpoints (timer og prosjekter).

Every route is strictly company-scoped through :data:`CurrentCompany` and uses
exact ``Decimal`` values for hours, hourly rates, outlays, and markup. Billing
creates a normal draft invoice in ``/faktura/`` and never auto-issues or sends
anything outside Myntos.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from myntos.api.deps import KEY_READ, CurrentCompany, CurrentUser, DbSession, key_write
from myntos.core.clock import as_utc
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.timer import service as timer_service
from myntos.domain.timer.models import ProjectRebillExpense, TimeEntry

router = APIRouter(tags=["timer"])


class ProjectSummaryResponse(BaseModel):
    total_hours: Decimal
    billable_hours: Decimal
    unbilled_hours: Decimal
    billed_hours: Decimal
    unbilled_hours_amount: Decimal
    unbilled_expenses_total: Decimal
    unbilled_amount: Decimal
    budget_hours_remaining: Decimal | None
    unbilled_entry_count: int
    unbilled_expense_count: int


class ProjectResponse(BaseModel):
    id: int
    company_id: int
    code: str
    name: str
    party_id: int | None
    party_name: str | None
    dimension_value_id: int | None
    dimension_label: str | None
    default_hourly_rate: Decimal
    default_tax_code: str
    budget_hours: Decimal | None
    active: bool
    created_at: datetime
    summary: ProjectSummaryResponse


class CreateProjectRequest(BaseModel):
    code: str | None = Field(default=None, max_length=32)
    name: str = Field(min_length=1, max_length=255)
    party_id: int | None = None
    dimension_value_id: int | None = None
    default_hourly_rate: Decimal = Field(default=Decimal("0.00"), ge=0)
    default_tax_code: str | None = Field(default=None, max_length=16)
    budget_hours: Decimal | None = Field(default=None, gt=0)
    active: bool = True


class UpdateProjectRequest(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    party_id: int | None = None
    dimension_value_id: int | None = None
    default_hourly_rate: Decimal | None = Field(default=None, ge=0)
    default_tax_code: str | None = Field(default=None, min_length=1, max_length=16)
    budget_hours: Decimal | None = Field(default=None, gt=0)
    active: bool | None = None


class TimeEntryResponse(BaseModel):
    id: int
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    user_id: int | None
    user_name: str | None
    worked_on: date
    hours: Decimal
    hourly_rate: Decimal
    amount: Decimal
    billable: bool
    activity: str
    description: str
    invoiced_document_id: int | None
    invoiced_at: datetime | None
    created_at: datetime


class CreateTimeEntryRequest(BaseModel):
    project_id: int
    worked_on: date
    hours: Decimal = Field(gt=0, le=24)
    hourly_rate: Decimal | None = Field(default=None, ge=0)
    billable: bool = True
    activity: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)


class UpdateTimeEntryRequest(BaseModel):
    worked_on: date | None = None
    hours: Decimal | None = Field(default=None, gt=0, le=24)
    hourly_rate: Decimal | None = Field(default=None, ge=0)
    billable: bool | None = None
    activity: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)


class RebillExpenseResponse(BaseModel):
    id: int
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    transaction_pk: int | None
    description: str
    cost_amount: Decimal
    markup_percent: Decimal
    billable_amount: Decimal
    tax_code: str
    invoiced_document_id: int | None
    invoiced_at: datetime | None
    created_at: datetime


class CreateRebillExpenseRequest(BaseModel):
    project_id: int
    transaction_pk: int | None = None
    description: str = Field(min_length=1, max_length=500)
    cost_amount: Decimal = Field(gt=0)
    markup_percent: Decimal = Field(default=Decimal("0.00"), ge=0, le=1000)
    tax_code: str | None = Field(default=None, max_length=16)


class InvoiceProjectRequest(BaseModel):
    group_by: Literal["aktivitet", "linje"] = "aktivitet"
    entry_ids: list[int] | None = None
    expense_ids: list[int] | None = None
    include_expenses: bool = True
    party_id: int | None = None
    delivery_date: date | None = None
    due_date: date | None = None
    note: str | None = Field(default=None, max_length=1000)


class InvoiceProjectResponse(BaseModel):
    company_id: int
    document_id: int
    status: str
    buyer_name: str
    project_id: int
    project_code: str
    project_name: str
    billed_entry_count: int
    billed_hours: Decimal
    billed_expense_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    line_count: int


def _project_response(overview: timer_service.ProjectOverview) -> ProjectResponse:
    project = overview.project
    summary = overview.summary
    dim_label: str | None = None
    if project.dimension_value is not None:
        dim = project.dimension_value
        prefix = f"{dim.dimension_type.description}: " if dim.dimension_type is not None else ""
        dim_label = f"{prefix}{dim.value} {dim.description}"
    return ProjectResponse(
        id=project.id,
        company_id=project.company_id,
        code=project.code,
        name=project.name,
        party_id=project.party_id,
        party_name=project.party.name if project.party is not None else None,
        dimension_value_id=project.dimension_value_id,
        dimension_label=dim_label,
        default_hourly_rate=project.default_hourly_rate,
        default_tax_code=project.default_tax_code,
        budget_hours=project.budget_hours,
        active=project.active,
        created_at=as_utc(project.created_at),
        summary=ProjectSummaryResponse(
            total_hours=summary.total_hours,
            billable_hours=summary.billable_hours,
            unbilled_hours=summary.unbilled_hours,
            billed_hours=summary.billed_hours,
            unbilled_hours_amount=summary.unbilled_hours_amount,
            unbilled_expenses_total=summary.unbilled_expenses_total,
            unbilled_amount=summary.unbilled_amount,
            budget_hours_remaining=summary.budget_hours_remaining,
            unbilled_entry_count=summary.unbilled_entry_count,
            unbilled_expense_count=summary.unbilled_expense_count,
        ),
    )


def _entry_response(entry: TimeEntry, user_names: dict[int, str]) -> TimeEntryResponse:
    invoiced_at = (
        as_utc(entry.invoiced_at)
        if entry.invoiced_document_id is not None and entry.invoiced_at is not None
        else None
    )
    return TimeEntryResponse(
        id=entry.id,
        company_id=entry.company_id,
        project_id=entry.project_id,
        project_code=entry.project.code,
        project_name=entry.project.name,
        user_id=entry.user_id,
        user_name=user_names.get(entry.user_id) if entry.user_id is not None else None,
        worked_on=entry.worked_on,
        hours=entry.hours,
        hourly_rate=entry.hourly_rate,
        amount=timer_service.compute_entry_amount(entry.hours, entry.hourly_rate),
        billable=entry.billable,
        activity=entry.activity,
        description=entry.description,
        invoiced_document_id=entry.invoiced_document_id,
        invoiced_at=invoiced_at,
        created_at=as_utc(entry.created_at),
    )


def _expense_response(expense: ProjectRebillExpense) -> RebillExpenseResponse:
    invoiced_at = (
        as_utc(expense.invoiced_at)
        if expense.invoiced_document_id is not None and expense.invoiced_at is not None
        else None
    )
    return RebillExpenseResponse(
        id=expense.id,
        company_id=expense.company_id,
        project_id=expense.project_id,
        project_code=expense.project.code,
        project_name=expense.project.name,
        transaction_pk=expense.transaction_pk,
        description=expense.description,
        cost_amount=expense.cost_amount,
        markup_percent=expense.markup_percent,
        billable_amount=timer_service.compute_expense_billable_amount(
            expense.cost_amount, expense.markup_percent
        ),
        tax_code=expense.tax_code,
        invoiced_document_id=expense.invoiced_document_id,
        invoiced_at=invoiced_at,
        created_at=as_utc(expense.created_at),
    )


# --- Projects ------------------------------------------------------------------------


@router.get("/companies/{company_id}/timer/prosjekter", openapi_extra=KEY_READ)
async def list_prosjekter(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> list[ProjectResponse]:
    """List the company's time-tracking projects (prosjekter) with live billing summaries.

    Each project carries its optional customer link (``party_id``), optional
    accounting dimension link (``dimension_value_id``), default hourly rate in
    NOK ex VAT, default sales VAT code, optional hour budget, and a derived
    ``summary`` with total hours, billable hours, unbilled hours, billed hours,
    unbilled amount, remaining budget hours, and unbilled rebill outlays.

    Pass ``active_only=true`` to hide deactivated projects. Requires
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await timer_service.list_projects(db, company=context.company, active_only=active_only)
    return [_project_response(item) for item in items]


@router.post(
    "/companies/{company_id}/timer/prosjekter",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette et prosjekt for timeregistrering"),
)
async def create_prosjekt(
    payload: CreateProjectRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> ProjectResponse:
    """Create a project (prosjekt) for tracking hours, budgets, and customer billing.

    Changes nothing in the general ledger. ``code`` is unique per company and
    auto-generated (``P-001``, ``P-002``, ...) when omitted. ``party_id`` must
    name a customer (``kunde``) in this company when supplied, and
    ``dimension_value_id`` optionally ties the project to a SAF-T analysis
    dimension value in this company. ``default_hourly_rate`` is net NOK ex VAT
    and ``default_tax_code`` defaults to ``"3"`` for VAT-registered companies
    (``"0"`` otherwise).

    Refusals: 404 ``party_not_found`` or ``dimension_not_found`` when a linked
    record is not in this company; 409 ``duplicate_project_code`` when ``code``
    is already taken; 422 ``invalid_timer_data`` for invalid rate, budget, tax
    code, or a non-customer party. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    overview = await timer_service.create_project(
        db,
        company=context.company,
        user=user,
        code=payload.code,
        name=payload.name,
        party_id=payload.party_id,
        dimension_value_id=payload.dimension_value_id,
        default_hourly_rate=payload.default_hourly_rate,
        default_tax_code=payload.default_tax_code,
        budget_hours=payload.budget_hours,
        active=payload.active,
    )
    return _project_response(overview)


@router.get(
    "/companies/{company_id}/timer/prosjekter/{project_id}/oversikt",
    openapi_extra=KEY_READ,
)
async def get_prosjekt_oversikt(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectResponse:
    """Return one project with its derived hours, budget remaining, and unbilled totals.

    Refusals: 404 ``project_not_found`` when the project id does not belong to
    this company. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    overview = await timer_service.get_project_overview(
        db, company=context.company, project_id=project_id
    )
    return _project_response(overview)


@router.patch(
    "/companies/{company_id}/timer/prosjekter/{project_id}",
    openapi_extra=key_write("endre et prosjekt for timeregistrering"),
)
async def update_prosjekt(
    project_id: int,
    payload: UpdateProjectRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectResponse:
    """Update a project's name, code, customer, dimension link, rate, budget, or active flag.

    Only fields present in the JSON body are updated. Changing
    ``default_hourly_rate`` applies to future time entries only and never alters
    already logged hours or issued invoices.

    Refusals: 404 ``project_not_found``, ``party_not_found``, or
    ``dimension_not_found``; 409 ``duplicate_project_code``; 422
    ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    fields = payload.model_fields_set
    overview = await timer_service.update_project(
        db,
        company=context.company,
        project_id=project_id,
        code=payload.code if "code" in fields and payload.code is not None else timer_service.UNSET,
        name=payload.name if "name" in fields and payload.name is not None else timer_service.UNSET,
        party_id=payload.party_id if "party_id" in fields else timer_service.UNSET,
        dimension_value_id=payload.dimension_value_id
        if "dimension_value_id" in fields
        else timer_service.UNSET,
        default_hourly_rate=payload.default_hourly_rate
        if "default_hourly_rate" in fields and payload.default_hourly_rate is not None
        else timer_service.UNSET,
        default_tax_code=payload.default_tax_code
        if "default_tax_code" in fields and payload.default_tax_code is not None
        else timer_service.UNSET,
        budget_hours=payload.budget_hours if "budget_hours" in fields else timer_service.UNSET,
        active=payload.active
        if "active" in fields and payload.active is not None
        else timer_service.UNSET,
    )
    return _project_response(overview)


@router.delete(
    "/companies/{company_id}/timer/prosjekter/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette et prosjekt uten registreringer"),
)
async def delete_prosjekt(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> None:
    """Delete a project that has no recorded hours or rebill outlays.

    Refuses with 409 ``project_in_use`` once any time entry or rebill outlay
    references the project; deactivate the project via ``PATCH`` with
    ``{"active": false}`` instead to keep history intact.

    Refusals: 404 ``project_not_found``; 409 ``project_in_use``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await timer_service.delete_project(db, company=context.company, project_id=project_id)


# --- 1-click Bill to Draft Invoice ---------------------------------------------------


@router.post(
    "/companies/{company_id}/timer/prosjekter/{project_id}/fakturer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast fra timer og utlegg"),
)
async def fakturer_prosjekt(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
    payload: InvoiceProjectRequest | None = None,
) -> InvoiceProjectResponse:
    """Create a draft sales invoice (fakturautkast) from unbilled project hours and outlays.

    Gathers either the selected ``entry_ids`` / ``expense_ids`` or all unbilled
    billable time entries and unbilled rebill outlays on ``project_id``, builds
    invoice lines (grouped by activity and hourly rate when
    ``group_by="aktivitet"``, or one line per entry when ``group_by="linje"``),
    creates a normal ``utkast`` invoice for the project's customer, and stamps
    every included entry and outlay atomically with ``invoiced_document_id`` so
    nothing can be double-billed.

    Nothing is issued or sent automatically: review and issue the draft on
    ``/faktura/`` (or via the invoicing API). Discarding the draft frees the
    linked hours and outlays again.

    Refusals: 404 ``project_not_found``, ``time_entry_not_found``,
    ``rebill_expense_not_found``, or ``party_not_found``; 409
    ``nothing_to_invoice``, ``entry_already_invoiced``, or
    ``expense_already_invoiced``; 422 ``project_customer_required`` or
    ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or InvoiceProjectRequest()
    billed = await timer_service.bill_project_to_draft(
        db,
        company=context.company,
        project_id=project_id,
        group_by=body.group_by,
        entry_ids=body.entry_ids,
        expense_ids=body.expense_ids,
        include_expenses=body.include_expenses,
        party_id=body.party_id,
        delivery_date=body.delivery_date,
        due_date=body.due_date,
        note=body.note,
    )
    return InvoiceProjectResponse(
        company_id=billed.company_id,
        document_id=billed.document_id,
        status=billed.status,
        buyer_name=billed.buyer_name,
        project_id=billed.project_id,
        project_code=billed.project_code,
        project_name=billed.project_name,
        billed_entry_count=billed.billed_entry_count,
        billed_hours=billed.billed_hours,
        billed_expense_count=billed.billed_expense_count,
        net_total=billed.net_total,
        vat_total=billed.vat_total,
        gross_total=billed.gross_total,
        line_count=billed.line_count,
    )


# --- Time Entries (Timeregistreringer) -----------------------------------------------


@router.get("/companies/{company_id}/timer/registreringer", openapi_extra=KEY_READ)
async def list_registreringer(
    context: CurrentCompany,
    db: DbSession,
    project_id: Annotated[int | None, Query()] = None,
    fra: Annotated[date | None, Query()] = None,
    til: Annotated[date | None, Query()] = None,
    ufakturert_only: Annotated[bool, Query()] = False,
    billable_only: Annotated[bool, Query()] = False,
) -> list[TimeEntryResponse]:
    """List time entries (timeregistreringer) for the company, newest date first.

    Optional filters: ``project_id`` (404 if not in this company), date range
    ``fra`` / ``til`` (ISO ``YYYY-MM-DD``), ``ufakturert_only=true`` (entries
    not yet linked to an invoice), and ``billable_only=true``. Requires
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    entries = await timer_service.list_time_entries(
        db,
        company=context.company,
        project_id=project_id,
        date_from=fra,
        date_to=til,
        unbilled_only=ufakturert_only,
        billable_only=billable_only,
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

    ``hours`` is a decimal string strictly greater than ``0`` and at most
    ``24.00`` (two decimals). When ``hourly_rate`` is omitted, the project's
    ``default_hourly_rate`` is copied onto the entry so later rate changes on
    the project do not rewrite past hours.

    Refusals: 404 ``project_not_found``; 409 ``project_inactive``; 422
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
        hourly_rate=payload.hourly_rate,
        billable=payload.billable,
        activity=payload.activity,
        description=payload.description,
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
    """Edit an unbilled time entry's date, hours, rate, billable flag, activity, or description.

    Refuses with 409 ``entry_already_invoiced`` once the entry has been billed
    onto a draft or issued invoice.

    Refusals: 404 ``time_entry_not_found``; 409 ``entry_already_invoiced``;
    422 ``invalid_timer_data``. Requires ``ledger:write``.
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
    """Delete an unbilled time entry.

    Refuses with 409 ``entry_already_invoiced`` if the entry is linked to a
    draft or issued invoice.

    Refusals: 404 ``time_entry_not_found``; 409 ``entry_already_invoiced``.
    Requires ``ledger:write``.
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
) -> list[RebillExpenseResponse]:
    """List project outlays marked for re-invoicing (viderefakturering).

    Each item includes ``cost_amount``, ``markup_percent``, the computed
    ``billable_amount`` ex VAT, ``tax_code``, optional ``transaction_pk``
    pointing at the underlying ledger voucher, and ``invoiced_document_id``
    once billed. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await timer_service.list_rebill_expenses(
        db,
        company=context.company,
        project_id=project_id,
        unbilled_only=ufakturert_only,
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

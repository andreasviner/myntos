"""Time tracking, employee timesheets, projects, profitability, and re-invoicing endpoints.

Every route is strictly company-scoped through :data:`CurrentCompany` and uses
exact ``Decimal`` values for hours, hourly rates, internal cost rates, WIP,
profitability, outlays, and markup. Billing creates normal draft invoices in
``/faktura/``, and payroll transfer writes into draft ``utkast`` payroll runs
in ``/lonn/``, never auto-issuing or auto-posting anything.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.clock import as_utc
from myntos.domain.faktura.models import MAX_INVOICE_NOTE_LENGTH
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.timer import prosjekt as prosjekt_service
from myntos.domain.timer import self_service as timer_self_service
from myntos.domain.timer import service as timer_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.models import (
    ActiveClockIn,
    ProjectBillingType,
    ProjectRebillExpense,
    TimeEntry,
    TimeEntryKind,
)

router = APIRouter(tags=["timer"])

EntryKindLiteral = Literal["normal", "overtid_50", "overtid_100", "kveld_helg", "avspasering"]
BillingTypeLiteral = Literal["timepris", "fastpris"]


# --- Schemas: Projects, Time Entries, Rebill Outlays ---------------------------------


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
    billing_type: str
    fixed_price_amount: Decimal | None
    budget_amount_nok: Decimal | None
    parent_project_id: int | None
    parent_project_code: str | None
    progress_percent: Decimal
    active: bool
    restrict_members: bool = False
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
    billing_type: BillingTypeLiteral = ProjectBillingType.TIMEPRIS.value
    fixed_price_amount: Decimal | None = Field(default=None, ge=0)
    budget_amount_nok: Decimal | None = Field(default=None, gt=0)
    parent_project_id: int | None = None
    progress_percent: Decimal = Field(default=Decimal("0.00"), ge=0, le=100)
    active: bool = True


class UpdateProjectRequest(BaseModel):
    code: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    party_id: int | None = None
    dimension_value_id: int | None = None
    default_hourly_rate: Decimal | None = Field(default=None, ge=0)
    default_tax_code: str | None = Field(default=None, min_length=1, max_length=16)
    budget_hours: Decimal | None = Field(default=None, gt=0)
    billing_type: BillingTypeLiteral | None = None
    fixed_price_amount: Decimal | None = Field(default=None, ge=0)
    budget_amount_nok: Decimal | None = Field(default=None, gt=0)
    parent_project_id: int | None = None
    progress_percent: Decimal | None = Field(default=None, ge=0, le=100)
    active: bool | None = None


class TimeEntryResponse(BaseModel):
    id: int
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    user_id: int | None
    user_name: str | None
    employee_id: int | None
    employee_name: str | None
    worked_on: date
    started_at: datetime | None
    ended_at: datetime | None
    break_minutes: int
    hours: Decimal
    hourly_rate: Decimal
    amount: Decimal
    billable: bool
    entry_kind: str
    activity: str
    description: str
    timesheet_period_id: int | None
    payroll_run_id: int | None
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
    employee_id: int | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    break_minutes: int = Field(default=0, ge=0, le=1440)
    entry_kind: EntryKindLiteral = TimeEntryKind.NORMAL.value


class UpdateTimeEntryRequest(BaseModel):
    worked_on: date | None = None
    hours: Decimal | None = Field(default=None, gt=0, le=24)
    hourly_rate: Decimal | None = Field(default=None, ge=0)
    billable: bool | None = None
    activity: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    employee_id: int | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    break_minutes: int | None = Field(default=None, ge=0, le=1440)
    entry_kind: EntryKindLiteral | None = None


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
    include_outlay_attachments: bool = True
    party_id: int | None = None
    delivery_date: date | None = None
    due_date: date | None = None
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)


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
    attached_receipt_count: int = 0


# --- Schemas: Employee Time Settings, Stempling, Timelister, Profitability -----------


class EmployeeTimeSettingsResponse(BaseModel):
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


class UpsertEmployeeTimeSettingsRequest(BaseModel):
    normal_hours_per_week: Decimal = Field(default=Decimal("37.50"), gt=0, le=168)
    internal_cost_rate: Decimal = Field(default=Decimal("0.00"), ge=0)
    overtime_50_rate: Decimal | None = Field(default=None, ge=0)
    overtime_100_rate: Decimal | None = Field(default=None, ge=0)
    hourly_wage_rate: Decimal | None = Field(default=None, ge=0)
    flexitime_opening_hours: Decimal = Field(default=Decimal("0.00"))


class ActiveClockResponse(BaseModel):
    id: int
    company_id: int
    user_id: int | None
    employee_id: int | None
    employee_name: str | None
    project_id: int
    project_code: str
    project_name: str
    activity: str
    description: str
    billable: bool
    entry_kind: str
    started_at: datetime
    paused_at: datetime | None = None
    paused_seconds: int = 0
    elapsed_seconds: int = 0
    is_paused: bool = False


class ActiveClockStatusResponse(BaseModel):
    company_id: int
    clock: ActiveClockResponse | None


class StartClockRequest(BaseModel):
    project_id: int
    activity: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    billable: bool = True
    employee_id: int | None = None
    entry_kind: EntryKindLiteral = TimeEntryKind.NORMAL.value
    started_at: datetime | None = None


class StopClockRequest(BaseModel):
    clock_id: int | None = None
    employee_id: int | None = None
    break_minutes: int = Field(default=0, ge=0, le=1440)
    ended_at: datetime | None = None
    activity: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    billable: bool | None = None
    entry_kind: EntryKindLiteral | None = None
    hourly_rate: Decimal | None = Field(default=None, ge=0)


class TimesheetHoursBreakdownResponse(BaseModel):
    total_worked_hours: Decimal
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    entry_count: int


class TimesheetPeriodResponse(BaseModel):
    id: int
    company_id: int
    employee_id: int | None
    user_id: int | None = None
    employee_name: str
    period_start: date
    period_end: date
    status: str
    submitted_at: datetime | None
    submitted_by_user_id: int | None
    submitted_by_name: str | None
    approved_at: datetime | None
    approved_by_user_id: int | None
    approved_by_name: str | None
    rejection_reason: str | None
    payroll_run_id: int | None
    created_at: datetime
    hours: TimesheetHoursBreakdownResponse


class SubmitTimesheetPeriodRequest(BaseModel):
    employee_id: int
    period_start: date
    period_end: date


class RejectTimesheetPeriodRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class TransferTimesheetToPayrollRequest(BaseModel):
    payroll_run_id: int | None = None
    year: int | None = Field(default=None, ge=2020, le=2100)
    month: int | None = Field(default=None, ge=1, le=12)
    include_normal_hours: bool | None = None


class TransferredVariableLineResponse(BaseModel):
    kind: str
    description: str
    hours: Decimal
    rate: Decimal
    amount: Decimal


class TransferTimesheetToPayrollResponse(BaseModel):
    company_id: int
    period_id: int
    employee_id: int
    employee_name: str
    payroll_run_id: int
    payroll_period: str
    created_new_draft: bool
    transferred_entry_count: int
    variable_lines: list[TransferredVariableLineResponse]
    total_transferred_amount: Decimal


class WeeklyDayResponse(BaseModel):
    worked_on: date
    weekday_index: int
    expected_hours: Decimal
    normal_hours: Decimal
    overtime_50_hours: Decimal
    overtime_100_hours: Decimal
    evening_weekend_hours: Decimal
    avspasering_hours: Decimal
    total_worked_hours: Decimal
    flex_delta_hours: Decimal
    entries: list[TimeEntryResponse]


class WeeklyTimesheetResponse(BaseModel):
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
    period: TimesheetPeriodResponse | None
    days: list[WeeklyDayResponse]


class MilestoneInvoiceItemResponse(BaseModel):
    id: int
    sales_document_id: int
    document_number: str | None
    status: str
    description: str
    percent_billed: Decimal | None
    amount_nok: Decimal
    created_at: datetime


class ProjectProfitabilityResponse(BaseModel):
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    party_id: int | None
    party_name: str | None
    billing_type: str
    active: bool
    parent_project_id: int | None
    parent_project_code: str | None
    sub_project_count: int
    included_project_ids: list[int]
    fixed_price_amount: Decimal | None
    progress_percent: Decimal
    budget_hours: Decimal | None
    budget_hours_remaining: Decimal | None
    budget_amount_nok: Decimal | None
    budget_nok_remaining: Decimal | None
    total_hours: Decimal
    billable_hours: Decimal
    unbilled_hours: Decimal
    billed_hours: Decimal
    billed_revenue_nok: Decimal
    draft_billed_nok: Decimal
    unbilled_wip_nok: Decimal
    total_revenue_nok: Decimal
    internal_labor_cost_nok: Decimal
    rebill_expenses_cost_nok: Decimal
    gl_dimension_expenses_nok: Decimal
    direct_expenses_nok: Decimal
    total_cost_nok: Decimal
    gross_margin_nok: Decimal
    gross_margin_percent: Decimal | None
    remaining_contract_value_nok: Decimal | None
    milestone_invoices: list[MilestoneInvoiceItemResponse]


class BillMilestoneRequest(BaseModel):
    percent: Decimal | None = Field(default=None, gt=0, le=100)
    amount_nok: Decimal | None = Field(default=None, gt=0)
    description: str | None = Field(default=None, max_length=500)
    party_id: int | None = None
    delivery_date: date | None = None
    due_date: date | None = None
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    update_progress: bool = False
    allow_exceed_contract: bool = False


class BillMilestoneResponse(BaseModel):
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    milestone_id: int
    document_id: int
    status: str
    buyer_name: str
    description: str
    percent_billed: Decimal | None
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    remaining_contract_value_nok: Decimal
    progress_percent: Decimal


# --- Serializers ---------------------------------------------------------------------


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
        billing_type=project.billing_type,
        fixed_price_amount=project.fixed_price_amount,
        budget_amount_nok=project.budget_amount_nok,
        parent_project_id=project.parent_project_id,
        parent_project_code=(
            project.parent_project.code if project.parent_project is not None else None
        ),
        progress_percent=project.progress_percent,
        active=project.active,
        restrict_members=bool(project.restrict_members),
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
        employee_id=entry.employee_id,
        employee_name=entry.employee.full_name if entry.employee is not None else None,
        worked_on=entry.worked_on,
        started_at=as_utc(entry.started_at) if entry.started_at is not None else None,
        ended_at=as_utc(entry.ended_at) if entry.ended_at is not None else None,
        break_minutes=entry.break_minutes,
        hours=entry.hours,
        hourly_rate=entry.hourly_rate,
        amount=timer_service.compute_entry_amount(entry.hours, entry.hourly_rate),
        billable=entry.billable,
        entry_kind=entry.entry_kind,
        activity=entry.activity,
        description=entry.description,
        timesheet_period_id=entry.timesheet_period_id,
        payroll_run_id=entry.payroll_run_id,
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


def _settings_response(
    view: timelister_service.EmployeeTimeSettingsView,
) -> EmployeeTimeSettingsResponse:
    return EmployeeTimeSettingsResponse(
        company_id=view.company_id,
        employee_id=view.employee_id,
        employee_name=view.employee_name,
        normal_hours_per_week=view.normal_hours_per_week,
        internal_cost_rate=view.internal_cost_rate,
        overtime_50_rate=view.overtime_50_rate,
        overtime_100_rate=view.overtime_100_rate,
        hourly_wage_rate=view.hourly_wage_rate,
        flexitime_opening_hours=view.flexitime_opening_hours,
        is_persisted=view.is_persisted,
        updated_at=view.updated_at,
    )


def _clock_response(clock: ActiveClockIn) -> ActiveClockResponse:
    return ActiveClockResponse(
        id=clock.id,
        company_id=clock.company_id,
        user_id=clock.user_id,
        employee_id=clock.employee_id,
        employee_name=clock.employee.full_name if clock.employee is not None else None,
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


def _period_response(
    overview: timelister_service.TimesheetPeriodOverview,
) -> TimesheetPeriodResponse:
    p = overview.period
    return TimesheetPeriodResponse(
        id=p.id,
        company_id=p.company_id,
        employee_id=p.employee_id,
        user_id=p.user_id,
        employee_name=overview.employee_name,
        period_start=p.period_start,
        period_end=p.period_end,
        status=p.status,
        submitted_at=as_utc(p.submitted_at) if p.submitted_at is not None else None,
        submitted_by_user_id=p.submitted_by_user_id,
        submitted_by_name=overview.submitted_by_name,
        approved_at=as_utc(p.approved_at) if p.approved_at is not None else None,
        approved_by_user_id=p.approved_by_user_id,
        approved_by_name=overview.approved_by_name,
        rejection_reason=p.rejection_reason,
        payroll_run_id=p.payroll_run_id,
        created_at=as_utc(p.created_at),
        hours=TimesheetHoursBreakdownResponse(
            total_worked_hours=overview.hours.total_worked_hours,
            normal_hours=overview.hours.normal_hours,
            overtime_50_hours=overview.hours.overtime_50_hours,
            overtime_100_hours=overview.hours.overtime_100_hours,
            evening_weekend_hours=overview.hours.evening_weekend_hours,
            avspasering_hours=overview.hours.avspasering_hours,
            entry_count=overview.hours.entry_count,
        ),
    )


def _profitability_response(
    prof: prosjekt_service.ProjectProfitability,
) -> ProjectProfitabilityResponse:
    return ProjectProfitabilityResponse(
        company_id=prof.company_id,
        project_id=prof.project_id,
        project_code=prof.project_code,
        project_name=prof.project_name,
        party_id=prof.party_id,
        party_name=prof.party_name,
        billing_type=prof.billing_type,
        active=prof.active,
        parent_project_id=prof.parent_project_id,
        parent_project_code=prof.parent_project_code,
        sub_project_count=prof.sub_project_count,
        included_project_ids=list(prof.included_project_ids),
        fixed_price_amount=prof.fixed_price_amount,
        progress_percent=prof.progress_percent,
        budget_hours=prof.budget_hours,
        budget_hours_remaining=prof.budget_hours_remaining,
        budget_amount_nok=prof.budget_amount_nok,
        budget_nok_remaining=prof.budget_nok_remaining,
        total_hours=prof.total_hours,
        billable_hours=prof.billable_hours,
        unbilled_hours=prof.unbilled_hours,
        billed_hours=prof.billed_hours,
        billed_revenue_nok=prof.billed_revenue_nok,
        draft_billed_nok=prof.draft_billed_nok,
        unbilled_wip_nok=prof.unbilled_wip_nok,
        total_revenue_nok=prof.total_revenue_nok,
        internal_labor_cost_nok=prof.internal_labor_cost_nok,
        rebill_expenses_cost_nok=prof.rebill_expenses_cost_nok,
        gl_dimension_expenses_nok=prof.gl_dimension_expenses_nok,
        direct_expenses_nok=prof.direct_expenses_nok,
        total_cost_nok=prof.total_cost_nok,
        gross_margin_nok=prof.gross_margin_nok,
        gross_margin_percent=prof.gross_margin_percent,
        remaining_contract_value_nok=prof.remaining_contract_value_nok,
        milestone_invoices=[
            MilestoneInvoiceItemResponse(
                id=m.id,
                sales_document_id=m.sales_document_id,
                document_number=m.document_number,
                status=m.status,
                description=m.description,
                percent_billed=m.percent_billed,
                amount_nok=m.amount_nok,
                created_at=m.created_at,
            )
            for m in prof.milestone_invoices
        ],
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
    accounting dimension link (``dimension_value_id``), billing mode
    (``timepris`` or ``fastpris``), fixed-price contract amount, NOK cost
    budget, optional parent project link for sub-projects, completion progress
    percentage, default hourly rate in NOK ex VAT, default sales VAT code,
    optional hour budget, and a derived ``summary`` with total hours, billable
    hours, unbilled hours, billed hours, unbilled amount, remaining budget
    hours, and unbilled rebill outlays.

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
    """Create a project (prosjekt) for tracking hours, profitability, budgets, and customer billing.

    Changes nothing in the general ledger. ``code`` is unique per company and
    auto-generated (``P-001``, ``P-002``, ...) when omitted. ``party_id`` must
    name a customer (``kunde``) in this company when supplied,
    ``dimension_value_id`` optionally ties the project to a SAF-T analysis
    dimension value in this company (allowing posted GL cost vouchers tagged
    with that dimension to feed into project profitability), and
    ``parent_project_id`` optionally nests this project under a parent project.
    Set ``billing_type="fastpris"`` with ``fixed_price_amount`` and
    ``progress_percent`` for Norwegian fixed-price project accounting (NRS 2)
    and ``a-konto`` milestone invoicing.

    Refusals: 404 ``party_not_found``, ``dimension_not_found``, or
    ``project_not_found`` when a linked record is not in this company; 409
    ``duplicate_project_code`` when ``code`` is already taken; 422
    ``invalid_timer_data`` for invalid rate, budget, billing type, tax code,
    or a non-customer party. Requires ``ledger:write``.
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
        billing_type=payload.billing_type,
        fixed_price_amount=payload.fixed_price_amount,
        budget_amount_nok=payload.budget_amount_nok,
        parent_project_id=payload.parent_project_id,
        progress_percent=payload.progress_percent,
        active=payload.active,
    )
    return _project_response(overview)


@router.get(
    "/companies/{company_id}/timer/prosjekter/lonnsomhet.csv",
    summary="Export project profitability report (CSV)",
    openapi_extra=KEY_READ,
)
async def export_prosjekt_lonnsomhet_csv(
    context: CurrentCompany,
    db: DbSession,
    active_only: Annotated[bool, Query()] = False,
) -> Response:
    """Download the company's project profitability report (prosjektregnskap) as Norwegian CSV.

    Exports every project (or only active projects with ``active_only=true``)
    as UTF-8 with BOM, semicolon (``;``) delimiters, and comma decimals ready
    for Norwegian Microsoft Excel. Columns cover billing type, fixed price,
    progress %, hours, issued revenue, draft invoices, unbilled WIP (opptjent
    ikke fakturert), internal labor cost, direct expenses (rebill outlays plus
    posted GL expenses on the linked dimension), gross margin
    (dekningsbidrag), gross margin % (dekningsgrad), and NOK cost budget
    remaining. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await prosjekt_service.list_projects_profitability(
        db, company=context.company, active_only=active_only
    )
    content = prosjekt_service.render_project_profitability_csv(context.company, rows)
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename="prosjektlonnsomhet.csv",
        fallback="prosjektlonnsomhet.csv",
        extra_headers={"Cache-Control": "private, no-store"},
    )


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


@router.get(
    "/companies/{company_id}/timer/prosjekter/{project_id}/lonnsomhet",
    summary="Get project profitability and WIP",
    openapi_extra=KEY_READ,
)
async def get_prosjekt_lonnsomhet(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
    include_subprojects: Annotated[bool, Query()] = False,
) -> ProjectProfitabilityResponse:
    """Compute live Norwegian project profitability (prosjektregnskap), WIP, and gross margin.

    Combines exact ``Decimal`` revenue and costs:
    - ``billed_revenue_nok``: net NOK sum of issued sales invoices linked via
      billed time entries, rebill outlays, or fixed-price ``a-konto``
      milestones (minus any issued credit notes).
    - ``unbilled_wip_nok`` (opptjent ikke fakturert): for ``timepris``,
      unbilled billable hours plus unbilled rebill outlays with markup; for
      ``fastpris``, ``fixed_price_amount * progress_percent / 100 -
      billed_revenue_nok`` plus any unbilled outlays (negative when billed
      ahead of progress / forskuddsfakturert).
    - ``internal_labor_cost_nok``: all logged hours valued at each employee's
      ``internal_cost_rate`` from ``employee_time_settings``.
    - ``direct_expenses_nok``: rebill outlay cost amounts plus posted GL
      expense lines (``AccountType.KOSTNAD``) tagged with the project's
      ``dimension_value_id`` (excluding vouchers already linked as rebill
      outlays so costs are never double-counted).
    - ``gross_margin_nok`` (dekningsbidrag), ``gross_margin_percent``
      (dekningsgrad %), and ``budget_nok_remaining`` (cost budget minus total
      cost).

    Pass ``include_subprojects=true`` to consolidate child projects under
    ``project_id``. Refusals: 404 ``project_not_found``. Requires
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    prof = await prosjekt_service.project_profitability(
        db,
        company=context.company,
        project_id=project_id,
        include_subprojects=include_subprojects,
    )
    return _profitability_response(prof)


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
    """Update a project's metadata, billing type, fixed price, budgets, progress, or active flag.

    Only fields present in the JSON body are updated. Changing
    ``default_hourly_rate`` applies to future time entries only and never alters
    already logged hours or issued invoices.

    Refusals: 404 ``project_not_found``, ``party_not_found``, or
    ``dimension_not_found``; 409 ``duplicate_project_code``; 422
    ``invalid_timer_data`` (including circular ``parent_project_id``). Requires
    ``ledger:write``.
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
        billing_type=payload.billing_type
        if "billing_type" in fields and payload.billing_type is not None
        else timer_service.UNSET,
        fixed_price_amount=payload.fixed_price_amount
        if "fixed_price_amount" in fields
        else timer_service.UNSET,
        budget_amount_nok=payload.budget_amount_nok
        if "budget_amount_nok" in fields
        else timer_service.UNSET,
        parent_project_id=payload.parent_project_id
        if "parent_project_id" in fields
        else timer_service.UNSET,
        progress_percent=payload.progress_percent
        if "progress_percent" in fields and payload.progress_percent is not None
        else timer_service.UNSET,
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
    """Delete a project that has no recorded hours, outlays, milestones, clocks, or sub-projects.

    Refuses with 409 ``project_in_use`` once any time entry, rebill outlay,
    a-konto milestone, active clock, or child project references this project;
    deactivate the project via ``PATCH`` with ``{"active": false}`` instead to
    keep history intact.

    Refusals: 404 ``project_not_found``; 409 ``project_in_use``. Requires
    ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await timer_service.delete_project(db, company=context.company, project_id=project_id)


# --- 1-click Bill to Draft Invoice & Fixed-Price A-konto -----------------------------


@router.post(
    "/companies/{company_id}/timer/prosjekter/{project_id}/fakturer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette fakturautkast fra timer og utlegg"),
)
async def fakturer_prosjekt(
    project_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: InvoiceProjectRequest | None = None,
) -> InvoiceProjectResponse:
    """Create a draft sales invoice (fakturautkast) from unbilled project hours and outlays.

    Gathers either the selected ``entry_ids`` / ``expense_ids`` or all unbilled
    billable time entries and unbilled rebill outlays on ``project_id``, builds
    invoice lines (grouped by activity and hourly rate when
    ``group_by="aktivitet"``, or one line per entry when ``group_by="linje"``),
    creates a normal ``utkast`` invoice for the project's customer, copies any
    EHF-compatible receipt attachments from linked outlay vouchers when
    ``include_outlay_attachments=true``, and stamps every included entry and
    outlay atomically with ``invoiced_document_id`` so nothing can be
    double-billed.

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
        storage=storage,
        include_outlay_attachments=body.include_outlay_attachments,
        uploaded_by_user_id=user.id,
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
        attached_receipt_count=billed.attached_receipt_count,
    )


@router.post(
    "/companies/{company_id}/timer/prosjekter/{project_id}/akonto-faktura",
    status_code=status.HTTP_201_CREATED,
    summary="Create draft a-konto milestone invoice",
    openapi_extra=key_write("opprette utkast til a-konto faktura for fastprisprosjekt"),
)
async def fakturer_prosjekt_akonto(
    project_id: int,
    payload: BillMilestoneRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> BillMilestoneResponse:
    """Create a draft ``a-konto`` milestone sales invoice for a fixed-price project.

    Pass either ``percent`` (percentage of ``fixed_price_amount``) or an
    explicit net NOK ``amount_nok`` ex VAT (mutually exclusive). Myntos checks
    existing draft and issued milestone invoices on the project (net of issued
    credit notes) and refuses with 422 ``milestone_exceeds_contract`` if the
    new milestone would exceed the remaining contract value, unless
    ``allow_exceed_contract=true`` is passed explicitly.

    Creates a normal ``utkast`` invoice in ``/faktura/`` without issuing or
    sending anything; deleting an unissued draft releases the milestone
    contract value automatically. Set ``update_progress=true`` to advance
    ``progress_percent`` to match cumulative billed contract share.

    Refusals: 404 ``project_not_found`` or ``party_not_found``; 422
    ``project_customer_required``, ``milestone_exceeds_contract``, or
    ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await prosjekt_service.bill_fixed_price_milestone(
        db,
        company=context.company,
        user=user,
        project_id=project_id,
        percent=payload.percent,
        amount_nok=payload.amount_nok,
        description=payload.description,
        party_id=payload.party_id,
        delivery_date=payload.delivery_date,
        due_date=payload.due_date,
        note=payload.note,
        update_progress=payload.update_progress,
        allow_exceed_contract=payload.allow_exceed_contract,
    )
    return BillMilestoneResponse(
        company_id=result.company_id,
        project_id=result.project_id,
        project_code=result.project_code,
        project_name=result.project_name,
        milestone_id=result.milestone_id,
        document_id=result.document_id,
        status=result.status,
        buyer_name=result.buyer_name,
        description=result.description,
        percent_billed=result.percent_billed,
        net_total=result.net_total,
        vat_total=result.vat_total,
        gross_total=result.gross_total,
        remaining_contract_value_nok=result.remaining_contract_value_nok,
        progress_percent=result.progress_percent,
    )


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

    Subtracts ``break_minutes`` from the elapsed duration and rounds the exact
    ``Decimal`` hours half-up to 2 decimal places (minimum ``0.01`` h for a
    brief positive session, maximum ``24.00`` h). Refuses with 409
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
) -> list[TimesheetPeriodResponse]:
    """List submitted, approved, rejected, and payroll-transferred timesheet periods.

    Optional query filters: ``employee_id``, ``status`` (``utkast``,
    ``innsendt``, ``godkjent``, ``avvist``, ``overfort_lonn``), ``fra``, and
    ``til`` (ISO dates). Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await timelister_service.list_timesheet_periods(
        db,
        company=context.company,
        employee_id=employee_id,
        status_filter=status_filter,
        date_from=fra,
        date_to=til,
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
    adjusts flexitime only). Pass ``payroll_run_id`` to append to an existing
    ``utkast`` payroll run and recalculate withholding tax, feriepenger, OTP,
    and AGA, or omit ``payroll_run_id`` (optionally supplying ``year`` /
    ``month``) to create a new draft payroll run.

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
) -> list[TimeEntryResponse]:
    """List time entries (timeregistreringer) for the company, newest date first.

    Optional filters: ``project_id`` (404 if not in this company),
    ``employee_id`` (404 if not in this company), ``entry_kind`` (``normal``,
    ``overtid_50``, ``overtid_100``, ``kveld_helg``, ``avspasering``), date
    range ``fra`` / ``til`` (ISO ``YYYY-MM-DD``), ``ufakturert_only=true``
    (entries not yet linked to an invoice), and ``billable_only=true``.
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
    the project do not rewrite past hours. Optionally attach ``employee_id``,
    ``entry_kind`` (``normal``, ``overtid_50``, ``overtid_100``,
    ``kveld_helg``, ``avspasering``), ``started_at`` / ``ended_at``, and
    ``break_minutes`` for employee timesheets and project labor costing.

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


# --- Project Member Access, Activity Presets, Team Overview & Bulk Approve -----------


class ProjectMemberResponse(BaseModel):
    user_id: int
    full_name: str
    email: str
    role: str


class ProjectAccessResponse(BaseModel):
    company_id: int
    project_id: int
    project_code: str
    project_name: str
    restrict_members: bool
    members: list[ProjectMemberResponse]


class SetProjectAccessRequest(BaseModel):
    restrict_members: bool
    user_ids: list[int] = Field(default_factory=list, max_length=500)


class ActivityPresetResponse(BaseModel):
    id: int
    company_id: int
    project_id: int | None
    name: str
    default_billable: bool
    sort_order: int
    active: bool


class CreateActivityPresetRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    project_id: int | None = None
    default_billable: bool = True
    sort_order: int = Field(default=0, ge=0, le=9999)


class BulkApprovePeriodsRequest(BaseModel):
    period_ids: list[int] = Field(min_length=1, max_length=100)


class TeamMemberWeekResponse(BaseModel):
    user_id: int | None
    employee_id: int | None
    full_name: str
    email: str | None
    role: str | None
    normal_hours_per_week: Decimal
    total_worked_hours: Decimal
    normal_hours: Decimal
    overtime_hours: Decimal
    avspasering_hours: Decimal
    period_id: int | None
    period_status: str


class TeamWeeklyOverviewResponse(BaseModel):
    company_id: int
    iso_year: int
    iso_week: int
    week_start: date
    week_end: date
    submitted_count: int
    approved_count: int
    missing_count: int
    total_hours: Decimal
    members: list[TeamMemberWeekResponse]


@router.get(
    "/companies/{company_id}/timer/prosjekter/{project_id}/medlemmer",
    summary="List project member access restrictions (human-only)",
)
async def get_prosjekt_medlemmer(
    project_id: int,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectAccessResponse:
    """Read whether ``project_id`` restricts time logging to specific company members.

    When ``restrict_members`` is false (default), every active member and
    ``ansatt`` user in the company can log hours on the project. When true,
    only users in ``members`` (plus admins and owners) see the project on
    ``timelister.myntos.no``. Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    view = await timer_self_service.get_project_access(
        db, company=context.company, project_id=project_id
    )
    return ProjectAccessResponse(
        company_id=view.company_id,
        project_id=view.project_id,
        project_code=view.project_code,
        project_name=view.project_name,
        restrict_members=view.restrict_members,
        members=[
            ProjectMemberResponse(
                user_id=m.user_id,
                full_name=m.full_name,
                email=m.email,
                role=m.role,
            )
            for m in view.members
        ],
    )


@router.put(
    "/companies/{company_id}/timer/prosjekter/{project_id}/medlemmer",
    summary="Update project member access restrictions (human-only)",
)
async def set_prosjekt_medlemmer(
    project_id: int,
    payload: SetProjectAccessRequest,
    context: CurrentCompany,
    db: DbSession,
) -> ProjectAccessResponse:
    """Configure which company members may see and log hours on ``project_id``.

    Every supplied ``user_id`` must hold a membership in this company (422
    ``invalid_timer_data`` otherwise). Refusals: 404 ``project_not_found``;
    422 ``invalid_timer_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    view = await timer_self_service.set_project_access(
        db,
        company=context.company,
        project_id=project_id,
        restrict_members=payload.restrict_members,
        user_ids=payload.user_ids,
    )
    return ProjectAccessResponse(
        company_id=view.company_id,
        project_id=view.project_id,
        project_code=view.project_code,
        project_name=view.project_name,
        restrict_members=view.restrict_members,
        members=[
            ProjectMemberResponse(
                user_id=m.user_id,
                full_name=m.full_name,
                email=m.email,
                role=m.role,
            )
            for m in view.members
        ],
    )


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
        members=[
            TeamMemberWeekResponse(
                user_id=m.user_id,
                employee_id=m.employee_id,
                full_name=m.full_name,
                email=m.email,
                role=m.role,
                normal_hours_per_week=m.normal_hours_per_week,
                total_worked_hours=m.total_worked_hours,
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

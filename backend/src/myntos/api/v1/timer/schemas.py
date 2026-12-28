"""Pydantic request and response schemas for time tracking, projects, and timesheets."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from myntos.domain.faktura.models import MAX_INVOICE_NOTE_LENGTH
from myntos.domain.timer.models import ProjectBillingType, TimeEntryKind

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
    total_duration_seconds: int = 0
    total_duration_display: str = "0 t 00 min"
    billable_duration_seconds: int = 0
    unbilled_duration_seconds: int = 0
    billed_duration_seconds: int = 0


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
    duration_seconds: int
    duration_minutes: int | None
    duration_display: str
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
    hours: Decimal | None = Field(default=None, gt=0, le=24)
    duration: str | None = Field(default=None, max_length=16)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)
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
    duration: str | None = Field(default=None, max_length=16)
    duration_minutes: int | None = Field(default=None, ge=1, le=1440)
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
    entry_ids: list[int] | None = Field(default=None, max_length=2000)
    expense_ids: list[int] | None = Field(default=None, max_length=500)
    date_from: date | None = None
    date_to: date | None = None
    include_expenses: bool = True
    include_outlay_attachments: bool = True
    party_id: int | None = None
    delivery_date: date | None = None
    due_date: date | None = None
    currency_code: str = Field(default="NOK", min_length=3, max_length=3)
    exchange_rate: Decimal | None = Field(default=None, gt=0)
    language: Literal["nb", "en"] | None = None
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
    billed_duration_seconds: int = 0
    billed_duration_display: str = "0 t 00 min"
    billed_expense_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    line_count: int
    attached_receipt_count: int = 0
    currency_code: str = "NOK"
    exchange_rate: Decimal | None = None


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
    total_worked_duration_seconds: int = 0
    total_worked_duration_display: str = "0 t 00 min"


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
    total_worked_duration_seconds: int = 0
    total_worked_duration_display: str = "0 t 00 min"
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


class ProjectAccountBreakdownResponse(BaseModel):
    account_number: str
    account_name: str
    account_type: Literal["inntekt", "kostnad"]
    amount_nok: Decimal
    voucher_count: int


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
    total_duration_seconds: int = 0
    total_duration_display: str = "0 t 00 min"
    billable_duration_seconds: int = 0
    unbilled_duration_seconds: int = 0
    billed_duration_seconds: int = 0
    billed_revenue_nok: Decimal
    draft_billed_nok: Decimal
    gl_dimension_revenue_nok: Decimal = Decimal("0.00")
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
    gl_revenue_total_nok: Decimal = Decimal("0.00")
    gl_cost_total_nok: Decimal = Decimal("0.00")
    gl_result_nok: Decimal = Decimal("0.00")
    accounts: list[ProjectAccountBreakdownResponse] = Field(default_factory=list)
    available_years: list[int] = Field(default_factory=list)
    year: int | None = None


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


# --- Schemas: Project Member Access, Activity Presets, Team Overview -----------------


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
    total_worked_duration_seconds: int = 0
    total_worked_duration_display: str = "0 t 00 min"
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
    total_duration_seconds: int = 0
    total_duration_display: str = "0 t 00 min"
    members: list[TeamMemberWeekResponse]

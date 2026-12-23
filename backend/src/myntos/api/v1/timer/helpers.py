"""Shared response serializers for time tracking, projects, and timesheets."""

from __future__ import annotations

from myntos.core.clock import as_utc
from myntos.domain.timer import prosjekt as prosjekt_service
from myntos.domain.timer import service as timer_service
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.duration import format_duration, seconds_to_exact_minutes
from myntos.domain.timer.models import ActiveClockIn, ProjectRebillExpense, TimeEntry

from .schemas import (
    ActiveClockResponse,
    EmployeeTimeSettingsResponse,
    MilestoneInvoiceItemResponse,
    ProjectAccountBreakdownResponse,
    ProjectProfitabilityResponse,
    ProjectResponse,
    ProjectSummaryResponse,
    RebillExpenseResponse,
    TimeEntryResponse,
    TimesheetHoursBreakdownResponse,
    TimesheetPeriodResponse,
)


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
            total_duration_seconds=summary.total_duration_seconds,
            total_duration_display=format_duration(summary.total_duration_seconds),
            billable_duration_seconds=summary.billable_duration_seconds,
            unbilled_duration_seconds=summary.unbilled_duration_seconds,
            billed_duration_seconds=summary.billed_duration_seconds,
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
        duration_seconds=entry.duration_seconds,
        duration_minutes=seconds_to_exact_minutes(entry.duration_seconds),
        duration_display=format_duration(entry.duration_seconds),
        hourly_rate=entry.hourly_rate,
        amount=timer_service.compute_entry_amount_exact(entry),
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
            total_worked_duration_seconds=overview.hours.total_worked_duration_seconds,
            total_worked_duration_display=format_duration(
                overview.hours.total_worked_duration_seconds
            ),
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
        total_duration_seconds=prof.total_duration_seconds,
        total_duration_display=format_duration(prof.total_duration_seconds),
        billable_duration_seconds=prof.billable_duration_seconds,
        unbilled_duration_seconds=prof.unbilled_duration_seconds,
        billed_duration_seconds=prof.billed_duration_seconds,
        billed_revenue_nok=prof.billed_revenue_nok,
        draft_billed_nok=prof.draft_billed_nok,
        gl_dimension_revenue_nok=prof.gl_dimension_revenue_nok,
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
        gl_revenue_total_nok=prof.gl_revenue_total_nok,
        gl_cost_total_nok=prof.gl_cost_total_nok,
        gl_result_nok=prof.gl_result_nok,
        accounts=[
            ProjectAccountBreakdownResponse(
                account_number=row.account_number,
                account_name=row.account_name,
                account_type="inntekt" if row.account_type == "inntekt" else "kostnad",
                amount_nok=row.amount_nok,
                voucher_count=row.voucher_count,
            )
            for row in prof.accounts
        ],
        available_years=list(prof.available_years),
        year=prof.year,
    )

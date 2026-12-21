"""Time tracking, employee timesheets, projects, and re-invoicing models.

Strictly company-scoped tables:

1. :class:`Project` (``time_project``): billable or internal project with
   optional customer link (``party_id``), optional accounting dimension link
   (``dimension_value_id``), billing mode (``timepris`` / ``fastpris``),
   fixed-price contract value, NOK cost budget, sub-project parent link,
   percentage-of-completion progress, default hourly rate, default sales VAT
   code, and optional hour budget.
2. :class:`TimeEntry` (``time_entry``): daily hours logged against a project
   with an explicit ``Decimal`` hourly rate, billable flag, optional employee
   link, start/end timestamps, break minutes, entry kind (normal, overtime,
   evening/weekend, avspasering), timesheet period lock, and payroll run stamp.
3. :class:`ProjectRebillExpense` (``project_rebill_expense``): billable outlay
   optionally tied to a posted ``gl_transaction``, carrying a cost amount and
   percentage markup for re-invoicing alongside hours.
4. :class:`EmployeeTimeSettings` (``employee_time_settings``): per-employee
   weekly normal hours, internal cost rate for project profitability, hourly
   wage and overtime rates for payroll transfer, and opening flexitime balance.
5. :class:`ActiveClockIn` (``time_active_clock``): live stopwatch (stempling)
   that stops and persists a rounded ``Decimal`` :class:`TimeEntry`.
6. :class:`TimesheetPeriod` (``timesheet_period``): employee timesheet period
   workflow (utkast -> innsendt -> godkjent / avvist -> overfort_lonn) with
   entry locking and atomic payroll transfer tracking.
7. :class:`ProjectMilestoneInvoice` (``time_project_milestone``): links draft
   and issued ``a-konto`` milestone invoices back to fixed-price projects;
   ``ON DELETE CASCADE`` on ``sales_document.id`` releases contract value
   automatically if an unissued draft is discarded.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, Company, DimensionValue, Party
from myntos.domain.lonn.models import Employee

# Exact decimal hours (e.g. 7.50, 0.25) and project hour budgets.
HOURS = Numeric(10, 2)

# Markup percentage (e.g. 15.00 means +15 %). Stored as percentage points so
# callers and UI display match directly without scaling ambiguity.
MARKUP_PERCENT = Numeric(9, 2)

# Percentage 0.00..100.00 (e.g. project completion progress or a-konto milestone %).
PERCENT_100 = Numeric(5, 2)


class ProjectBillingType(enum.StrEnum):
    """How a project earns and bills revenue."""

    TIMEPRIS = "timepris"
    FASTPRIS = "fastpris"


class TimeEntryKind(enum.StrEnum):
    """Classification of logged employee time for flexitime and payroll transfer."""

    NORMAL = "normal"
    OVERTID_50 = "overtid_50"
    OVERTID_100 = "overtid_100"
    KVELD_HELG = "kveld_helg"
    AVSPASERING = "avspasering"


class TimesheetStatus(enum.StrEnum):
    """Lifecycle status of an employee timesheet period."""

    UTKAST = "utkast"
    INNSENDT = "innsendt"
    GODKJENT = "godkjent"
    AVVIST = "avvist"
    OVERFORT_LONN = "overfort_lonn"


VALID_BILLING_TYPES: frozenset[str] = frozenset(item.value for item in ProjectBillingType)
VALID_ENTRY_KINDS: frozenset[str] = frozenset(item.value for item in TimeEntryKind)
VALID_TIMESHEET_STATUSES: frozenset[str] = frozenset(item.value for item in TimesheetStatus)
LOCKED_TIMESHEET_STATUSES: frozenset[str] = frozenset(
    {TimesheetStatus.GODKJENT.value, TimesheetStatus.OVERFORT_LONN.value}
)


class Project(Base):
    """One project tracked for hours, budgets, profitability, and customer billing."""

    __tablename__ = "time_project"
    __table_args__ = (
        UniqueConstraint("company_id", "code", name="uq_time_project_company_id"),
        CheckConstraint("default_hourly_rate >= 0", name="rate_non_negative"),
        CheckConstraint("budget_hours IS NULL OR budget_hours > 0", name="budget_positive"),
        CheckConstraint("billing_type IN ('timepris', 'fastpris')", name="billing_type"),
        CheckConstraint(
            "fixed_price_amount IS NULL OR fixed_price_amount >= 0",
            name="fixed_price_nn",
        ),
        CheckConstraint(
            "budget_amount_nok IS NULL OR budget_amount_nok > 0",
            name="budget_nok_pos",
        ),
        CheckConstraint(
            "progress_percent >= 0 AND progress_percent <= 100",
            name="progress_pct",
        ),
        CheckConstraint(
            "parent_project_id IS NULL OR parent_project_id <> id",
            name="parent_not_self",
        ),
        Index("ix_time_project_company_active", "company_id", "active"),
        Index("ix_time_project_parent", "parent_project_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(255))
    # Optional customer (PartyType.KUNDE) billed when creating a draft invoice.
    party_id: Mapped[int | None] = mapped_column(ForeignKey("party.id", ondelete="SET NULL"))
    # Optional link to an accounting dimension value (avdeling / prosjekt) in
    # the same company so tracked projects align with SAF-T analysis dimensions.
    dimension_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("dimension_value.id", ondelete="SET NULL")
    )
    default_hourly_rate: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    default_tax_code: Mapped[str] = mapped_column(String(16), default="3")
    budget_hours: Mapped[Decimal | None] = mapped_column(HOURS)
    billing_type: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=ProjectBillingType.TIMEPRIS.value,
        server_default=ProjectBillingType.TIMEPRIS.value,
    )
    fixed_price_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    budget_amount_nok: Mapped[Decimal | None] = mapped_column(MONEY)
    parent_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("time_project.id", ondelete="SET NULL", name="fk_time_project_parent")
    )
    progress_percent: Mapped[Decimal] = mapped_column(
        PERCENT_100,
        nullable=False,
        default=Decimal("0.00"),
        server_default="0.00",
    )
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # When True, only users listed in ``time_project_member`` (plus admins and
    # owners) may see and log hours against this project in timelister.myntos.no.
    restrict_members: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    company: Mapped[Company] = relationship()
    party: Mapped[Party | None] = relationship()
    dimension_value: Mapped[DimensionValue | None] = relationship()
    parent_project: Mapped[Project | None] = relationship(
        remote_side="Project.id",
        foreign_keys=[parent_project_id],
    )


class EmployeeTimeSettings(Base):
    """Per-employee weekly normal hours, internal cost rate, overtime rates, and flexitime."""

    __tablename__ = "employee_time_settings"
    __table_args__ = (
        UniqueConstraint("company_id", "employee_id", name="uq_emp_time_set_company_emp"),
        CheckConstraint(
            "normal_hours_per_week > 0 AND normal_hours_per_week <= 168",
            name="norm_hrs",
        ),
        CheckConstraint("internal_cost_rate >= 0", name="cost_rate_nn"),
        CheckConstraint("overtime_50_rate IS NULL OR overtime_50_rate >= 0", name="ot50_nn"),
        CheckConstraint("overtime_100_rate IS NULL OR overtime_100_rate >= 0", name="ot100_nn"),
        CheckConstraint("hourly_wage_rate IS NULL OR hourly_wage_rate >= 0", name="wage_nn"),
        Index("ix_emp_time_set_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_emp_time_set_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_emp_time_set_employee"),
        nullable=False,
    )
    normal_hours_per_week: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("37.50"),
        server_default="37.50",
    )
    internal_cost_rate: Mapped[Decimal] = mapped_column(
        MONEY,
        nullable=False,
        default=Decimal("0.00"),
        server_default="0.00",
    )
    overtime_50_rate: Mapped[Decimal | None] = mapped_column(MONEY)
    overtime_100_rate: Mapped[Decimal | None] = mapped_column(MONEY)
    hourly_wage_rate: Mapped[Decimal | None] = mapped_column(MONEY)
    flexitime_opening_hours: Mapped[Decimal] = mapped_column(
        HOURS,
        nullable=False,
        default=Decimal("0.00"),
        server_default="0.00",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_emp_time_set_updated_by")
    )

    employee: Mapped[Employee] = relationship()


class TimesheetPeriod(Base):
    """Submitted, approved, rejected, or payroll-transferred timesheet period.

    Works both for payroll employees (``employee_id`` set) and for invited
    contractors / time-loggers who do not yet have a payroll ``Employee`` row
    (``user_id`` set, ``employee_id`` null). Payroll transfer requires a linked
    ``employee_id``.
    """

    __tablename__ = "timesheet_period"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "employee_id",
            "period_start",
            "period_end",
            name="uq_ts_period_company_emp_dates",
        ),
        CheckConstraint("period_end >= period_start", name="period_order"),
        # Deliberately no DB check requiring ``employee_id IS NOT NULL OR
        # user_id IS NOT NULL``: GDPR account erasure detaches ``user_id`` via
        # SET NULL even on contractor periods that never had a payroll employee
        # row, and service validation guarantees at least one is set at creation.
        CheckConstraint(
            "status IN ('utkast', 'innsendt', 'godkjent', 'avvist', 'overfort_lonn')",
            name="status",
        ),
        Index("ix_ts_period_company_status", "company_id", "status"),
        Index("ix_ts_period_company_emp", "company_id", "employee_id", "period_start"),
        Index("ix_ts_period_company_user", "company_id", "user_id", "period_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_ts_period_company"),
        nullable=False,
    )
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_ts_period_employee"),
        nullable=True,
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_ts_period_user"),
        nullable=True,
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=TimesheetStatus.UTKAST.value,
        server_default=TimesheetStatus.UTKAST.value,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_ts_period_submitted_by")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_ts_period_approved_by")
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))
    payroll_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="SET NULL", name="fk_ts_period_payroll_run")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee | None] = relationship()


class ActiveClockIn(Base):
    """Live stopwatch / stempling session waiting to be stopped into a :class:`TimeEntry`."""

    __tablename__ = "time_active_clock"
    __table_args__ = (
        CheckConstraint(
            "entry_kind IN ('normal', 'overtid_50', 'overtid_100', 'kveld_helg', 'avspasering')",
            name="entry_kind",
        ),
        CheckConstraint("paused_seconds >= 0", name="paused_seconds_nn"),
        Index("ix_active_clock_company_user", "company_id", "user_id"),
        Index("ix_active_clock_company_emp", "company_id", "employee_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_active_clock_company"),
        nullable=False,
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_active_clock_user")
    )
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_active_clock_employee")
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("time_project.id", ondelete="CASCADE", name="fk_active_clock_project"),
        nullable=False,
    )
    activity: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    billable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    entry_kind: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=TimeEntryKind.NORMAL.value,
        server_default=TimeEntryKind.NORMAL.value,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    # Non-null while the live stopwatch is paused; accumulated prior pause
    # intervals live in ``paused_seconds``.
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    project: Mapped[Project] = relationship()
    employee: Mapped[Employee | None] = relationship()


class ProjectMember(Base):
    """Explicit assignment granting a company member access to a restricted project."""

    __tablename__ = "time_project_member"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "project_id",
            "user_id",
            name="uq_time_proj_member_co_proj_u",
        ),
        Index("ix_time_proj_member_co_user", "company_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_time_proj_member_company"),
        nullable=False,
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("time_project.id", ondelete="CASCADE", name="fk_time_proj_member_project"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE", name="fk_time_proj_member_user"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[Project] = relationship()


class TimeActivityPreset(Base):
    """Reusable activity preset (company-wide or per-project) for quick time logging."""

    __tablename__ = "time_activity_preset"
    __table_args__ = (
        Index("ix_time_act_preset_co_proj", "company_id", "project_id"),
        CheckConstraint("sort_order >= 0", name="sort_order_nn"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_time_act_preset_company"),
        nullable=False,
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("time_project.id", ondelete="CASCADE", name="fk_time_act_preset_project"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    default_billable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


def _default_duration_seconds(context: Any) -> int | None:
    """Derive exact seconds from ``hours`` when ``TimeEntry(hours=...)`` is built directly."""
    params = context.get_current_parameters()
    hours = params.get("hours")
    if hours is None:
        return None
    return int((Decimal(str(hours)) * Decimal("3600")).to_integral_value(rounding=ROUND_HALF_UP))


class TimeEntry(Base):
    """One timesheet entry recorded against a project."""

    __tablename__ = "time_entry"
    __table_args__ = (
        CheckConstraint("hours > 0 AND hours <= 24", name="hours_range"),
        CheckConstraint(
            "duration_seconds > 0 AND duration_seconds <= 86400",
            name="duration_seconds_range",
        ),
        CheckConstraint("hourly_rate >= 0", name="rate_non_negative"),
        CheckConstraint("break_minutes >= 0 AND break_minutes <= 1440", name="break_range"),
        CheckConstraint(
            "entry_kind IN ('normal', 'overtid_50', 'overtid_100', 'kveld_helg', 'avspasering')",
            name="entry_kind",
        ),
        CheckConstraint(
            "ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at",
            name="time_order",
        ),
        Index("ix_time_entry_company_project_date", "company_id", "project_id", "worked_on"),
        Index("ix_time_entry_company_invoiced", "company_id", "invoiced_document_id"),
        Index("ix_time_entry_company_emp_date", "company_id", "employee_id", "worked_on"),
        Index("ix_time_entry_period", "timesheet_period_id"),
        Index("ix_time_entry_payroll_run", "payroll_run_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    project_id: Mapped[int] = mapped_column(ForeignKey("time_project.id", ondelete="CASCADE"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_time_entry_employee")
    )
    worked_on: Mapped[date] = mapped_column(Date)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    break_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    hours: Mapped[Decimal] = mapped_column(HOURS)
    # Exact duration in integer seconds (1..86400); source of truth for sums,
    # reports, and billing so entries like 1:20 (4 800 s) never suffer 2-decimal drift.
    duration_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=_default_duration_seconds
    )
    hourly_rate: Mapped[Decimal] = mapped_column(MONEY)
    billable: Mapped[bool] = mapped_column(Boolean, default=True)
    entry_kind: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=TimeEntryKind.NORMAL.value,
        server_default=TimeEntryKind.NORMAL.value,
    )
    activity: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(500), default="")
    # Stamped when submitted/approved inside a timesheet period.
    timesheet_period_id: Mapped[int | None] = mapped_column(
        ForeignKey("timesheet_period.id", ondelete="SET NULL", name="fk_time_entry_period")
    )
    # Stamped atomically when transferred to a draft payroll run.
    payroll_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="SET NULL", name="fk_time_entry_payroll_run")
    )
    # Stamped atomically when billed into a draft invoice. SET NULL on draft
    # deletion releases unissued entries automatically.
    invoiced_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL")
    )
    invoiced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    project: Mapped[Project] = relationship()
    employee: Mapped[Employee | None] = relationship()
    timesheet_period: Mapped[TimesheetPeriod | None] = relationship()


class ProjectRebillExpense(Base):
    """One project outlay marked for re-invoicing (viderefakturering) with markup."""

    __tablename__ = "project_rebill_expense"
    __table_args__ = (
        CheckConstraint("cost_amount > 0", name="cost_positive"),
        CheckConstraint("markup_percent >= 0", name="markup_non_negative"),
        Index("ix_project_rebill_company_project", "company_id", "project_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    project_id: Mapped[int] = mapped_column(ForeignKey("time_project.id", ondelete="CASCADE"))
    # Optional reference to the posted voucher documenting the underlying cost.
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL")
    )
    description: Mapped[str] = mapped_column(String(500))
    cost_amount: Mapped[Decimal] = mapped_column(MONEY)
    markup_percent: Mapped[Decimal] = mapped_column(MARKUP_PERCENT, default=Decimal("0.00"))
    tax_code: Mapped[str] = mapped_column(String(16), default="3")
    invoiced_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL")
    )
    invoiced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    project: Mapped[Project] = relationship()


class ProjectMilestoneInvoice(Base):
    """Link between a fixed-price project and one draft or issued a-konto sales invoice."""

    __tablename__ = "time_project_milestone"
    __table_args__ = (
        UniqueConstraint("company_id", "sales_document_id", name="uq_proj_milestone_doc"),
        CheckConstraint("amount_nok > 0", name="amount_pos"),
        CheckConstraint(
            "percent_billed IS NULL OR (percent_billed > 0 AND percent_billed <= 100)",
            name="pct_range",
        ),
        Index("ix_proj_milestone_company_proj", "company_id", "project_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_proj_milestone_company"),
        nullable=False,
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("time_project.id", ondelete="CASCADE", name="fk_proj_milestone_project"),
        nullable=False,
    )
    sales_document_id: Mapped[int] = mapped_column(
        ForeignKey("sales_document.id", ondelete="CASCADE", name="fk_proj_milestone_doc"),
        nullable=False,
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    percent_billed: Mapped[Decimal | None] = mapped_column(PERCENT_100)
    amount_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_proj_milestone_user")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    project: Mapped[Project] = relationship()

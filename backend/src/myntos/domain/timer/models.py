"""Time tracking, projects, and re-invoicing models.

Three strictly company-scoped tables:

1. :class:`Project` (``time_project``): billable or internal project with
   optional customer link (``party_id``), optional accounting dimension link
   (``dimension_value_id``), default hourly rate, default sales VAT code, and
   optional hour budget.
2. :class:`TimeEntry` (``time_entry``): daily hours logged against a project
   with an explicit ``Decimal`` hourly rate and billable flag. Once billed into
   a draft invoice, ``invoiced_document_id`` locks the entry against edits,
   deletes, and double-billing.
3. :class:`ProjectRebillExpense` (``project_rebill_expense``): billable outlay
   optionally tied to a posted ``gl_transaction``, carrying a cost amount and
   percentage markup for re-invoicing alongside hours.

Because ``invoiced_document_id`` uses ``ON DELETE SET NULL`` against
``sales_document.id``, discarding an unissued draft invoice in ``/faktura/``
cleanly releases the entries and outlays for re-billing without requiring any
coupling inside ``domain/faktura/``.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, Company, DimensionValue, Party

# Exact decimal hours (e.g. 7.50, 0.25) and project hour budgets.
HOURS = Numeric(10, 2)

# Markup percentage (e.g. 15.00 means +15 %). Stored as percentage points so
# callers and UI display match directly without scaling ambiguity.
MARKUP_PERCENT = Numeric(9, 2)


class Project(Base):
    """One project tracked for hours, budget progress, and customer billing."""

    __tablename__ = "time_project"
    __table_args__ = (
        UniqueConstraint("company_id", "code", name="uq_time_project_company_id"),
        CheckConstraint("default_hourly_rate >= 0", name="rate_non_negative"),
        CheckConstraint("budget_hours IS NULL OR budget_hours > 0", name="budget_positive"),
        Index("ix_time_project_company_active", "company_id", "active"),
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
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    company: Mapped[Company] = relationship()
    party: Mapped[Party | None] = relationship()
    dimension_value: Mapped[DimensionValue | None] = relationship()


class TimeEntry(Base):
    """One timesheet entry recorded against a project."""

    __tablename__ = "time_entry"
    __table_args__ = (
        CheckConstraint("hours > 0 AND hours <= 24", name="hours_range"),
        CheckConstraint("hourly_rate >= 0", name="rate_non_negative"),
        Index("ix_time_entry_company_project_date", "company_id", "project_id", "worked_on"),
        Index("ix_time_entry_company_invoiced", "company_id", "invoiced_document_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    project_id: Mapped[int] = mapped_column(ForeignKey("time_project.id", ondelete="CASCADE"))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    worked_on: Mapped[date] = mapped_column(Date)
    hours: Mapped[Decimal] = mapped_column(HOURS)
    hourly_rate: Mapped[Decimal] = mapped_column(MONEY)
    billable: Mapped[bool] = mapped_column(Boolean, default=True)
    activity: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(500), default="")
    # Stamped atomically when billed into a draft invoice. SET NULL on draft
    # deletion releases unissued entries automatically.
    invoiced_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL")
    )
    invoiced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    project: Mapped[Project] = relationship()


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

"""ORM models for shift scheduling (vaktplan) and consultancy capacity planning.

Every table is strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Every ``app_user`` foreign key is nullable with
``ON DELETE SET NULL`` so GDPR account erasure never breaks scheduling history.

Planning data posts nothing to the general ledger: actual worked hours and
payroll runs continue to flow through :mod:`myntos.domain.timer` and
:mod:`myntos.domain.lonn`.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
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
from myntos.domain.ledger.models import MONEY, DimensionValue
from myntos.domain.lonn.models import Employee
from myntos.domain.timer.models import Project

PLAN_HOURS = Numeric(6, 2)


class WorkShiftStatus(enum.StrEnum):
    """Publishing and swap lifecycle of a planned work shift."""

    UTKAST = "utkast"
    PUBLISERT = "publisert"
    BYTTE_ONSKET = "bytte_onsket"
    AVLYST = "avlyst"


class ShiftSwapStatus(enum.StrEnum):
    """Approval status of an employee shift swap request."""

    VENTER = "venter"
    GODKJENT = "godkjent"
    AVSLATT = "avslatt"


VALID_SHIFT_STATUSES: frozenset[str] = frozenset(s.value for s in WorkShiftStatus)
VALID_SWAP_STATUSES: frozenset[str] = frozenset(s.value for s in ShiftSwapStatus)


class WorkShift(Base):
    """One scheduled work shift in a company's roster (may be unassigned/open)."""

    __tablename__ = "work_shift"
    __table_args__ = (
        CheckConstraint("break_minutes >= 0 AND break_minutes <= 480", name="break_range"),
        CheckConstraint("planned_hours > 0 AND planned_hours <= 24", name="hours_range"),
        CheckConstraint("hourly_cost_estimate >= 0", name="cost_nn"),
        CheckConstraint(
            "status IN ('utkast', 'publisert', 'bytte_onsket', 'avlyst')",
            name="status_valid",
        ),
        Index("ix_work_shift_company_date", "company_id", "shift_date"),
        Index("ix_work_shift_company_emp", "company_id", "employee_id", "shift_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_work_shift_company"),
        nullable=False,
    )
    # Nullable so planners can post open/unassigned shifts and fill them later.
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_work_shift_employee"),
        nullable=True,
    )
    dimension_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("dimension_value.id", ondelete="SET NULL", name="fk_work_shift_dim_val"),
        nullable=True,
    )
    shift_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[str] = mapped_column(String(5), nullable=False)
    end_time: Mapped[str] = mapped_column(String(5), nullable=False)
    break_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    planned_hours: Mapped[Decimal] = mapped_column(PLAN_HOURS, nullable=False)
    role_label: Mapped[str] = mapped_column(String(80), nullable=False)
    hourly_cost_estimate: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=WorkShiftStatus.UTKAST.value
    )
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_work_shift_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee | None] = relationship()
    dimension_value: Mapped[DimensionValue | None] = relationship()


class ShiftSwapRequest(Base):
    """A request to transfer or swap an assigned shift to another colleague."""

    __tablename__ = "shift_swap_request"
    __table_args__ = (
        CheckConstraint("status IN ('venter', 'godkjent', 'avslatt')", name="status_valid"),
        Index("ix_shift_swap_company_status", "company_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_shift_swap_company"),
        nullable=False,
    )
    shift_id: Mapped[int] = mapped_column(
        ForeignKey("work_shift.id", ondelete="CASCADE", name="fk_shift_swap_shift"),
        nullable=False,
    )
    from_employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_shift_swap_from_emp"),
        nullable=False,
    )
    to_employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_shift_swap_to_emp"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ShiftSwapStatus.VENTER.value
    )
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    decided_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_shift_swap_decided_by"),
        nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    shift: Mapped[WorkShift] = relationship()
    from_employee: Mapped[Employee] = relationship(foreign_keys=[from_employee_id])
    to_employee: Mapped[Employee | None] = relationship(foreign_keys=[to_employee_id])


class ResourceAllocation(Base):
    """Weekly consultancy capacity allocation (hours per employee, project, and ISO week)."""

    __tablename__ = "resource_allocation"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "employee_id",
            "project_id",
            "week_start",
            name="uq_res_alloc_co_emp_proj_wk",
        ),
        CheckConstraint("allocated_hours > 0 AND allocated_hours <= 168", name="hours_range"),
        Index("ix_res_alloc_company_week", "company_id", "week_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_res_alloc_company"),
        nullable=False,
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE", name="fk_res_alloc_employee"),
        nullable=False,
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("time_project.id", ondelete="CASCADE", name="fk_res_alloc_project"),
        nullable=False,
    )
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    allocated_hours: Mapped[Decimal] = mapped_column(PLAN_HOURS, nullable=False)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_res_alloc_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship()
    project: Mapped[Project] = relationship()

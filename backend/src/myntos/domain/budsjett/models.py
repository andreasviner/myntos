"""Budget and monthly budget line models.

One budget per ``(company_id, financial_year)``, holding monthly expected
amounts per P&L account (NS 4102 classes 3-8 excluding 83-89 tax and
disposition). Sign convention matches ``/analyse/`` and ``/regnskap/``:

- Positive amount on an ``inntekt`` account means expected revenue/income.
- Positive amount on a ``kostnad`` account means expected expense/cost.

Both tables carry ``company_id NOT NULL`` with ``ON DELETE CASCADE`` so every
query scopes strictly to one company (docs/company-isolation.md) and company
purges clean up automatically. ``created_by_user_id`` is ``ON DELETE SET NULL``
and does not trigger a user tombstone (docs/gdpr.md): budgets are mutable
planning records, not immutable statutory vouchers.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY


class Budget(Base):
    """One annual budget for a company and financial year."""

    __tablename__ = "budget"
    __table_args__ = (
        UniqueConstraint("company_id", "financial_year", name="uq_budget_company_year"),
        CheckConstraint("financial_year BETWEEN 2000 AND 2100", name="year_is_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    financial_year: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(120), default="")
    notes: Mapped[str | None] = mapped_column(String(2000))
    # SET NULL without triggering a user tombstone (docs/gdpr.md).
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    lines: Mapped[list[BudgetLine]] = relationship(
        back_populates="budget",
        cascade="all, delete-orphan",
        order_by="(BudgetLine.account_number, BudgetLine.month)",
    )


class BudgetLine(Base):
    """One account's budgeted amount for one calendar month (1..12)."""

    __tablename__ = "budget_line"
    __table_args__ = (
        UniqueConstraint("budget_id", "account_number", "month", name="uq_budget_line_acct_month"),
        CheckConstraint("month BETWEEN 1 AND 12", name="month_is_valid"),
        Index("ix_budget_line_company_budget", "company_id", "budget_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    budget_id: Mapped[int] = mapped_column(ForeignKey("budget.id", ondelete="CASCADE"))
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    account_number: Mapped[str] = mapped_column(String(32))
    month: Mapped[int] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(MONEY)

    budget: Mapped[Budget] = relationship(back_populates="lines")

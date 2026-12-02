"""Budget and monthly budget line models.

Supports multiple budget scenarios per ``(company_id, financial_year)``, optional
dimension scoping (department, project, driftsgren via ``dimension_value_id``),
and three budget kinds:

- ``resultat`` (default): Operating and financial P&L accounts (NS 4102 classes
  3-8 excluding 83-89 tax and disposition).
- ``balanse``: Balance sheet budgets (NS 4102 classes 1-2, ending balances per
  month).
- ``likviditet``: Liquidity / cash-flow budgets spanning both P&L accounts
  (3000-8299) and balance sheet accounts (1000-2999).

Uniqueness is enforced via ``scope_key = "{scenario}:{budget_kind}:{dim_id}"``
(default ``"Hovedbudsjett:resultat:0"``) with a composite unique constraint on
``(company_id, financial_year, scope_key)`` so NULL ``dimension_value_id``
rows remain strictly unique across both SQLite and PostgreSQL.

Both tables carry ``company_id NOT NULL`` with ``ON DELETE CASCADE`` so every
query scopes strictly to one company (docs/company-isolation.md) and company
purges clean up automatically. ``created_by_user_id`` is ``ON DELETE SET NULL``
and does not trigger a user tombstone (docs/gdpr.md): budgets are mutable
planning records, not immutable statutory vouchers.
"""

from __future__ import annotations

import enum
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

DEFAULT_SCENARIO = "Hovedbudsjett"
DEFAULT_SCOPE_KEY = "Hovedbudsjett:resultat:0"


class BudgetKind(enum.StrEnum):
    """Kind of budget stored in :class:`Budget`."""

    RESULTAT = "resultat"
    BALANSE = "balanse"
    LIKVIDITET = "likviditet"


def make_scope_key(
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: str | BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> str:
    """Build deterministic composite uniqueness key for a budget scope."""
    clean_scenario = (scenario or "").strip() or DEFAULT_SCENARIO
    kind_val = budget_kind.value if isinstance(budget_kind, BudgetKind) else str(budget_kind)
    dim_part = int(dimension_value_id) if dimension_value_id is not None else 0
    return f"{clean_scenario}:{kind_val}:{dim_part}"


class Budget(Base):
    """One annual budget for a company, year, scenario, kind, and optional dimension."""

    __tablename__ = "budget"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "financial_year",
            "scope_key",
            name="uq_budget_company_year_scope",
        ),
        CheckConstraint("financial_year BETWEEN 2000 AND 2100", name="year_is_valid"),
        CheckConstraint(
            "budget_kind IN ('resultat','balanse','likviditet')",
            name="valid_kind",
        ),
        Index("ix_budget_company_year", "company_id", "financial_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    financial_year: Mapped[int] = mapped_column(Integer)
    scenario: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=DEFAULT_SCENARIO,
        server_default=DEFAULT_SCENARIO,
    )
    budget_kind: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=BudgetKind.RESULTAT.value,
        server_default=BudgetKind.RESULTAT.value,
    )
    dimension_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("dimension_value.id", ondelete="SET NULL", name="fk_budget_dim_value"),
        nullable=True,
    )
    scope_key: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        default=DEFAULT_SCOPE_KEY,
        server_default=DEFAULT_SCOPE_KEY,
    )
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

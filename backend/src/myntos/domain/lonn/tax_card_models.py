"""Per-year employee tax card (skattekort) history model."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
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

if TYPE_CHECKING:
    from myntos.domain.lonn.models import Employee

AMOUNT = Numeric(38, 2)
PERCENT = Numeric(5, 2)


class EmployeeTaxCard(Base):
    """One income-year tax card (skattekort) snapshot for an employee.

    Storing cards keyed by ``(employee_id, year)`` ensures that fetching or
    registering next year's tax card in December never overwrites the current
    year's card needed for December payroll.
    """

    __tablename__ = "employee_tax_card"
    __table_args__ = (
        UniqueConstraint("employee_id", "year", name="uq_employee_tax_card_employee_year"),
        CheckConstraint(
            "skattekort_type IN ('mangler', 'tabellkort', 'prosentkort', 'frikort', 'kildeskatt')",
            name="skattekort_type",
        ),
        CheckConstraint(
            "skattekort_prosent IS NULL OR (skattekort_prosent >= 0 AND skattekort_prosent <= 100)",
            name="skattekort_prosent",
        ),
        CheckConstraint("skattekort_frikort_brukt >= 0", name="frikort_brukt"),
        Index("ix_employee_tax_card_company_year", "company_id", "year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employee.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    skattekort_type: Mapped[str] = mapped_column(String(16), nullable=False, default="mangler")
    skattekort_tabell: Mapped[str | None] = mapped_column(String(16))
    skattekort_prosent: Mapped[Decimal | None] = mapped_column(PERCENT)
    skattekort_frikort_belop: Mapped[Decimal | None] = mapped_column(AMOUNT)
    skattekort_frikort_brukt: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    skattekort_source: Mapped[str | None] = mapped_column(String(16))
    skattekort_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    skattekort_identifikator: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    employee: Mapped[Employee] = relationship(back_populates="tax_cards")

"""ORM models for A-melding submissions (A02/A03) and A07 ledger reconciliations.

Strictly company-scoped (``company_id NOT NULL`` with ``ON DELETE CASCADE``)
with nullable ``ON DELETE SET NULL`` user actor columns for GDPR compliance.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base

AMOUNT = Numeric(38, 2)


class AmeldingStatus(enum.StrEnum):
    UTKAST = "utkast"
    SENDT = "sendt"
    GODKJENT = "godkjent"
    AVVIST = "avvist"
    FEILET = "feilet"

    @property
    def is_accepted(self) -> bool:
        return self is AmeldingStatus.GODKJENT


class AmeldingSubmission(Base):
    """One monthly A-melding submission (A02) and its A03 feedback / payment details."""

    __tablename__ = "amelding_submission"
    __table_args__ = (
        CheckConstraint("month BETWEEN 1 AND 12", name="month"),
        CheckConstraint(
            "status IN ('utkast', 'sendt', 'godkjent', 'avvist', 'feilet')",
            name="status",
        ),
        Index("ix_amelding_sub_company_period", "company_id", "year", "month"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AmeldingStatus.UTKAST.value
    )
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    is_replacement: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    forsendelses_id: Mapped[str | None] = mapped_column(String(128))
    dialog_id: Mapped[str | None] = mapped_column(String(128))
    opplysningspliktig_orgnr: Mapped[str] = mapped_column(String(9), nullable=False)
    virksomhet_orgnr: Mapped[str] = mapped_column(String(9), nullable=False)

    total_gross: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    total_forskuddstrekk: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    total_aga: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    total_aga_basis: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    employee_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # A03 payment info & feedback (2026: direct payment to 7694 05 24802)
    betaling_kontonummer: Mapped[str | None] = mapped_column(String(32))
    forskuddstrekk_kid: Mapped[str | None] = mapped_column(String(64))
    forskuddstrekk_forfall: Mapped[date | None] = mapped_column(Date)
    aga_kid: Mapped[str | None] = mapped_column(String(64))
    aga_forfall: Mapped[date | None] = mapped_column(Date)
    a03_status_code: Mapped[str | None] = mapped_column(String(64))
    a03_messages: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)

    a02_xml_storage_key: Mapped[str | None] = mapped_column(String(255))
    a03_storage_key: Mapped[str | None] = mapped_column(String(255))
    error_message: Mapped[str | None] = mapped_column(String(1000))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AmeldingReconciliation(Base):
    """Persisted A07 avstemmingsrapport comparison against LONN ledger accounts."""

    __tablename__ = "amelding_reconciliation"
    __table_args__ = (
        CheckConstraint("month_from BETWEEN 1 AND 12", name="month_from"),
        CheckConstraint("month_to BETWEEN 1 AND 12", name="month_to"),
        CheckConstraint("month_from <= month_to", name="month_order"),
        Index("ix_amelding_rec_company_year", "company_id", "year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month_from: Mapped[int] = mapped_column(Integer, nullable=False)
    month_to: Mapped[int] = mapped_column(Integer, nullable=False)
    a07_reference: Mapped[str | None] = mapped_column(String(128))

    a07_gross: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    a07_forskuddstrekk: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    a07_aga: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    a07_aga_basis: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))

    ledger_5000: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    ledger_2600: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    ledger_2770: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))

    diff_gross: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    diff_forskuddstrekk: Mapped[Decimal] = mapped_column(
        AMOUNT, nullable=False, default=Decimal("0.00")
    )
    diff_aga: Mapped[Decimal] = mapped_column(AMOUNT, nullable=False, default=Decimal("0.00"))
    is_balanced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

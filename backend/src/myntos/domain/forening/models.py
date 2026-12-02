"""ORM models for Norwegian associations and nonprofits (lag og forening).

Strictly company-scoped with short PostgreSQL-safe identifier names (<= 63 bytes)
and nullable ``app_user.id`` FKs with ``ON DELETE SET NULL``.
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
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY


class AssociationMember(Base):
    """One registered member of an association, club, or nonprofit."""

    __tablename__ = "forening_member"
    __table_args__ = (
        UniqueConstraint("company_id", "member_number", name="uq_forening_member_co_nr"),
        CheckConstraint("annual_dues_nok >= 0", name="dues_nn"),
        Index("ix_forening_member_co_active", "company_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_for_mem_company"),
        nullable=False,
    )
    member_number: Mapped[str] = mapped_column(String(32), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL", name="fk_for_mem_party"),
        nullable=True,
    )
    tier_name: Mapped[str] = mapped_column(String(80), nullable=False, default="Ordinær")
    annual_dues_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    joined_on: Mapped[date] = mapped_column(Date, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class DonorGift(Base):
    """One monetary donation received by a nonprofit (Gaveinnberetning / skatteloven § 6-50)."""

    __tablename__ = "forening_donor_gift"
    __table_args__ = (
        CheckConstraint("amount_nok > 0", name="amount_pos"),
        Index("ix_forening_gift_co_date", "company_id", "gift_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_for_gift_company"),
        nullable=False,
    )
    donor_name: Mapped[str] = mapped_column(String(200), nullable=False)
    # 9-digit orgnr or masked person identifier (never plaintext 11-digit fnr).
    donor_id_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gift_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    tax_deductible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_for_gift_tx"),
        nullable=True,
    )
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_for_gift_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

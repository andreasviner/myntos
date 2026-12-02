"""ORM models for corporate credit cards and imported card transactions.

Both tables are strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Links to ``app_user``, ``employee``, and
``gl_transaction`` use ``ON DELETE SET NULL`` so GDPR account erasure and
retention purges never leave dangling references.

All constraint, foreign-key, and index names stay strictly inside PostgreSQL's
63-byte identifier limit, and ``CheckConstraint`` names are unprefixed because
:data:`myntos.db.base.NAMING_CONVENTION` automatically prepends
``ck_<table>_``.
"""

from __future__ import annotations

import enum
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY

DEFAULT_CARD_LIABILITY_ACCOUNT = "2385"


class CardIssuer(enum.StrEnum):
    """Supported Norwegian and international corporate card issuers."""

    EUROCARD = "eurocard"
    MASTERCARD = "mastercard"
    VISA = "visa"
    PLEO = "pleo"
    MYNT = "mynt"
    ANNET = "annet"


class CardTxStatus(enum.StrEnum):
    """Reconciliation lifecycle of one imported corporate card transaction."""

    UAVSTEMT = "uavstemt"
    MATCHET = "matchet"
    BOKFORT = "bokfort"
    IGNORERT = "ignorert"


class CorporateCard(Base):
    """One company-issued credit or expense card tracked against a liability account."""

    __tablename__ = "corporate_card"
    __table_args__ = (
        CheckConstraint(
            "issuer IN ('eurocard','mastercard','visa','pleo','mynt','annet')",
            name="valid_issuer",
        ),
        CheckConstraint("length(last_four) = 4", name="last_four_len"),
        Index("ix_corp_card_company_active", "company_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_corp_card_company"),
        nullable=False,
        index=True,
    )
    card_name: Mapped[str] = mapped_column(String(120), nullable=False)
    last_four: Mapped[str] = mapped_column(String(4), nullable=False)
    issuer: Mapped[str] = mapped_column(String(32), nullable=False, default=CardIssuer.ANNET.value)
    holder_name: Mapped[str] = mapped_column(String(160), nullable=False)
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_corp_card_employee"),
        nullable=True,
        index=True,
    )
    liability_account: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=DEFAULT_CARD_LIABILITY_ACCOUNT,
        server_default=DEFAULT_CARD_LIABILITY_ACCOUNT,
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_corp_card_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    transactions: Mapped[list[CardTransaction]] = relationship(
        back_populates="card",
        cascade="all, delete-orphan",
        order_by="CardTransaction.tx_date.desc(), CardTransaction.id.desc()",
    )


class CardTransaction(Base):
    """One imported corporate credit card charge (positive) or refund (negative)."""

    __tablename__ = "corporate_card_tx"
    __table_args__ = (
        UniqueConstraint("company_id", "card_id", "dedup_hash", name="uq_corp_card_tx_dedup"),
        CheckConstraint(
            "status IN ('uavstemt','matchet','bokfort','ignorert')",
            name="valid_status",
        ),
        CheckConstraint("amount != 0", name="nonzero_amount"),
        Index("ix_corp_card_tx_company_status", "company_id", "status"),
        Index("ix_corp_card_tx_company_date", "company_id", "tx_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_corp_card_tx_company"),
        nullable=False,
        index=True,
    )
    card_id: Mapped[int] = mapped_column(
        ForeignKey("corporate_card.id", ondelete="CASCADE", name="fk_corp_card_tx_card"),
        nullable=False,
        index=True,
    )
    tx_date: Mapped[date] = mapped_column(Date, nullable=False)
    merchant: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # Positive = card charge / purchase (increases 2385 liability).
    # Negative = refund / credit memo on card (reduces 2385 liability).
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="NOK", server_default="NOK"
    )
    foreign_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    dedup_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=CardTxStatus.UAVSTEMT.value,
        server_default=CardTxStatus.UAVSTEMT.value,
    )
    matched_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_corp_card_tx_gl_tx"),
        nullable=True,
        index=True,
    )
    receipt_missing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_corp_card_tx_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    card: Mapped[CorporateCard] = relationship(back_populates="transactions")

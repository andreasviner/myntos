"""Database models for accruals (periodisering).

An :class:`AccrualSchedule` defines how a prepaid cost or deferred income is
spread over 2 to 60 monthly :class:`AccrualInstallment` rows. Overall schedule
status is derived from the installment rows rather than stored separately, so
the schedule can never drift from its posted vouchers.

Explicit short foreign key names keep every identifier inside PostgreSQL's
63-byte limit (verified by ``tests/test_ledger_schema.py``). Every link to
``gl_transaction``, ``party`` and ``app_user`` uses ``ON DELETE SET NULL`` so
company retention purge can delete books cleanly while preserving referential
integrity during normal operation.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY

_JSON_LIST = JSON().with_variant(JSONB(), "postgresql")


class AccrualKind(enum.StrEnum):
    """Whether the schedule spreads a prepaid expense or deferred income."""

    FORSKUDDSBETALT_KOSTNAD = "forskuddsbetalt_kostnad"
    FORSKUDDSFAKTURERT_INNTEKT = "forskuddsfakturert_inntekt"


class InstallmentStatus(enum.StrEnum):
    """Lifecycle state of one monthly accrual installment."""

    PLANLAGT = "planlagt"
    BOKFORT = "bokfort"
    AVBRUTT = "avbrutt"
    REVERSERT = "reversert"


class AccrualStatus(enum.StrEnum):
    """Derived status of an accrual schedule."""

    AKTIV = "aktiv"
    FULLFORT = "fullfort"
    AVBRUTT = "avbrutt"
    REVERSERT = "reversert"


class AccrualSchedule(Base):
    """A monthly accrual schedule (periodiseringsplan) for one company."""

    __tablename__ = "accrual_schedule"
    __table_args__ = (
        CheckConstraint("total_amount > 0", name="positive_amount"),
        CheckConstraint("start_month >= 1 AND start_month <= 12", name="valid_start_month"),
        CheckConstraint("months >= 2 AND months <= 60", name="valid_months"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey(
            "company.id",
            ondelete="CASCADE",
            name="fk_accrual_schedule_company_id_company",
        ),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    # Optional extra explanation or calculation basis (bokføringsforskriften § 5-12).
    note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Net amount (ex VAT) spread across the schedule's installments.
    total_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # Income statement account (kostnad or inntekt).
    result_account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    # Balance sheet deferral account (eiendel such as 1700, or gjeld such as 2970/2900).
    balance_account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    start_year: Mapped[int] = mapped_column(Integer, nullable=False)
    start_month: Mapped[int] = mapped_column(Integer, nullable=False)
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    # True when an upfront reclassification voucher moves the full net amount
    # from the result account onto the balance account before monthly releases.
    for_omklassifisering: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reclassification_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    reclassification_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            ondelete="SET NULL",
            name="fk_accrual_sched_reclass_tx",
        ),
        nullable=True,
    )
    reclassification_reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            ondelete="SET NULL",
            name="fk_accrual_sched_reclass_rev_tx",
        ),
        nullable=True,
    )
    # Optional link to the source purchase or sales voucher being spread.
    source_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            ondelete="SET NULL",
            name="fk_accrual_sched_source_tx",
        ),
        nullable=True,
    )
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL", name="fk_accrual_sched_party"),
        nullable=True,
    )
    # Optional avdeling/prosjekt/driftsgren ids applied to every result-account line.
    dimension_value_ids: Mapped[list[int]] = mapped_column(_JSON_LIST, nullable=False, default=list)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Who created the schedule. SET NULL when user is erased without needing a
    # tombstone; see domain/identity/erasure.py and docs/gdpr.md.
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_accrual_sched_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    installments: Mapped[list[AccrualInstallment]] = relationship(
        back_populates="schedule",
        cascade="all, delete-orphan",
        order_by="AccrualInstallment.installment_no",
    )


class AccrualInstallment(Base):
    """One monthly release line belonging to an :class:`AccrualSchedule`."""

    __tablename__ = "accrual_installment"
    __table_args__ = (
        UniqueConstraint("schedule_id", "installment_no", name="uq_accrual_inst_schedule_no"),
        CheckConstraint("amount > 0", name="positive_amount"),
        CheckConstraint("period_month >= 1 AND period_month <= 12", name="valid_month"),
        CheckConstraint("installment_no >= 1", name="positive_no"),
        Index("ix_accrual_inst_company_date", "company_id", "posting_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_accrual_inst_company"),
        nullable=False,
        index=True,
    )
    schedule_id: Mapped[int] = mapped_column(
        ForeignKey("accrual_schedule.id", ondelete="CASCADE", name="fk_accrual_inst_schedule"),
        nullable=False,
        index=True,
    )
    installment_no: Mapped[int] = mapped_column(Integer, nullable=False)
    period_year: Mapped[int] = mapped_column(Integer, nullable=False)
    period_month: Mapped[int] = mapped_column(Integer, nullable=False)
    posting_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=InstallmentStatus.PLANLAGT.value
    )
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_accrual_inst_tx"),
        nullable=True,
    )
    reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_accrual_inst_rev_tx"),
        nullable=True,
    )
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    schedule: Mapped[AccrualSchedule] = relationship(back_populates="installments")

"""Monthly period-lock ORM models extracted from :mod:`myntos.domain.ledger.models`."""

from __future__ import annotations

import enum
from datetime import datetime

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
from sqlalchemy.orm import Mapped, mapped_column

from myntos.db.base import Base


class PeriodLockAction(enum.StrEnum):
    """Whether a period-lock event locked or unlocked a month."""

    LAAST = "laast"
    LAAST_OPP = "laast_opp"


class PeriodLock(Base):
    """Current lock state for one calendar month of a company's books.

    Complements ``financial_year.closed_at``: accountants and admins routinely
    lock individual months after MVA termin filing or bank reconciliation so
    nobody accidentally backdates a voucher or reversal into a reported period.

    ``locked_at IS NOT NULL`` means the month is currently locked. Unlocking
    clears ``locked_at`` and records ``unlocked_at``, ``unlocked_by_user_id``
    and the mandatory ``reason``; the complete append-only history of every
    lock and unlock lives in :class:`PeriodLockEvent`.
    """

    __tablename__ = "period_lock"
    __table_args__ = (
        UniqueConstraint("company_id", "year", "month", name="uq_period_lock_company_ym"),
        CheckConstraint("month BETWEEN 1 AND 12", name="month_is_valid"),
        CheckConstraint("year BETWEEN 2000 AND 2100", name="year_is_valid"),
        Index("ix_period_lock_company_year", "company_id", "year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unlocked_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(String(1000))

    @property
    def is_locked(self) -> bool:
        return self.locked_at is not None

    @property
    def period_key(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


class PeriodLockEvent(Base):
    """Append-only audit history of every monthly period lock and unlock.

    Mirrors :class:`myntos.domain.arsoppgjor.models.FinancialYearEvent`:
    clearing ``period_lock.locked_at`` on unlock must never erase the record
    that a month was locked, who unlocked it, and why. Every unlock requires a
    non-empty written reason preserved here permanently.
    """

    __tablename__ = "period_lock_event"
    __table_args__ = (
        CheckConstraint("month BETWEEN 1 AND 12", name="month_is_valid"),
        CheckConstraint("year BETWEEN 2000 AND 2100", name="year_is_valid"),
        Index("ix_period_lock_event_company", "company_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(String(1000))

    @property
    def period_key(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

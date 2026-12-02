"""ORM models for group consolidation (konsern) and advanced tax schedules.

Every table is strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Every ``app_user`` foreign key is nullable with
``ON DELETE SET NULL`` so GDPR account erasure never breaks history.
All PostgreSQL constraint, foreign-key, and index names stay well within the
63-byte identifier limit.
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
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY


class GroupMemberRole(enum.StrEnum):
    MOR = "mor"
    DATTER = "datter"


class AdvancedTaxScheduleKind(enum.StrEnum):
    SKATTEFUNN = "skattefunn"
    KONSERNBIDRAG = "konsernbidrag"
    RENTEBEGRENSNING = "rentebegrensning"
    DELTAKERFASTSETTING = "deltakerfastsetting"


VALID_MEMBER_ROLES: frozenset[str] = frozenset(r.value for r in GroupMemberRole)
VALID_SCHEDULE_KINDS: frozenset[str] = frozenset(k.value for k in AdvancedTaxScheduleKind)


class CompanyGroup(Base):
    """A corporate group (konsern) configured and owned by the parent company."""

    __tablename__ = "konsern_group"
    __table_args__ = (Index("ix_konsern_grp_company", "company_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_konsern_grp_company"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_konsern_grp_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    members: Mapped[list[CompanyGroupMember]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="CompanyGroupMember.id",
    )
    eliminations: Mapped[list[IntercompanyElimination]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="IntercompanyElimination.id",
    )


class CompanyGroupMember(Base):
    """One company participating in a corporate group (mor or datter)."""

    __tablename__ = "konsern_group_member"
    __table_args__ = (
        UniqueConstraint("group_id", "member_company_id", name="uq_konsern_mem_grp_co"),
        CheckConstraint(
            "ownership_percent > 0 AND ownership_percent <= 100",
            name="own_pct",
        ),
        CheckConstraint("role IN ('mor', 'datter')", name="role"),
        Index("ix_konsern_mem_company_grp", "company_id", "group_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_konsern_mem_company"),
        nullable=False,
    )
    group_id: Mapped[int] = mapped_column(
        ForeignKey("konsern_group.id", ondelete="CASCADE", name="fk_konsern_mem_group"),
        nullable=False,
    )
    member_company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_konsern_mem_member"),
        nullable=False,
    )
    ownership_percent: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("100.00")
    )
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default=GroupMemberRole.DATTER.value
    )

    group: Mapped[CompanyGroup] = relationship(back_populates="members")


class IntercompanyElimination(Base):
    """Manual intercompany elimination adjustment line for a group and year."""

    __tablename__ = "konsern_elimination"
    __table_args__ = (
        CheckConstraint("debit >= 0 AND credit >= 0", name="non_neg"),
        CheckConstraint("debit > 0 OR credit > 0", name="pos_side"),
        Index("ix_konsern_elim_grp_year", "company_id", "group_id", "financial_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_konsern_elim_company"),
        nullable=False,
    )
    group_id: Mapped[int] = mapped_column(
        ForeignKey("konsern_group.id", ondelete="CASCADE", name="fk_konsern_elim_group"),
        nullable=False,
    )
    financial_year: Mapped[int] = mapped_column(Integer, nullable=False)
    account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    debit: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    credit: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_konsern_elim_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    group: Mapped[CompanyGroup] = relationship(back_populates="eliminations")


class AdvancedTaxSchedule(Base):
    """Stored validated input & computed output for an advanced tax schedule."""

    __tablename__ = "advanced_tax_schedule"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "financial_year",
            "schedule_kind",
            name="uq_adv_tax_sched_co_yr_k",
        ),
        CheckConstraint(
            "schedule_kind IN ("
            "'skattefunn', 'konsernbidrag', 'rentebegrensning', 'deltakerfastsetting'"
            ")",
            name="kind",
        ),
        Index("ix_adv_tax_sched_company_yr", "company_id", "financial_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_adv_tax_sched_company"),
        nullable=False,
    )
    financial_year: Mapped[int] = mapped_column(Integer, nullable=False)
    schedule_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_adv_tax_sched_user"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

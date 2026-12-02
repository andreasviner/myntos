"""SQLAlchemy models for the accounting bureau workspace (byråfunksjonalitet).

Every table is strictly company-scoped (``company_id`` FK to ``company.id`` with
``ON DELETE CASCADE``). Every ``app_user.id`` foreign key is nullable with
``ON DELETE SET NULL`` so GDPR account erasure never breaks client audit records.

All constraint and index names obey PostgreSQL's 63-byte identifier limit and
use unprefixed ``CheckConstraint`` names (``db/base.py`` prepends
``ck_<table>_`` automatically).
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
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY

AML_RISK_LEVELS = ("lav", "middels", "hoy")
ENGAGEMENT_STATUSES = ("utkast", "sendt", "signert", "avsluttet")
CHECKLIST_KINDS = ("mva", "lonn", "maaned", "arsoppgjor", "egendefinert")
CHECKLIST_STATUSES = ("apen", "ferdig")


class AmlKycCheck(Base):
    """Customer due-diligence record under the Norwegian Anti-Money Laundering Act
    (hvitvaskingsloven §§ 9-18, kundetiltak og risikovurdering).
    """

    __tablename__ = "byraa_aml_check"
    __table_args__ = (
        CheckConstraint("risk_level IN ('lav', 'middels', 'hoy')", name="risk_level"),
        Index("ix_byraa_aml_check_company", "company_id", "reviewed_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_byraa_aml_company"),
        nullable=False,
    )
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="lav")
    identity_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    beneficial_owners_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pep_screened: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pep_flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sanctions_screened: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    purpose_of_relationship: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    beneficial_owners_summary: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    assessment_notes: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    next_review_due: Mapped[date] = mapped_column(Date, nullable=False)
    reviewed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_byraa_aml_reviewer"),
        nullable=True,
    )


class EngagementLetter(Base):
    """GRFS-compliant accounting engagement letter (oppdragsavtale)."""

    __tablename__ = "byraa_oppdragsavtale"
    __table_args__ = (
        CheckConstraint("status IN ('utkast', 'sendt', 'signert', 'avsluttet')", name="status"),
        CheckConstraint("monthly_fee_nok IS NULL OR monthly_fee_nok >= 0", name="monthly_fee"),
        CheckConstraint("hourly_rate_nok IS NULL OR hourly_rate_nok >= 0", name="hourly_rate"),
        Index("ix_byraa_oppdragsavtale_company", "company_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_byraa_avtale_company"),
        nullable=False,
    )
    firm_name: Mapped[str] = mapped_column(String(200), nullable=False)
    firm_orgnr: Mapped[str] = mapped_column(String(9), nullable=False)
    accountant_name: Mapped[str] = mapped_column(String(160), nullable=False)
    client_signer_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    scope_bookkeeping: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    scope_vat: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    scope_payroll: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scope_year_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    scope_advisory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    monthly_fee_nok: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    hourly_rate_nok: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="utkast")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_byraa_avtale_creator"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ClientChecklist(Base):
    """Period or year-end quality-control checklist (GRFS kvalitetskontroll)."""

    __tablename__ = "byraa_checklist"
    __table_args__ = (
        CheckConstraint(
            "checklist_kind IN ('mva', 'lonn', 'maaned', 'arsoppgjor', 'egendefinert')",
            name="kind",
        ),
        CheckConstraint("status IN ('apen', 'ferdig')", name="status"),
        Index("ix_byraa_checklist_company", "company_id", "period_label"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_byraa_chk_company"),
        nullable=False,
    )
    period_label: Mapped[str] = mapped_column(String(40), nullable=False)
    checklist_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="apen")
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_byraa_chk_creator"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    items: Mapped[list[ClientChecklistItem]] = relationship(
        back_populates="checklist",
        cascade="all, delete-orphan",
        order_by="ClientChecklistItem.sort_order",
    )


class ClientChecklistItem(Base):
    """Single checkable step inside a :class:`ClientChecklist`."""

    __tablename__ = "byraa_checklist_item"
    __table_args__ = (Index("ix_byraa_chki_checklist", "checklist_id", "sort_order"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_byraa_chki_company"),
        nullable=False,
    )
    checklist_id: Mapped[int] = mapped_column(
        ForeignKey("byraa_checklist.id", ondelete="CASCADE", name="fk_byraa_chki_checklist"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_byraa_chki_completer"),
        nullable=True,
    )
    note: Mapped[str] = mapped_column(String(1000), nullable=False, default="")

    checklist: Mapped[ClientChecklist] = relationship(back_populates="items")


class VoucherComment(Base):
    """Review comment or client question attached to a posted ledger voucher."""

    __tablename__ = "byraa_voucher_comment"
    __table_args__ = (Index("ix_byraa_vcom_company_tx", "company_id", "transaction_pk"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_byraa_vcom_company"),
        nullable=False,
    )
    transaction_pk: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="CASCADE", name="fk_byraa_vcom_tx"),
        nullable=False,
    )
    author_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_byraa_vcom_author"),
        nullable=True,
    )
    body: Mapped[str] = mapped_column(String(2000), nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_byraa_vcom_resolver"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

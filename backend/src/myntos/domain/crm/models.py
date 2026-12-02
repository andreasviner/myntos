"""ORM models for CRM and sales pipeline (CRM og salgspipeline).

Strictly company-scoped (``company_id NOT NULL`` with ``ON DELETE CASCADE``).
Commercial CRM records post nothing to the general ledger; quotes and invoices
continue to live in :mod:`myntos.domain.tilbud` and :mod:`myntos.domain.faktura`.

Every ``app_user`` foreign key is nullable with ``ON DELETE SET NULL`` so GDPR
account erasure never breaks historical deal or activity records.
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
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, Party
from myntos.domain.tilbud.models import Quote


class DealStage(enum.StrEnum):
    """Sales pipeline stage from lead intake through win/loss."""

    NY = "ny"
    KONTAKTET = "kontaktet"
    TILBUD_SENDT = "tilbud_sendt"
    FORHANDLING = "forhandling"
    VUNNET = "vunnet"
    TAPT = "tapt"


class ActivityKind(enum.StrEnum):
    """Classification of a customer/supplier touchpoint or follow-up task."""

    SAMTALE = "samtale"
    MOTE = "mote"
    EPOST = "epost"
    NOTAT = "notat"
    OPPGAVE = "oppgave"


DEAL_STAGE_ORDER: tuple[str, ...] = (
    DealStage.NY.value,
    DealStage.KONTAKTET.value,
    DealStage.TILBUD_SENDT.value,
    DealStage.FORHANDLING.value,
    DealStage.VUNNET.value,
    DealStage.TAPT.value,
)
OPEN_DEAL_STAGES: frozenset[str] = frozenset(
    {
        DealStage.NY.value,
        DealStage.KONTAKTET.value,
        DealStage.TILBUD_SENDT.value,
        DealStage.FORHANDLING.value,
    }
)
VALID_DEAL_STAGES: frozenset[str] = frozenset(DEAL_STAGE_ORDER)
VALID_ACTIVITY_KINDS: frozenset[str] = frozenset(k.value for k in ActivityKind)


class PartyContact(Base):
    """One named contact person associated with a company customer or supplier."""

    __tablename__ = "crm_party_contact"
    __table_args__ = (Index("ix_crm_contact_company_party", "company_id", "party_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_crm_contact_company"),
        nullable=False,
    )
    party_id: Mapped[int] = mapped_column(
        ForeignKey("party.id", ondelete="CASCADE", name="fk_crm_contact_party"),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    role_title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    party: Mapped[Party] = relationship()


class CrmDeal(Base):
    """One commercial sales opportunity tracked through the sales pipeline."""

    __tablename__ = "crm_deal"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('ny', 'kontaktet', 'tilbud_sendt', 'forhandling', 'vunnet', 'tapt')",
            name="stage_valid",
        ),
        CheckConstraint("value_nok >= 0", name="value_nn"),
        CheckConstraint("probability_percent BETWEEN 0 AND 100", name="prob_range"),
        Index("ix_crm_deal_company_stage", "company_id", "stage"),
        Index("ix_crm_deal_company_party", "company_id", "party_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_crm_deal_company"),
        nullable=False,
    )
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL", name="fk_crm_deal_party"),
        nullable=True,
    )
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_party_contact.id", ondelete="SET NULL", name="fk_crm_deal_contact"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    stage: Mapped[str] = mapped_column(String(24), nullable=False, default=DealStage.NY.value)
    value_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    probability_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    expected_close_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    quote_id: Mapped[int | None] = mapped_column(
        ForeignKey("quote.id", ondelete="SET NULL", name="fk_crm_deal_quote"),
        nullable=True,
    )
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_crm_deal_owner"),
        nullable=True,
    )
    lost_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    party: Mapped[Party | None] = relationship()
    contact: Mapped[PartyContact | None] = relationship()
    quote: Mapped[Quote | None] = relationship()


class CrmActivity(Base):
    """One logged touchpoint or scheduled follow-up task linked to a party and/or deal."""

    __tablename__ = "crm_activity"
    __table_args__ = (
        CheckConstraint(
            "activity_kind IN ('samtale', 'mote', 'epost', 'notat', 'oppgave')",
            name="kind_valid",
        ),
        Index("ix_crm_act_company_due", "company_id", "completed", "due_date"),
        Index("ix_crm_act_company_deal", "company_id", "deal_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_crm_act_company"),
        nullable=False,
    )
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL", name="fk_crm_act_party"),
        nullable=True,
    )
    deal_id: Mapped[int | None] = mapped_column(
        ForeignKey("crm_deal.id", ondelete="SET NULL", name="fk_crm_act_deal"),
        nullable=True,
    )
    activity_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_crm_act_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    party: Mapped[Party | None] = relationship()
    deal: Mapped[CrmDeal | None] = relationship()

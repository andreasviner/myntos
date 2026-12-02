"""ORM models for contract vault, property leases, and control/HMS checklists.

Strictly company-scoped with <= 63-byte PostgreSQL identifier names and
nullable ``app_user.id`` FKs with ``ON DELETE SET NULL``.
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
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY


class ContractKind(enum.StrEnum):
    LEVERANDOR = "leverandor"
    KUNDE = "kunde"
    HUSLEIE = "husleie"
    FORSIKRING = "forsikring"
    LISENS = "lisens"
    FINANS = "finans"
    ANNET = "annet"


class ContractStatus(enum.StrEnum):
    AKTIV = "aktiv"
    UTLOP_SNART = "utlop_snart"
    OPPSAGT = "oppsagt"
    UTLOPT = "utlopt"


class ChecklistKind(enum.StrEnum):
    HMS = "hms"
    KVALITET = "kvalitet"
    SJEKKLISTE = "sjekkliste"
    AVVIK = "avvik"


class ChecklistStatus(enum.StrEnum):
    APEN = "apen"
    GODKJENT = "godkjent"
    AVVIK_LUKKET = "avvik_lukket"


class ChecklistItemResult(enum.StrEnum):
    OK = "ok"
    AVVIK = "avvik"
    IKKE_RELEVANT = "ikke_relevant"
    VENTER = "venter"


VALID_CONTRACT_KINDS: frozenset[str] = frozenset(k.value for k in ContractKind)
VALID_CONTRACT_STATUSES: frozenset[str] = frozenset(s.value for s in ContractStatus)
VALID_CHECKLIST_KINDS: frozenset[str] = frozenset(k.value for k in ChecklistKind)
VALID_CHECKLIST_STATUSES: frozenset[str] = frozenset(s.value for s in ChecklistStatus)
VALID_CHECKLIST_RESULTS: frozenset[str] = frozenset(r.value for r in ChecklistItemResult)


class CompanyContract(Base):
    """One contract stored in the company's contract vault (avtalearkiv)."""

    __tablename__ = "company_contract"
    __table_args__ = (
        CheckConstraint(
            "contract_kind IN ("
            "'leverandor', 'kunde', 'husleie', 'forsikring', 'lisens', 'finans', 'annet'"
            ")",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('aktiv', 'utlop_snart', 'oppsagt', 'utlopt')",
            name="status",
        ),
        CheckConstraint("notice_days >= 0", name="notice_nn"),
        CheckConstraint("annual_value_nok IS NULL OR annual_value_nok >= 0", name="val_nn"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates"),
        Index("ix_co_contract_co_status", "company_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_co_contract_company"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    counterparty_name: Mapped[str] = mapped_column(String(200), nullable=False)
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL", name="fk_co_contract_party"),
        nullable=True,
    )
    contract_kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ContractKind.LEVERANDOR.value
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notice_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    auto_renews: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    annual_value_nok: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ContractStatus.AKTIV.value
    )
    notes: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_co_contract_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PropertyLease(Base):
    """One property / unit rental lease with CPI (KPI) indexation and monthly invoicing."""

    __tablename__ = "property_lease"
    __table_args__ = (
        CheckConstraint(
            "monthly_rent_nok >= 0 AND monthly_shared_cost_nok >= 0",
            name="rent_nn",
        ),
        CheckConstraint("deposit_amount_nok >= 0", name="dep_nn"),
        CheckConstraint("cpi_base_index > 0", name="cpi_pos"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates"),
        Index("ix_prop_lease_co_active", "company_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_prop_lease_company"),
        nullable=False,
    )
    property_name: Mapped[str] = mapped_column(String(200), nullable=False)
    unit_label: Mapped[str] = mapped_column(String(80), nullable=False)
    tenant_party_id: Mapped[int] = mapped_column(
        ForeignKey("party.id", ondelete="RESTRICT", name="fk_prop_lease_tenant"),
        nullable=False,
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    monthly_rent_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    monthly_shared_cost_nok: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    # Frivillig registrert utleie av næringseiendom (mval. § 2-3): 25 % mva.
    vat_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    deposit_amount_nok: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    deposit_account: Mapped[str | None] = mapped_column(String(11), nullable=True)
    cpi_base_index: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), nullable=False, default=Decimal("100.00")
    )
    last_adjusted_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ControlChecklist(Base):
    """HMS, quality, inspection, or deviation checklist (internkontroll / KS)."""

    __tablename__ = "control_checklist"
    __table_args__ = (
        CheckConstraint(
            "checklist_kind IN ('hms', 'kvalitet', 'sjekkliste', 'avvik')",
            name="kind",
        ),
        CheckConstraint(
            "status IN ('apen', 'godkjent', 'avvik_lukket')",
            name="status",
        ),
        Index("ix_ctrl_chk_co_kind", "company_id", "checklist_kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_ctrl_chk_company"),
        nullable=False,
    )
    checklist_kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ChecklistKind.HMS.value
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("time_project.id", ondelete="SET NULL", name="fk_ctrl_chk_project"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ChecklistStatus.APEN.value
    )
    signed_by_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_ctrl_chk_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    items: Mapped[list[ControlChecklistItem]] = relationship(
        back_populates="checklist",
        cascade="all, delete-orphan",
        order_by="ControlChecklistItem.sort_order, ControlChecklistItem.id",
    )


class ControlChecklistItem(Base):
    """One checkpoint line inside a control or HMS checklist."""

    __tablename__ = "control_checklist_item"
    __table_args__ = (
        CheckConstraint(
            "result IN ('ok', 'avvik', 'ikke_relevant', 'venter')",
            name="result",
        ),
        Index("ix_ctrl_item_chk", "checklist_id", "sort_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_ctrl_item_company"),
        nullable=False,
    )
    checklist_id: Mapped[int] = mapped_column(
        ForeignKey("control_checklist.id", ondelete="CASCADE", name="fk_ctrl_item_chk"),
        nullable=False,
    )
    prompt: Mapped[str] = mapped_column(String(300), nullable=False)
    result: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ChecklistItemResult.VENTER.value
    )
    comment: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    checklist: Mapped[ControlChecklist] = relationship(back_populates="items")

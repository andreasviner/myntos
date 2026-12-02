"""ORM models for opt-in automatic posting of incoming invoices & EHF line coding (#46).

All three tables are strictly scoped to ``company_id`` with ``ON DELETE CASCADE``
so they vanish with the company on statutory purge (docs/gdpr.md). Every user
foreign key is nullable with ``ON DELETE SET NULL`` so GDPR account erasure
never breaks audit or configuration history.

``AutopostSettings.enabled`` defaults strictly to ``False`` (opt-in only, per
ARCHITECTURE § KI): Myntos never auto-posts incoming invoices unless an owner
or administrator explicitly switches it on for the company.
"""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY


class AutopostSourceKind(enum.StrEnum):
    """Which incoming channel a document arrived through."""

    EHF = "ehf"
    EPOST = "epost"


class AutopostDecision(enum.StrEnum):
    """Outcome of evaluating or auto-posting one incoming invoice."""

    BOKFORT = "bokfort"
    HOLDT_TILBAKE = "holdt_tilbake"
    FEILET = "feilet"


class AutopostCodingSource(enum.StrEnum):
    """Whether account/VAT coding came from deterministic rules, KI, or both."""

    REGEL = "regel"
    KI = "ki"
    BLANDET = "blandet"


class AutopostSettings(Base):
    """Per-company policy and safety thresholds for automatic incoming invoice posting."""

    __tablename__ = "autopost_settings"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_autopost_settings_company"),
        CheckConstraint("min_confidence >= 0 AND min_confidence <= 1", name="conf_range"),
        CheckConstraint("max_auto_amount_nok > 0", name="max_amt_pos"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_autopost_settings_company"),
        nullable=False,
    )
    # Strictly opt-in: off by default for every company.
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    min_confidence: Mapped[Decimal] = mapped_column(
        Numeric(4, 3), nullable=False, default=Decimal("0.920")
    )
    max_auto_amount_nok: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("25000.00")
    )
    require_supplier_rule: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    require_vat_registered_supplier: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    # Default True: books unpaid supplier invoice on account 2400 (Leverandørgjeld).
    book_as_supplier_invoice: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_autopost_settings_user"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class SupplierCodingRule(Base):
    """Deterministic supplier and EHF line-keyword coding rule for incoming invoices.

    Rules match on ``supplier_orgnr``, ``supplier_name_contains``, and/or
    ``line_keyword`` (case-insensitive substring). When ``line_keyword`` is set,
    different lines on the same EHF invoice can map to different accounts, VAT
    codes, and dimensions in one balanced purchase voucher.
    """

    __tablename__ = "supplier_coding_rule"
    __table_args__ = (
        Index("ix_supp_code_rule_company_prio", "company_id", "active", "priority"),
        CheckConstraint("priority >= 1 AND priority <= 10000", name="prio_range"),
        CheckConstraint("max_amount_nok IS NULL OR max_amount_nok > 0", name="max_amt_pos"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_supp_code_rule_company"),
        nullable=False,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    supplier_orgnr: Mapped[str | None] = mapped_column(String(16), nullable=True)
    supplier_name_contains: Mapped[str | None] = mapped_column(String(160), nullable=True)
    line_keyword: Mapped[str | None] = mapped_column(String(120), nullable=True)
    account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_code: Mapped[str] = mapped_column(String(16), nullable=False)
    dimension_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("dimension_value.id", ondelete="SET NULL", name="fk_supp_code_rule_dim_val"),
        nullable=True,
    )
    max_amount_nok: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_supp_code_rule_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class AutopostAuditEntry(Base):
    """Immutable audit log of every automatic posting attempt, hold, or failure.

    Every held invoice records a concrete Norwegian explanation in ``reason``
    so bookkeepers immediately see why a bill stayed in Mottatt for manual review.
    """

    __tablename__ = "autopost_audit_entry"
    __table_args__ = (
        Index("ix_autopost_audit_company_created", "company_id", "created_at"),
        Index("ix_autopost_audit_company_dec", "company_id", "decision"),
        CheckConstraint("source_kind IN ('ehf', 'epost')", name="src_kind"),
        CheckConstraint(
            "decision IN ('bokfort', 'holdt_tilbake', 'feilet')",
            name="decision",
        ),
        CheckConstraint("coding_source IN ('regel', 'ki', 'blandet')", name="coding_src"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="conf_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_autopost_audit_company"),
        nullable=False,
    )
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    amount_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    decision: Mapped[str] = mapped_column(String(24), nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    coding_source: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_autopost_audit_tx"),
        nullable=True,
    )
    supplier_invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "supplier_invoice.id",
            ondelete="SET NULL",
            name="fk_autopost_audit_sup_inv",
        ),
        nullable=True,
    )
    matched_rule_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "supplier_coding_rule.id",
            ondelete="SET NULL",
            name="fk_autopost_audit_rule",
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

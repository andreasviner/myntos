"""ORM models for customs declarations, AS liquidation, line quantities, and asset scope tags.

All tables are strictly company-scoped (``company_id`` with ``ON DELETE CASCADE``),
use nullable ``app_user.id`` foreign keys with ``ON DELETE SET NULL`` for GDPR
account erasure safety, and keep every PostgreSQL identifier within 63 bytes
under :data:`myntos.db.base.NAMING_CONVENTION`.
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
    Numeric,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY

QUANTITY_NUMERIC = Numeric(14, 3)

CUSTOMS_MVA_CODES: tuple[str, ...] = ("81", "82", "83", "84", "85")
CUSTOMS_STATUSES: tuple[str, ...] = ("registrert", "bokfort", "reversert")
QUANTITY_UNITS: tuple[str, ...] = ("liter", "kg", "stk", "dyr", "m3", "dekar", "timer")


class CustomsDeclaration(Base):
    """One Tolletaten import customs declaration (tolldeklarasjon, codes 81-85)."""

    __tablename__ = "customs_declaration"
    __table_args__ = (
        UniqueConstraint("company_id", "declaration_number", name="uq_customs_decl_co_number"),
        CheckConstraint(
            "mva_code IN ('81', '82', '83', '84', '85')",
            name="valid_mva_code",
        ),
        CheckConstraint(
            "status IN ('registrert', 'bokfort', 'reversert')",
            name="valid_status",
        ),
        CheckConstraint(
            "customs_value_nok >= 0 AND vat_amount_nok >= 0 AND freight_duty_nok >= 0",
            name="amounts_non_neg",
        ),
        CheckConstraint(
            "import_charges_nok IS NULL OR "
            "(import_charges_nok >= 0 AND import_charges_nok <= freight_duty_nok)",
            name="charges_within_total",
        ),
        CheckConstraint("vat_basis_nok IS NULL OR vat_basis_nok >= 0", name="basis_non_neg"),
        Index("ix_customs_decl_co_date", "company_id", "declaration_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", name="fk_customs_decl_company", ondelete="CASCADE"),
        nullable=False,
    )
    declaration_number: Mapped[str] = mapped_column(String(64), nullable=False)
    declaration_date: Mapped[date] = mapped_column(Date, nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    customs_value_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    mva_code: Mapped[str] = mapped_column(String(8), nullable=False)
    vat_amount_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # Everything that can be booked as a cost next to the VAT: duty, other charges and freight.
    freight_duty_nok: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    # The share of it that is duty and other charges due at import, which belongs in the VAT basis
    # (mval. § 4-11). NULL: one mixed amount, and nobody has said how much of it is duty.
    import_charges_nok: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    # What the import VAT is calculated from. NULL until the share above is known.
    vat_basis_nok: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    # The file or the person gave the whole basis, so nothing is added to it.
    vat_basis_given: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="registrert")
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", name="fk_customs_decl_tx", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", name="fk_customs_decl_created_by", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class LiquidationCase(Base):
    """Guided AS liquidation checklist (aksjeloven kapittel 16, one row per company)."""

    __tablename__ = "liquidation_case"
    __table_args__ = (UniqueConstraint("company_id", name="uq_liquidation_case_company"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", name="fk_liquidation_case_company", ondelete="CASCADE"),
        nullable=False,
    )
    dissolution_decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    brreg_notice_filed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    creditor_deadline_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    board_resolution_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    gm_resolution_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    final_mva_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    closing_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    forhaandsfastsetting_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rf1086_likvidasjon_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    archive_exported_done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    brreg_deletion_filed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(String(2000), default="", nullable=False)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", name="fk_liquidation_case_updated_by", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class LineQuantity(Base):
    """Physical quantity (liter, kg, stk, dyr, m3, dekar, timer) linked to a posted voucher."""

    __tablename__ = "voucher_line_quantity"
    __table_args__ = (
        CheckConstraint(
            "unit IN ('liter', 'kg', 'stk', 'dyr', 'm3', 'dekar', 'timer')",
            name="valid_unit",
        ),
        CheckConstraint("quantity <> 0", name="qty_nonzero"),
        Index("ix_vline_qty_company_tx", "company_id", "transaction_pk"),
        Index("ix_vline_qty_company_dim", "company_id", "dimension_value_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", name="fk_vline_qty_company", ondelete="CASCADE"),
        nullable=False,
    )
    transaction_pk: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", name="fk_vline_qty_tx", ondelete="CASCADE"),
        nullable=False,
    )
    dimension_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("dimension_value.id", name="fk_vline_qty_dim_val", ondelete="SET NULL"),
        nullable=True,
    )
    quantity: Mapped[Decimal] = mapped_column(QUANTITY_NUMERIC, nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    item_label: Mapped[str] = mapped_column(String(120), nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", name="fk_vline_qty_created_by", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class FixedAssetScopeTag(Base):
    """Optional per-næring and per-kommune grouping tag attached to an existing FixedAsset."""

    __tablename__ = "fixed_asset_scope_tag"
    __table_args__ = (
        UniqueConstraint("company_id", "asset_id", name="uq_fa_scope_tag_co_asset"),
        CheckConstraint(
            "kommune_number IS NULL OR length(kommune_number) = 4",
            name="valid_kommune_nr",
        ),
        Index("ix_fa_scope_tag_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", name="fk_fa_scope_tag_company", ondelete="CASCADE"),
        nullable=False,
    )
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("fixed_asset.id", name="fk_fa_scope_tag_asset", ondelete="CASCADE"),
        nullable=False,
    )
    naering_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    naering_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    kommune_number: Mapped[str | None] = mapped_column(String(4), nullable=True)
    kommune_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

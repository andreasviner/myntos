"""ORM models for inventory, purchasing, and logistics (lager og logistikk).

Every table is strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Stock balances are derived strictly from
:class:`StockMovement` rows so live inventory, weighted-average valuation,
FIFO valuation, and stocktaking variances never drift from movement history.
:class:`StockCount` is the count list itself, kept as it was on the day.

Every ``app_user`` foreign key is nullable with ``ON DELETE SET NULL`` so GDPR
account erasure never breaks historical purchase orders or inventory records.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, Company, Party
from myntos.domain.produkter.models import Product

STOCK_QTY = Numeric(14, 3)


class ValuationMethod(enum.StrEnum):
    """Inventory cost-flow valuation method (regnskapsloven § 5-5)."""

    VEKTET_SNITT = "vektet_snitt"
    FIFO = "fifo"


class MovementKind(enum.StrEnum):
    """Classification of a stock movement in a warehouse."""

    MOTTAK = "mottak"
    UTTAK = "uttak"
    SALG = "salg"
    JUSTERING = "justering"
    TELLING = "telling"
    OVERFORING = "overforing"


class PurchaseOrderStatus(enum.StrEnum):
    """Commercial and goods-receipt lifecycle of a purchase order."""

    UTKAST = "utkast"
    SENDT = "sendt"
    DELVIS_MOTTATT = "delvis_mottatt"
    MOTTATT = "mottatt"
    KANSELLERT = "kansellert"


VALID_VALUATION_METHODS: frozenset[str] = frozenset(m.value for m in ValuationMethod)
VALID_MOVEMENT_KINDS: frozenset[str] = frozenset(m.value for m in MovementKind)
VALID_PO_STATUSES: frozenset[str] = frozenset(s.value for s in PurchaseOrderStatus)


class Warehouse(Base):
    """A physical or virtual warehouse (lagersted) owned by a company."""

    __tablename__ = "lager_warehouse"
    __table_args__ = (
        UniqueConstraint("company_id", "code", name="uq_lager_warehouse_company_code"),
        Index("ix_lager_warehouse_company_active", "company_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_lager_wh_company"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    company: Mapped[Company] = relationship()


class StockItemSettings(Base):
    """Per-product inventory control settings (valuation, reorder point, location, barcode)."""

    __tablename__ = "lager_item_settings"
    __table_args__ = (
        UniqueConstraint("company_id", "product_id", name="uq_lager_item_set_company_prod"),
        CheckConstraint("valuation_method IN ('vektet_snitt', 'fifo')", name="val_method"),
        CheckConstraint("reorder_point >= 0", name="reorder_nn"),
        Index("ix_lager_item_set_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_lager_item_set_company"),
        nullable=False,
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("product.id", ondelete="CASCADE", name="fk_lager_item_set_product"),
        nullable=False,
    )
    track_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    valuation_method: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ValuationMethod.VEKTET_SNITT.value
    )
    reorder_point: Mapped[Decimal] = mapped_column(
        STOCK_QTY, nullable=False, default=Decimal("0.000")
    )
    barcode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sku_location: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    product: Mapped[Product] = relationship()


class PurchaseOrder(Base):
    """A purchase order (innkjøpsordre) sent to a supplier for delivery into a warehouse."""

    __tablename__ = "lager_purchase_order"
    __table_args__ = (
        UniqueConstraint("company_id", "po_number", name="uq_lager_po_company_number"),
        CheckConstraint("po_number > 0", name="po_num_pos"),
        CheckConstraint(
            "status IN ('utkast', 'sendt', 'delvis_mottatt', 'mottatt', 'kansellert')",
            name="status_valid",
        ),
        CheckConstraint(
            "expected_date IS NULL OR expected_date >= order_date",
            name="expected_date",
        ),
        Index("ix_lager_po_company_status", "company_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_lager_po_company"),
        nullable=False,
    )
    po_number: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("party.id", ondelete="RESTRICT", name="fk_lager_po_supplier"),
        nullable=False,
    )
    warehouse_id: Mapped[int] = mapped_column(
        ForeignKey("lager_warehouse.id", ondelete="RESTRICT", name="fk_lager_po_warehouse"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=PurchaseOrderStatus.UTKAST.value
    )
    order_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    notes: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_lager_po_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    supplier: Mapped[Party] = relationship()
    warehouse: Mapped[Warehouse] = relationship()
    lines: Mapped[list[PurchaseOrderLine]] = relationship(
        back_populates="purchase_order",
        cascade="all, delete-orphan",
        order_by="PurchaseOrderLine.line_no",
    )


class PurchaseOrderLine(Base):
    """One ordered item line on a purchase order."""

    __tablename__ = "lager_purchase_order_line"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "line_no", name="uq_lager_pol_po_line"),
        CheckConstraint("ordered_qty > 0", name="ord_qty_pos"),
        CheckConstraint("received_qty >= 0", name="rec_qty_nn"),
        CheckConstraint("unit_price >= 0", name="price_nn"),
        Index("ix_lager_pol_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(
        ForeignKey("lager_purchase_order.id", ondelete="CASCADE", name="fk_lager_pol_po"),
        nullable=False,
    )
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_lager_pol_company"),
        nullable=False,
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("product.id", ondelete="SET NULL", name="fk_lager_pol_product"),
        nullable=True,
    )
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    ordered_qty: Mapped[Decimal] = mapped_column(STOCK_QTY, nullable=False)
    received_qty: Mapped[Decimal] = mapped_column(
        STOCK_QTY, nullable=False, default=Decimal("0.000")
    )
    unit_price: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    tax_code: Mapped[str] = mapped_column(String(16), nullable=False, default="1")

    purchase_order: Mapped[PurchaseOrder] = relationship(back_populates="lines")
    product: Mapped[Product | None] = relationship()


class StockMovement(Base):
    """One immutable inventory movement row for a product in a warehouse."""

    __tablename__ = "lager_movement"
    __table_args__ = (
        CheckConstraint(
            "movement_kind IN ('mottak', 'uttak', 'salg', 'justering', 'telling', 'overforing')",
            name="kind_valid",
        ),
        CheckConstraint("quantity_delta <> 0", name="qty_nonzero"),
        CheckConstraint("unit_cost >= 0", name="cost_nn"),
        Index("ix_lager_mov_company_wh_prod", "company_id", "warehouse_id", "product_id"),
        Index("ix_lager_mov_company_date", "company_id", "moved_on"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_lager_mov_company"),
        nullable=False,
    )
    warehouse_id: Mapped[int] = mapped_column(
        ForeignKey("lager_warehouse.id", ondelete="CASCADE", name="fk_lager_mov_warehouse"),
        nullable=False,
    )
    product_id: Mapped[int] = mapped_column(
        ForeignKey("product.id", ondelete="RESTRICT", name="fk_lager_mov_product"),
        nullable=False,
    )
    movement_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    quantity_delta: Mapped[Decimal] = mapped_column(STOCK_QTY, nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    purchase_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("lager_purchase_order.id", ondelete="SET NULL", name="fk_lager_mov_po"),
        nullable=True,
    )
    sales_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL", name="fk_lager_mov_sales_doc"),
        nullable=True,
    )
    batch_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    moved_on: Mapped[date] = mapped_column(Date, nullable=False)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_lager_mov_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    warehouse: Mapped[Warehouse] = relationship()
    product: Mapped[Product] = relationship()


class StockCount(Base):
    """The list from one stocktake (varetelling), kept as it was counted.

    Bokføringsforskriften § 6-1: stock is counted at year end, and the
    documentation shows each item's kind, quantity with unit and value, the total,
    and how the values were calculated. :class:`StockMovement` only has rows for
    what differed, so a count where everything was right leaves no trace there.

    Written once and never changed. ``lines`` holds the names, units and values of
    that day, with amounts and quantities as decimal strings.
    """

    __tablename__ = "lager_stock_count"
    __table_args__ = (Index("ix_lager_count_company_date", "company_id", "counted_on"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_lager_count_company"),
        nullable=False,
    )
    # The list outlives the warehouse, so it carries the name as well.
    warehouse_id: Mapped[int | None] = mapped_column(
        ForeignKey("lager_warehouse.id", ondelete="SET NULL", name="fk_lager_count_warehouse"),
        nullable=True,
    )
    warehouse_name: Mapped[str] = mapped_column(String(160), nullable=False)
    counted_on: Mapped[date] = mapped_column(Date, nullable=False)
    reference: Mapped[str] = mapped_column(String(120), nullable=False)
    lines: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    book_value_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    counted_value_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # The 1460/4300 voucher, when the count was posted.
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_lager_count_transaction"),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_lager_count_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

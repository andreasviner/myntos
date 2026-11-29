"""Products register model: reusable goods and services for invoicing.

Master data, like :class:`~myntos.domain.ledger.models.Party`: products feed
draft invoice lines by copying their name, price, VAT code, unit, and revenue
account onto :class:`~myntos.domain.faktura.models.SalesDocumentLine`. Because
issued invoices snapshot those fields, changing or deleting a product never
alters posted history.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, Company


class Product(Base):
    """One reusable product or service in a company's product catalogue."""

    __tablename__ = "product"
    __table_args__ = (
        UniqueConstraint("company_id", "product_number", name="uq_product_company_id"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("cost_price IS NULL OR cost_price >= 0", name="cost_price_non_negative"),
        Index("ix_product_company_active", "company_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    product_number: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(16), default="stk")
    # Net unit price ex VAT in NOK.
    unit_price: Mapped[Decimal] = mapped_column(MONEY)
    # Optional purchase/cost price ex VAT for gross margin visibility.
    cost_price: Mapped[Decimal | None] = mapped_column(MONEY)
    # SAF-T sales VAT code (e.g. "3", "31", "33", "5", "6", "52", "0").
    tax_code: Mapped[str] = mapped_column(String(16), default="3")
    # Revenue account in the company's chart of accounts (e.g. "3000", "3100").
    sales_account_number: Mapped[str] = mapped_column(String(32), default="3000")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    company: Mapped[Company] = relationship()

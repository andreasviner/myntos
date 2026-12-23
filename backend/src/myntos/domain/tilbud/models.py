"""Quotes and order confirmations models (``quote`` and ``quote_line``).

Quotes (``tilbud``) and order confirmations (``ordrebekreftelse``) are pre-sale
commercial offers, not accounting vouchers: they post nothing to the general
ledger and carry no statutory numbering gap risk. Sequential per-company numbers
(``T-1``, ``T-2``, ...) exist for commercial reference and can be promoted from
``tilbud`` to ``ordrebekreftelse`` or converted in one click into a normal draft
:class:`~myntos.domain.faktura.models.SalesDocument`.

Buyer details and line VAT rates are snapshotted onto each quote so printed PDFs
stay stable even if a customer address or product catalogue item changes later.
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
    Enum,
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
from myntos.domain.faktura.models import DEFAULT_LANGUAGE, PRICE, QUANTITY, SalesDocument
from myntos.domain.ledger.models import MONEY, RATE, Company, Party
from myntos.domain.produkter.models import Product

# Line discount percentage (0.0000 to 100.0000), matching 6-decimal fraction
# precision when divided by 100 on conversion to SalesDocumentLine.
DISCOUNT_PERCENT = Numeric(9, 4)


class QuoteKind(enum.StrEnum):
    """Whether the document is an offer (tilbud) or a confirmed order (ordrebekreftelse)."""

    TILBUD = "tilbud"
    ORDREBEKREFTELSE = "ordrebekreftelse"


class QuoteStatus(enum.StrEnum):
    """Commercial lifecycle of a quote or order confirmation."""

    UTKAST = "utkast"
    SENDT = "sendt"
    AKSEPTERT = "akseptert"
    AVSLATT = "avslatt"
    UTLOPT = "utlopt"
    FAKTURERT = "fakturert"


class Quote(Base):
    """One quote (tilbud) or order confirmation (ordrebekreftelse)."""

    __tablename__ = "quote"
    __table_args__ = (
        UniqueConstraint("company_id", "quote_number", name="uq_quote_company_id"),
        CheckConstraint(
            "document_discount_rate >= 0 AND document_discount_rate <= 1",
            name="document_discount_rate_range",
        ),
        CheckConstraint(
            "document_discount_amount >= 0",
            name="document_discount_amount_non_negative",
        ),
        CheckConstraint("language IN ('nb', 'en')", name="language_is_valid"),
        Index("ix_quote_company_status", "company_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    quote_number: Mapped[str] = mapped_column(String(32))
    kind: Mapped[QuoteKind] = mapped_column(
        Enum(
            QuoteKind,
            name="quote_kind",
            values_callable=lambda e: [m.value for m in e],
        ),
        default=QuoteKind.TILBUD,
    )
    status: Mapped[QuoteStatus] = mapped_column(
        Enum(
            QuoteStatus,
            name="quote_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        default=QuoteStatus.UTKAST,
    )

    # Optional link to a registered customer; SET NULL so removing an unused
    # customer does not break historical commercial quotes.
    party_id: Mapped[int | None] = mapped_column(ForeignKey("party.id", ondelete="SET NULL"))

    # Buyer snapshot so the printed PDF stays accurate regardless of later edits.
    buyer_name: Mapped[str] = mapped_column(String(255))
    buyer_orgnr: Mapped[str | None] = mapped_column(String(9))
    buyer_address_line: Mapped[str | None] = mapped_column(String(255))
    buyer_postal_code: Mapped[str | None] = mapped_column(String(16))
    buyer_city: Mapped[str | None] = mapped_column(String(128))
    buyer_country: Mapped[str] = mapped_column(String(2), default="NO")
    buyer_is_business: Mapped[bool] = mapped_column(Boolean, default=True)
    buyer_reference: Mapped[str | None] = mapped_column(String(128))

    issue_date: Mapped[date] = mapped_column(Date)
    # Reply deadline for a tilbud; optional on an ordrebekreftelse.
    valid_until: Mapped[date | None] = mapped_column(Date)
    # Expected delivery date (especially relevant on ordrebekreftelse).
    delivery_date: Mapped[date | None] = mapped_column(Date)
    language: Mapped[str] = mapped_column(String(8), default=DEFAULT_LANGUAGE)

    # Mutually exclusive document-level discounts, mirroring SalesDocument so
    # converting to a draft invoice reproduces totals to the exact øre.
    document_discount_rate: Mapped[Decimal] = mapped_column(RATE, default=Decimal("0.000000"))
    document_discount_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))

    intro_text: Mapped[str | None] = mapped_column(Text)
    terms_text: Mapped[str | None] = mapped_column(Text)

    # Link to the draft SalesDocument created by 1-click conversion.
    converted_invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="SET NULL")
    )
    # Non-statutory actor reference: detached on account erasure without
    # triggering a user tombstone (docs/gdpr.md).
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # SHA-256 content fingerprint recorded when the customer accepted the quote,
    # proving what exact totals/lines/terms were agreed and preventing silent edits.
    accepted_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    company: Mapped[Company] = relationship()
    party: Mapped[Party | None] = relationship()
    converted_invoice: Mapped[SalesDocument | None] = relationship()
    lines: Mapped[list[QuoteLine]] = relationship(
        back_populates="quote",
        cascade="all, delete-orphan",
        order_by="QuoteLine.line_no",
    )


class QuoteLine(Base):
    """One priced item line on a quote or order confirmation."""

    __tablename__ = "quote_line"
    __table_args__ = (
        UniqueConstraint("quote_id", "line_no", name="uq_quote_line_quote_id"),
        CheckConstraint("quantity > 0", name="quantity_is_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint(
            "discount_percent >= 0 AND discount_percent <= 100",
            name="discount_percent_range",
        ),
        CheckConstraint("net_amount >= 0 AND vat_amount >= 0", name="amounts_are_non_negative"),
        Index("ix_quote_line_company_id", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quote.id", ondelete="CASCADE"))
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("product.id", ondelete="SET NULL"))

    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[Decimal] = mapped_column(QUANTITY, default=Decimal("1"))
    unit: Mapped[str] = mapped_column(String(16), default="stk")
    unit_price: Mapped[Decimal] = mapped_column(PRICE)
    discount_percent: Mapped[Decimal] = mapped_column(DISCOUNT_PERCENT, default=Decimal("0"))

    tax_code: Mapped[str] = mapped_column(String(32), default="3")
    tax_rate: Mapped[Decimal] = mapped_column(RATE, default=Decimal("0.000000"))
    income_account_number: Mapped[str] = mapped_column(String(32), default="3000")

    net_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    vat_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))

    quote: Mapped[Quote] = relationship(back_populates="lines")
    product: Mapped[Product | None] = relationship()

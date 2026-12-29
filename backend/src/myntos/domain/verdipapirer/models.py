"""ORM models for owned securities and annual tax-wealth (formue) valuations."""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY

QUANTITY = Numeric(18, 6)


class SecurityEventType(enum.StrEnum):
    """Ledger-backed accounting event recorded on an owned security."""

    KJOP = "kjop"
    SALG = "salg"
    UTBYTTE = "utbytte"
    VERDIENDRING = "verdiendring"


class SecurityType(enum.StrEnum):
    """Kind of financial instrument held by the company."""

    AKSJE_NORSK = "aksje_norsk"
    AKSJE_UTENLANDSK = "aksje_utenlandsk"
    AKSJEFOND = "aksjefond"
    RENTEFOND = "rentefond"
    OBLIGASJON = "obligasjon"
    ANNET = "annet"


class FormueAssetKind(enum.StrEnum):
    """Category of asset carrying a tax formuesverdi distinct from book value."""

    EIENDOM = "eiendom"
    VERDIPAPIR = "verdipapir"
    ANNET = "annet"


class OwnedSecurity(Base):
    """One security holding (shares, fund units, bonds) owned by the company.

    Tracks historical acquisition cost (kostpris / inngangsverdi), realized
    gains/losses, dividends received, and fritaksmetoden eligibility
    (skatteloven § 2-38) for AS permanent differences in næringsspesifikasjonen.
    """

    __tablename__ = "owned_security"
    __table_args__ = (Index("ix_owned_security_company", "company_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    security_type: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(255))
    orgnr: Mapped[str | None] = mapped_column(String(9))
    isin: Mapped[str | None] = mapped_column(String(32))
    country_code: Mapped[str] = mapped_column(String(2), default="NO")
    quantity: Mapped[Decimal] = mapped_column(QUANTITY)
    acquisition_cost: Mapped[Decimal] = mapped_column(MONEY)
    account_code: Mapped[str] = mapped_column(String(32), default="1350")
    broker_account_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    book_value_adjustment: Mapped[Decimal] = mapped_column(
        MONEY, default=Decimal("0.00"), server_default="0.00"
    )
    # Rule 12 safe default: never grant sktl. § 2-38 fritaksmetoden implicitly.
    fritaksmetoden_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    acquired_on: Mapped[date | None] = mapped_column(Date)
    disposed_on: Mapped[date | None] = mapped_column(Date)
    realized_gain_loss: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    dividends_received: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    note: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    transactions: Mapped[list[SecurityTransaction]] = relationship(
        back_populates="security",
        cascade="all, delete-orphan",
        order_by="SecurityTransaction.event_date.asc(), SecurityTransaction.id.asc()",
    )

    @property
    def book_value(self) -> Decimal:
        """Current accounting book value (historical cost plus any booked value adjustments)."""
        return (self.acquisition_cost + (self.book_value_adjustment or Decimal("0.00"))).quantize(
            Decimal("0.01")
        )


class SecurityTransaction(Base):
    """One immutable ledger-backed buy, sell, dividend, or valuation event on an owned security.

    Every row posts a balanced voucher in the company's ``VERD`` journal
    (``transaction_pk``). Corrections are posted as linked reversals
    (``reversal_transaction_pk``) with a mandatory written reason, preserving
    the full five-year audit trail required by bokføringsloven § 13.
    """

    __tablename__ = "security_transaction"
    __table_args__ = (
        Index("ix_security_transaction_company_date", "company_id", "event_date"),
        Index("ix_security_transaction_security", "security_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_security_tx_company")
    )
    security_id: Mapped[int] = mapped_column(
        ForeignKey("owned_security.id", ondelete="CASCADE", name="fk_security_tx_security")
    )
    event_type: Mapped[str] = mapped_column(String(24))
    event_date: Mapped[date] = mapped_column(Date)
    quantity: Mapped[Decimal] = mapped_column(QUANTITY, default=Decimal("0"))
    price_per_unit: Mapped[Decimal | None] = mapped_column(QUANTITY, nullable=True)
    gross_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    fee_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    withholding_tax: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    cost_basis_delta: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    book_value_adjustment_delta: Mapped[Decimal] = mapped_column(
        MONEY, default=Decimal("0.00"), server_default="0.00"
    )
    realized_gain_loss: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    payment_account_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    counter_account_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_security_tx_voucher")
    )
    reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_security_tx_rev_voucher")
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_security_tx_created_by")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    security: Mapped[OwnedSecurity] = relationship(back_populates="transactions")


class FormueValuation(Base):
    """Tax wealth valuation (skattemessig formuesverdi) for one asset in one tax year.

    Used when an asset's skattemessig formuesverdi differs from its accounting
    book value (for instance commercial real estate valued via Skatteetaten's
    property rules, or shares valued from the issuer's aksjonærregister / market
    price rather than cost).
    """

    __tablename__ = "formue_valuation"
    __table_args__ = (Index("ix_formue_valuation_company_year", "company_id", "tax_year"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    tax_year: Mapped[int] = mapped_column(Integer)
    asset_kind: Mapped[str] = mapped_column(String(32))
    security_id: Mapped[int | None] = mapped_column(
        ForeignKey("owned_security.id", ondelete="SET NULL")
    )
    fixed_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("fixed_asset.id", ondelete="SET NULL")
    )
    label: Mapped[str] = mapped_column(String(255))
    kommune_nr: Mapped[str | None] = mapped_column(String(4))
    gnr_bnr: Mapped[str | None] = mapped_column(String(64))
    book_value: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    formue_value: Mapped[Decimal] = mapped_column(MONEY)
    note: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

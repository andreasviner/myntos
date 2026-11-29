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
from sqlalchemy.orm import Mapped, mapped_column

from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY

QUANTITY = Numeric(18, 6)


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
    fritaksmetoden_eligible: Mapped[bool] = mapped_column(Boolean, default=True)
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

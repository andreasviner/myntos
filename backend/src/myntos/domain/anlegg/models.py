"""The anleggsregister's tables.

Three, and each holds something no voucher can:

- :class:`FixedAsset`, one row per driftsmiddel: what it is, which saldogruppe
  it is in, when it was delivered, what it cost, the public grant against it,
  and whether and for how much it left. A voucher says that 1200 went up by
  640 000; only the register says it was a tractor in group d delivered in
  March, which is what the tax rules turn on.
- :class:`FixedAssetOpening`, the saldi a company brings with it: the tax value
  of each collective group (and of each building's technical installations,
  and the gevinst- og tapskonto) at the start of the first year the register
  covers. The saldo is a tax figure the old program carried and the books do
  not: Tripletex's balance on 1200 is not the saldo of group d once the old
  accountant has written anything down differently.
- :class:`FixedAssetDepreciation`, what each depreciation voucher posted per
  saldo. The law lets a company take less than the maximum, so a year's
  depreciation is a choice, and the next year's saldo is built on the choice
  made rather than on what the maximum would have been. The voucher carries the
  amounts and these rows say which saldo each belonged to. A row counts while
  its voucher stands: reversing the voucher takes the year's depreciation out of
  every saldo without a second write that could be forgotten.

Register rows are not vouchers: they may be changed and deleted while every
year they touch is open, and are frozen once one of those years is closed
(:mod:`myntos.domain.anlegg.register`).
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
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, Transaction


class FixedAsset(Base):
    """One driftsmiddel in the register."""

    __tablename__ = "fixed_asset"
    __table_args__ = (
        CheckConstraint(
            "accounting_depreciation_method IN ('saldo', 'linear_monthly')",
            name="valid_acct_method",
        ),
        CheckConstraint(
            "useful_life_months IS NULL OR "
            "(useful_life_months >= 1 AND useful_life_months <= 1200)",
            name="valid_life_months",
        ),
        CheckConstraint("residual_value >= 0", name="residual_non_neg"),
        Index("ix_fixed_asset_company", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    description: Mapped[str] = mapped_column(String(255))
    # myntos.domain.anlegg.rules.Saldogruppe, as a plain string like
    # MvaFiling.status: a kind added later is a code change, not an ALTER TYPE.
    saldogruppe: Mapped[str] = mapped_column(String(16))
    # A raised rate inside group h (husdyrbygg 6 %, kort levetid 10 %, fruktfelt,
    # bærfelt). NULL for the group's ordinary rate.
    rate_variant: Mapped[str | None] = mapped_column(String(32))
    # The balance-sheet account the asset's value sits on, by number like the
    # rest of the ledger's references (Account.account_number), so the register
    # survives an account being deactivated.
    account_number: Mapped[str] = mapped_column(String(32))
    # Ervervet ved levering, not when it was ordered or paid (Skatte-ABC
    # D-2-8.2.1): this is the date the saldo takes it in.
    acquired_on: Mapped[date] = mapped_column(Date)
    # Inngangsverdi: kostpris including VAT the company could not deduct.
    cost: Mapped[Decimal] = mapped_column(MONEY)
    # A public grant towards it (Innovasjon Norge, Enova, the kommune).
    grant: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    # Whether the grant comes off the cost (§ 14-42 annet ledd a, the rule) or
    # not (the same paragraph's exception: Innovasjon Norge's tilskudd to faste
    # anlegg i landbruket, and distriktsrettet investeringsstøtte, inside the
    # geographic area of forskrift 2021-12-14-3661 § 3, which is tax free and
    # leaves the cost whole, § 5-31 a).
    grant_reduces_cost: Mapped[bool] = mapped_column(Boolean, default=True)
    # The purchase voucher, when it was booked in Myntos. SET NULL: the register
    # row is documentation of the asset, and outlives anything that could take
    # the voucher with it.
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL")
    )
    # For a group j installation: the building (an h or i asset) whose j saldo
    # it belongs to. NULL puts it on the company's one j saldo without a
    # building.
    building_id: Mapped[int | None] = mapped_column(
        ForeignKey("fixed_asset.id", ondelete="SET NULL")
    )
    # For an asset brought from the old program: its tax value (saldoverdi) at
    # the start of ``opening_year``. Then ``cost`` is history and adds nothing
    # to a saldo; the opening value is where the register picks it up.
    opening_year: Mapped[int | None] = mapped_column(Integer)
    opening_value: Mapped[Decimal | None] = mapped_column(MONEY)
    # Years the right lasts, for linear depreciation (§ 14-50). For one brought
    # from the old program, the years left from ``opening_year``.
    useful_life_years: Mapped[int | None] = mapped_column(Integer)
    # Accounting depreciation method (regnskapsmessig avskrivning):
    # "saldo" (default, follows tax saldo as before) or "linear_monthly"
    # (monthly straight-line over ``useful_life_months`` down to
    # ``residual_value``, starting on ``depreciation_start_date`` or
    # ``acquired_on``).
    accounting_depreciation_method: Mapped[str] = mapped_column(
        String(24), default="saldo", nullable=False
    )
    useful_life_months: Mapped[int | None] = mapped_column(Integer)
    residual_value: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"), nullable=False)
    depreciation_start_date: Mapped[date | None] = mapped_column(Date)
    # Realisasjon or uttak: the day ownership passed (Skatte-ABC D-2-8.6.1) and
    # what was received. Zero proceeds is an asset scrapped.
    disposed_on: Mapped[date | None] = mapped_column(Date)
    disposal_proceeds: Mapped[Decimal | None] = mapped_column(MONEY)
    note: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # SET NULL for the reason Transaction.created_by_user_id gives.
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )


class FixedAssetOpening(Base):
    """A saldo brought from the old program, at the start of the register's first year.

    One row per collective group and account (a, b, c, d), per building and
    account for group j, and one for the gevinst- og tapskonto
    (``saldogruppe = "gtk"``, no account: it is a tax balance the books do not
    carry). Signed: a negative saldo in group d is a negative amount.
    """

    __tablename__ = "fixed_asset_opening"
    __table_args__ = (Index("ix_fixed_asset_opening_company", "company_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    saldogruppe: Mapped[str] = mapped_column(String(16))
    building_id: Mapped[int | None] = mapped_column(
        ForeignKey("fixed_asset.id", ondelete="CASCADE")
    )
    account_number: Mapped[str | None] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )


class FixedAssetDepreciation(Base):
    """What one depreciation voucher did to one saldo on one account.

    Written with the voucher and never changed. ``kind`` is one of
    ``avskrivning`` (the depreciation taken), ``negativ_saldo`` (a negative
    saldo taken to income), ``gevinst`` and ``tap`` (an asset that left, its
    remaining value cleared off the account), and ``grunnlag``, the basis the
    voucher was posted on, written for every saldo it saw. ``amount`` is never
    negative, except a ``grunnlag`` row of a negative saldo. Without the
    basis, a saldo left alone on purpose and one that did not exist when the
    voucher was posted would look alike, and a group that grew after posting
    would look unchanged.
    """

    __tablename__ = "fixed_asset_depreciation"
    __table_args__ = (Index("ix_fixed_asset_depreciation_company", "company_id", "year"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    transaction_pk: Mapped[int] = mapped_column(ForeignKey("gl_transaction.id", ondelete="CASCADE"))
    saldo_key: Mapped[str] = mapped_column(String(64))
    saldogruppe: Mapped[str] = mapped_column(String(16))
    account_number: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(MONEY)


class FixedAssetAccountingEvent(Base):
    """Posted accounting depreciation or write-down event on a fixed asset.

    Covers both monthly straight-line accounting depreciation
    (``event_type = "linear_monthly"``) and impairment write-downs under
    regnskapsloven § 5-3 (``event_type = "nedskrivning"``). Every row points to
    an immutable posted voucher in journal ``AVSKR`` and leaves tax
    ``saldogruppe`` figures untouched so accounting-vs-tax temporary
    differences emerge cleanly from posted history.

    The partial unique index ``uq_fa_acct_monthly_active`` guarantees that at
    most one standing (unreversed) monthly straight-line depreciation can exist
    per ``(asset_id, period_year, period_month)``. Reversing the voucher sets
    ``reversal_transaction_pk`` and permits re-posting if needed.
    """

    __tablename__ = "fixed_asset_accounting_event"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('linear_monthly', 'nedskrivning')",
            name="valid_event_type",
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("period_month >= 1 AND period_month <= 12", name="valid_month"),
        Index(
            "uq_fa_acct_monthly_active",
            "asset_id",
            "period_year",
            "period_month",
            unique=True,
            sqlite_where=text("event_type = 'linear_monthly' AND reversal_transaction_pk IS NULL"),
            postgresql_where=text(
                "event_type = 'linear_monthly' AND reversal_transaction_pk IS NULL"
            ),
        ),
        Index("ix_fa_acct_event_company_ym", "company_id", "period_year", "period_month"),
        Index("ix_fa_acct_event_asset", "asset_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", name="fk_fa_acct_event_company", ondelete="CASCADE")
    )
    asset_id: Mapped[int] = mapped_column(
        ForeignKey("fixed_asset.id", name="fk_fa_acct_event_asset", ondelete="CASCADE")
    )
    event_type: Mapped[str] = mapped_column(String(24))
    event_date: Mapped[date] = mapped_column(Date)
    period_year: Mapped[int] = mapped_column(Integer)
    period_month: Mapped[int] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    expense_account_number: Mapped[str] = mapped_column(String(32))
    asset_account_number: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(String(1000))
    transaction_pk: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", name="fk_fa_acct_event_tx", ondelete="CASCADE")
    )
    reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", name="fk_fa_acct_event_rev_tx", ondelete="SET NULL")
    )
    reversal_reason: Mapped[str | None] = mapped_column(String(1000))
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", name="fk_fa_acct_event_created_by", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    asset: Mapped[FixedAsset] = relationship()
    transaction: Mapped[Transaction] = relationship(foreign_keys=[transaction_pk])
    reversal_transaction: Mapped[Transaction | None] = relationship(
        foreign_keys=[reversal_transaction_pk]
    )

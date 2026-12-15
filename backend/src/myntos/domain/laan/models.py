"""Database models for company loans, loan events, and AS dividends.

Every table is strictly scoped to ``company_id`` with ``ON DELETE CASCADE``.
Links to ``gl_transaction``, ``party``, and ``app_user`` use
``ON DELETE SET NULL`` so five-year retention purges delete expired companies
cleanly without RESTRICT deadlocks while preserving auditability during normal
operation.

Explicit short constraint names keep every database identifier inside
PostgreSQL's 63-byte limit (verified by ``tests/test_ledger_schema.py``).
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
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

INTEREST_RATE = Numeric(8, 4)


class LoanType(enum.StrEnum):
    """Classification of a business loan."""

    BANKLAN = "banklan"
    AKSJONAERLAN = "aksjonaerlan"
    ANNET = "annet"


class RepaymentType(enum.StrEnum):
    """Amortization schedule type (or ``fleksibelt`` with no fixed schedule)."""

    ANNUITET = "annuitet"
    SERIE = "serie"
    AVDRAGSFRITT = "avdragsfritt"
    FLEKSIBELT = "fleksibelt"


class LoanStatus(enum.StrEnum):
    """Lifecycle status of a registered company loan."""

    AKTIV = "aktiv"
    NEDBETALT = "nedbetalt"
    AVSLUTTET = "avsluttet"


class LoanEventType(enum.StrEnum):
    """Kind of posted voucher event on a company loan."""

    UTBETALING = "utbetaling"
    UTVIDELSE = "utvidelse"
    TERMIN = "termin"
    EKSTRA_AVDRAG = "ekstra_avdrag"
    RENTER = "renter"


class LoanInterestSettlement(enum.StrEnum):
    """How interest and fees on a loan event are settled in the ledger."""

    BANK = "bank"
    KAPITALISERT = "kapitalisert"
    PAALOPT = "paalopt"


class DividendKind(enum.StrEnum):
    """Kind of AS dividend decision under aksjeloven § 8-2."""

    ORDINAERT = "ordinaert"
    TILLEGGSUTBYTTE = "tilleggsutbytte"
    EKSTRAORDINAERT = "ekstraordinaert"


class DividendStatus(enum.StrEnum):
    """Lifecycle status of an AS dividend decision."""

    UTKAST = "utkast"
    AVSATT = "avsatt"
    DELVIS_UTBETALT = "delvis_utbetalt"
    UTBETALT = "utbetalt"
    REVERSERT = "reversert"


class CompanyLoan(Base):
    """One business loan (bank loan, shareholder loan, or other debt) for a company."""

    __tablename__ = "company_loan"
    __table_args__ = (
        CheckConstraint(
            "(repayment_type = 'fleksibelt' AND principal_amount >= 0) "
            "OR (repayment_type <> 'fleksibelt' AND principal_amount > 0)",
            name="valid_principal",
        ),
        CheckConstraint("annual_interest_rate >= 0", name="non_neg_rate"),
        CheckConstraint(
            "(repayment_type = 'fleksibelt' AND term_months IS NULL) "
            "OR (repayment_type <> 'fleksibelt' AND term_months >= 1 AND term_months <= 600)",
            name="valid_term",
        ),
        CheckConstraint(
            "repayment_type = 'fleksibelt' OR first_payment_date IS NOT NULL",
            name="valid_first_pay",
        ),
        CheckConstraint("monthly_fee >= 0", name="non_neg_fee"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_company_loan_company"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    lender_name: Mapped[str] = mapped_column(String(200), nullable=False)
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL", name="fk_company_loan_party"),
        nullable=True,
    )
    loan_type: Mapped[str] = mapped_column(String(24), nullable=False)
    liability_account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    interest_account_number: Mapped[str] = mapped_column(
        String(32), nullable=False, default="8150", server_default="8150"
    )
    principal_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    annual_interest_rate: Mapped[Decimal] = mapped_column(INTEREST_RATE, nullable=False)
    term_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repayment_type: Mapped[str] = mapped_column(String(24), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    first_payment_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    monthly_fee: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    drawdown_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_company_loan_drawdown_tx"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default=LoanStatus.AKTIV.value)
    notes: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_company_loan_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    events: Mapped[list[CompanyLoanEvent]] = relationship(
        back_populates="loan",
        cascade="all, delete-orphan",
        order_by="CompanyLoanEvent.event_date, CompanyLoanEvent.id",
    )


class CompanyLoanEvent(Base):
    """One posted drawdown, instalment, or extra repayment on a :class:`CompanyLoan`."""

    __tablename__ = "company_loan_event"
    __table_args__ = (
        CheckConstraint("principal_amount >= 0", name="non_neg_principal"),
        CheckConstraint("interest_amount >= 0", name="non_neg_interest"),
        CheckConstraint("fee_amount >= 0", name="non_neg_fee"),
        CheckConstraint("total_amount > 0", name="positive_total"),
        Index("ix_loan_event_company_date", "company_id", "event_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_loan_event_company"),
        nullable=False,
        index=True,
    )
    loan_id: Mapped[int] = mapped_column(
        ForeignKey("company_loan.id", ondelete="CASCADE", name="fk_loan_event_loan"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(24), nullable=False)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    principal_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    interest_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    fee_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    settlement_mode: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=LoanInterestSettlement.BANK.value,
        server_default=LoanInterestSettlement.BANK.value,
    )
    interest_account_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_loan_event_tx"),
        nullable=True,
    )
    reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_loan_event_rev_tx"),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_loan_event_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    loan: Mapped[CompanyLoan] = relationship(back_populates="events")


class DividendDecision(Base):
    """One AS dividend resolution (ordinært, tilleggsutbytte, ekstraordinært)."""

    __tablename__ = "dividend_decision"
    __table_args__ = (
        CheckConstraint("fiscal_year >= 2000 AND fiscal_year <= 2100", name="valid_year"),
        CheckConstraint("total_amount > 0", name="positive_amount"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_div_decision_company"),
        nullable=False,
        index=True,
    )
    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False)
    decision_date: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=DividendStatus.UTKAST.value
    )
    provision_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_div_decision_prov_tx"),
        nullable=True,
    )
    provision_reversal_pk: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            ondelete="SET NULL",
            name="fk_div_decision_prov_rev_tx",
        ),
        nullable=True,
    )
    notes: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_div_decision_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    payouts: Mapped[list[DividendPayout]] = relationship(
        back_populates="decision",
        cascade="all, delete-orphan",
        order_by="DividendPayout.paid_on, DividendPayout.id",
    )


class DividendPayout(Base):
    """One full or partial cash/bank payout against a :class:`DividendDecision`."""

    __tablename__ = "dividend_payout"
    __table_args__ = (
        CheckConstraint("amount > 0", name="positive_amount"),
        Index("ix_div_payout_company_date", "company_id", "paid_on"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_div_payout_company"),
        nullable=False,
        index=True,
    )
    decision_id: Mapped[int] = mapped_column(
        ForeignKey("dividend_decision.id", ondelete="CASCADE", name="fk_div_payout_decision"),
        nullable=False,
        index=True,
    )
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    payment_account: Mapped[str] = mapped_column(String(32), nullable=False, default="1920")
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_div_payout_tx"),
        nullable=True,
    )
    reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_div_payout_rev_tx"),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_div_payout_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    decision: Mapped[DividendDecision] = relationship(back_populates="payouts")

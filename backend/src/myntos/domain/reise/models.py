"""Database models for travel claims, employee outlays, and ENK kjørebok.

A :class:`TravelClaim` holds one reiseregning, utlegg report, or ENK kjørebok
submission with its sequential company-scoped ``claim_number``, lifecycle
status, computed totals (split into tax-free and taxable/AGA-liable amounts),
and links to posted booking, payout, and reversal vouchers in the ``REISE``
journal.

Every foreign-key constraint carries an explicit short name inside PostgreSQL's
63-byte identifier limit (enforced by ``tests/test_ledger_schema.py``). Links
to ``gl_transaction`` and ``app_user`` use ``ON DELETE SET NULL`` so company
retention purge can delete expired books cleanly without RESTRICT deadlocks,
while ``company_id`` and ``claim_id`` cascade.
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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY
from myntos.domain.reise.rates import RateScheme

KM_TYPE = Numeric(12, 2)
ODOMETER_TYPE = Numeric(12, 1)


class TrackingSource(enum.StrEnum):
    """How distance/trip coordinates were recorded on a mileage line."""

    MANUAL = "manual"
    GPS = "gps"


class ClaimType(enum.StrEnum):
    """Kind of claim recorded on /reise/."""

    REISEREGNING = "reiseregning"
    UTLEGG = "utlegg"
    KJOREBOK = "kjorebok"


class ClaimStatus(enum.StrEnum):
    """Lifecycle state of a travel claim or kjørebok."""

    UTKAST = "utkast"
    GODKJENT = "godkjent"
    BOKFORT = "bokfort"
    UTBETALT = "utbetalt"
    REVERSERT = "reversert"


class ItemKind(enum.StrEnum):
    """Kind of line item on a travel claim."""

    KJORING = "kjoring"
    DIETT = "diett"
    NATTILLEGG = "nattillegg"
    UTLEGG = "utlegg"


class TravelClaim(Base):
    """One reiseregning, utlegg report, or ENK kjørebok belonging to a company."""

    __tablename__ = "travel_claim"
    __table_args__ = (
        UniqueConstraint("company_id", "claim_number", name="uq_travel_claim_company_no"),
        CheckConstraint("claim_number >= 1", name="positive_claim_no"),
        CheckConstraint("total_amount >= 0", name="non_negative_total"),
        CheckConstraint("tax_free_amount >= 0", name="non_negative_tax_free"),
        CheckConstraint("taxable_amount >= 0", name="non_negative_taxable"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey(
            "company.id",
            ondelete="CASCADE",
            name="fk_travel_claim_company",
        ),
        nullable=False,
        index=True,
    )
    claim_number: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_type: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=ClaimStatus.UTKAST.value
    )
    # Optional link to an Employee on payroll so approved AS travel claims can
    # be pulled directly into a PayrollRun and reported on the A-melding.
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_travel_claim_employee"),
        nullable=True,
        index=True,
    )
    # Set when the claim is pulled into a PayrollRun so it can never be paid
    # twice (neither via /reise/{id}/utbetal nor via a second payroll run).
    payroll_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="SET NULL", name="fk_travel_claim_payroll_run"),
        nullable=True,
        index=True,
    )
    claimant_name: Mapped[str] = mapped_column(String(200), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    purpose: Mapped[str | None] = mapped_column(String(500), nullable=True)
    departure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    return_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    destination: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rate_scheme: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=RateScheme.SKATTEETATEN_TREKKFRI.value,
    )
    total_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    tax_free_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    taxable_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))

    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_travel_claim_tx"),
        nullable=True,
    )
    payout_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_travel_claim_payout_tx"),
        nullable=True,
    )
    reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_travel_claim_rev_tx"),
        nullable=True,
    )
    payout_reversal_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            ondelete="SET NULL",
            name="fk_travel_claim_payout_rev_tx",
        ),
        nullable=True,
    )
    # Actor columns: SET NULL on deletion, checked in erasure.py so a user who
    # created or approved a claim remains as a tombstone for audit traceability.
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_travel_claim_approved_by"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_travel_claim_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    items: Mapped[list[TravelClaimItem]] = relationship(
        back_populates="claim",
        cascade="all, delete-orphan",
        order_by="TravelClaimItem.line_no",
    )


class TravelClaimItem(Base):
    """One mileage, diett, nattillegg, or receipt outlay row on a :class:`TravelClaim`."""

    __tablename__ = "travel_claim_item"
    __table_args__ = (
        UniqueConstraint("claim_id", "line_no", name="uq_travel_item_claim_line"),
        CheckConstraint("line_no >= 1", name="positive_line_no"),
        CheckConstraint("passengers >= 0", name="non_negative_passengers"),
        CheckConstraint("quantity >= 1", name="positive_quantity"),
        CheckConstraint("gross_amount > 0", name="positive_gross"),
        CheckConstraint("tax_free_amount >= 0", name="non_negative_tax_free"),
        CheckConstraint("taxable_amount >= 0", name="non_negative_taxable"),
        CheckConstraint("foreign_amount IS NULL OR foreign_amount > 0", name="positive_fx_amt"),
        CheckConstraint("exchange_rate IS NULL OR exchange_rate > 0", name="positive_fx_rate"),
        CheckConstraint(
            "started_at IS NULL OR ended_at IS NULL OR ended_at >= started_at",
            name="trip_time_order",
        ),
        CheckConstraint(
            "odometer_start IS NULL OR odometer_start >= 0",
            name="odo_start_nn",
        ),
        CheckConstraint(
            "odometer_end IS NULL OR odometer_end >= 0",
            name="odo_end_nn",
        ),
        CheckConstraint(
            "odometer_start IS NULL OR odometer_end IS NULL OR odometer_end >= odometer_start",
            name="odo_order",
        ),
        CheckConstraint(
            "tracking_source IN ('manual', 'gps')",
            name="tracking_src",
        ),
        Index("ix_travel_item_company_date", "company_id", "occurred_on"),
        Index("ix_travel_item_project", "project_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(
        ForeignKey("travel_claim.id", ondelete="CASCADE", name="fk_travel_claim_item_claim"),
        nullable=False,
        index=True,
    )
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_travel_claim_item_company"),
        nullable=False,
        index=True,
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    item_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    occurred_on: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    from_place: Mapped[str | None] = mapped_column(String(255), nullable=True)
    to_place: Mapped[str | None] = mapped_column(String(255), nullable=True)
    vehicle_reg: Mapped[str | None] = mapped_column(String(32), nullable=True)
    km: Mapped[Decimal | None] = mapped_column(KM_TYPE, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    odometer_start: Mapped[Decimal | None] = mapped_column(ODOMETER_TYPE, nullable=True)
    odometer_end: Mapped[Decimal | None] = mapped_column(ODOMETER_TYPE, nullable=True)
    tracking_source: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default=TrackingSource.MANUAL.value,
        server_default=TrackingSource.MANUAL.value,
    )
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("time_project.id", ondelete="SET NULL", name="fk_travel_item_project"),
        nullable=True,
    )
    passengers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    trailer: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    off_road: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    diett_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Optional destination key for foreign per diem (Statens utenlandsdietter, e.g. GB_LONDON).
    country_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    breakfast_covered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lunch_covered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dinner_covered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    gross_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    # Foreign-currency outlay support (converted to NOK gross_amount via Norges Bank midkurs
    # or an explicit exchange_rate). Defaults to NOK for domestic claims and allowances.
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="NOK", server_default="NOK"
    )
    foreign_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    exchange_rate: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    # Only receipt outlays (utlegg) may carry a deductible input VAT code (e.g.
    # 13 for 12% passenger transport/hotel, 1 for 25%). Allowances stay VAT-free.
    tax_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    account_number: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_free_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    taxable_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))

    claim: Mapped[TravelClaim] = relationship(back_populates="items")

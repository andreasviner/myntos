"""Database model for supplier invoices and supplier credit notes.

A :class:`SupplierInvoice` records an unpaid purchase invoice (leverandørfaktura)
or supplier credit note (leverandørkreditnota) booked onto account 2400
Leverandørgjeld.

Payment state is deliberately NOT stored on this table. What has been paid and
what remains open are always derived from posted 2400 lines carrying
``TransactionLine.settles_supplier_invoice_pk``, together with whether the
purchase voucher (``transaction_pk``) has been reversed. That makes it
impossible for a stored status column to drift from the general ledger.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import Party, Transaction


class SupplierInvoice(Base):
    """An unpaid supplier invoice or supplier credit note on account 2400."""

    __tablename__ = "supplier_invoice"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False, index=True
    )
    party_id: Mapped[int] = mapped_column(
        ForeignKey("party.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    invoice_number: Mapped[str] = mapped_column(String(128), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # KID or payment message copied from the supplier's invoice, used to match
    # outgoing bank lines in /bank/.
    payment_reference: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Eleven bare digits, mod-11 checked when supplied.
    supplier_bank_account: Mapped[str | None] = mapped_column(String(11), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    is_credit_note: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    # The immutable purchase voucher posted in journal KJOP when this record was
    # created. RESTRICT because a voucher with an AP record cannot vanish.
    transaction_pk: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    # Who registered the supplier invoice. SET NULL if the user is erased when
    # not required as a tombstone; see domain/identity/erasure.py.
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    party: Mapped[Party] = relationship()
    transaction: Mapped[Transaction] = relationship()

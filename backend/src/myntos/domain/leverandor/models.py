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

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.models import MONEY, Party, Transaction


class SupplierInvoice(Base):
    """An unpaid supplier invoice or supplier credit note on account 2400."""

    __tablename__ = "supplier_invoice"
    __table_args__ = (CheckConstraint("exchange_rate > 0", name="fx_rate_pos"),)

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
    # NOK per 1 unit of ``currency`` locked at registration (1.000000 for NOK).
    exchange_rate: Mapped[Decimal] = mapped_column(
        Numeric(14, 6), nullable=False, default=Decimal("1.000000"), server_default="1.000000"
    )
    exchange_rate_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Exact øre-rounded NOK totals posted to the general ledger (2400 / cost / 2710).
    nok_net_total: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    nok_vat_total: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
    nok_gross_total: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00"), server_default="0.00"
    )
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

    @property
    def gross_total(self) -> Decimal:
        """Gross amount in the invoice's billing currency."""
        return self.gross_amount


class SupplierPrepayment(Base):
    """An advance payment made to a supplier on account 1480 or 1570.

    Applied and remaining amounts are always derived from non-reversed
    :class:`SupplierPrepaymentApplication` rows and ``reversed_by_voucher_id``,
    never stored as mutable balances that could drift from the general ledger.
    """

    __tablename__ = "supplier_prepayment"
    __table_args__ = (
        CheckConstraint("amount > 0", name="pos_amount"),
        CheckConstraint("prepayment_account_code IN ('1480', '1570')", name="prep_acct"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_supp_prep_company"),
        nullable=False,
        index=True,
    )
    party_id: Mapped[int] = mapped_column(
        ForeignKey("party.id", ondelete="RESTRICT", name="fk_supp_prep_party"),
        nullable=False,
        index=True,
    )
    prepayment_account_code: Mapped[str] = mapped_column(String(32), nullable=False, default="1480")
    payment_account_code: Mapped[str] = mapped_column(String(32), nullable=False, default="1920")
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    voucher_id: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT", name="fk_supp_prep_voucher"),
        nullable=False,
    )
    reversed_by_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_supp_prep_rev_voucher"),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_supp_prep_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    party: Mapped[Party] = relationship()
    voucher: Mapped[Transaction] = relationship(foreign_keys=[voucher_id])
    reversed_by_voucher: Mapped[Transaction | None] = relationship(
        foreign_keys=[reversed_by_voucher_id]
    )
    applications: Mapped[list[SupplierPrepaymentApplication]] = relationship(
        back_populates="prepayment",
        cascade="all, delete-orphan",
        order_by="SupplierPrepaymentApplication.applied_date, SupplierPrepaymentApplication.id",
    )


class SupplierPrepaymentApplication(Base):
    """One settlement applying part or all of a :class:`SupplierPrepayment` to a 2400 invoice."""

    __tablename__ = "supplier_prepayment_application"
    __table_args__ = (CheckConstraint("applied_amount > 0", name="pos_applied"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_supp_prep_app_company"),
        nullable=False,
        index=True,
    )
    prepayment_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_prepayment.id", ondelete="CASCADE", name="fk_supp_prep_app_prep"),
        nullable=False,
        index=True,
    )
    supplier_invoice_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_invoice.id", ondelete="RESTRICT", name="fk_supp_prep_app_inv"),
        nullable=False,
        index=True,
    )
    applied_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    applied_date: Mapped[date] = mapped_column(Date, nullable=False)
    voucher_id: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT", name="fk_supp_prep_app_voucher"),
        nullable=False,
    )
    reversed_by_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            ondelete="SET NULL",
            name="fk_supp_prep_app_rev_voucher",
        ),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_supp_prep_app_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    prepayment: Mapped[SupplierPrepayment] = relationship(back_populates="applications")
    supplier_invoice: Mapped[SupplierInvoice] = relationship()
    voucher: Mapped[Transaction] = relationship(foreign_keys=[voucher_id])
    reversed_by_voucher: Mapped[Transaction | None] = relationship(
        foreign_keys=[reversed_by_voucher_id]
    )


class SupplierCreditNoteApplication(Base):
    """One offset applying part or all of a supplier credit note to a 2400 supplier invoice.

    Applied and remaining amounts on both the credit note and the target invoice
    are always derived from posted 2400 lines carrying
    ``TransactionLine.settles_supplier_invoice_pk`` and from
    ``reversed_by_voucher_id``, never stored as mutable balances that could drift
    from the general ledger.
    """

    __tablename__ = "supplier_credit_note_application"
    __table_args__ = (
        CheckConstraint("applied_amount > 0", name="pos_applied"),
        Index("ix_supp_cn_app_company_cn", "company_id", "credit_note_id"),
        Index("ix_supp_cn_app_company_inv", "company_id", "supplier_invoice_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_supp_cn_app_company"),
        nullable=False,
    )
    credit_note_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_invoice.id", ondelete="RESTRICT", name="fk_supp_cn_app_cn"),
        nullable=False,
    )
    supplier_invoice_id: Mapped[int] = mapped_column(
        ForeignKey("supplier_invoice.id", ondelete="RESTRICT", name="fk_supp_cn_app_inv"),
        nullable=False,
    )
    applied_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    applied_date: Mapped[date] = mapped_column(Date, nullable=False)
    voucher_id: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="RESTRICT", name="fk_supp_cn_app_voucher"),
        nullable=False,
    )
    reversed_by_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            ondelete="SET NULL",
            name="fk_supp_cn_app_rev_voucher",
        ),
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_supp_cn_app_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    credit_note: Mapped[SupplierInvoice] = relationship(foreign_keys=[credit_note_id])
    supplier_invoice: Mapped[SupplierInvoice] = relationship(foreign_keys=[supplier_invoice_id])
    voucher: Mapped[Transaction] = relationship(foreign_keys=[voucher_id])
    reversed_by_voucher: Mapped[Transaction | None] = relationship(
        foreign_keys=[reversed_by_voucher_id]
    )

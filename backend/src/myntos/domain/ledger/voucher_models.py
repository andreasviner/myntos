"""SAF-T GeneralLedgerEntries ORM models (vouchers, ledger lines, and dimension allocations).

Re-exported from :mod:`myntos.domain.ledger.models` so callers and Alembic keep
importing ``Transaction``, ``TransactionLine``, and ``TransactionLineAnalysis``
from one module while keeping the core ledger models file modular.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.db.base import Base

if TYPE_CHECKING:
    from myntos.domain.ledger.models import (
        Account,
        DimensionValue,
        Journal,
        Party,
        TaxCode,
    )

# Keep precision definitions aligned with myntos.domain.ledger.models.
MONEY = Numeric(38, 2)
RATE = Numeric(9, 6)


class Transaction(Base):
    """A voucher (bilag): SAF-T ``Journal/Transaction``.

    ``posted_at`` is the immutability switch. Before it is set the transaction
    is a draft and may be edited freely; once set, bokføringsloven's
    requirement that a posted entry not be altered takes over and the posting
    engine refuses further changes. Corrections are made by posting a reversing
    transaction, never by editing history.

    ``reverses_transaction_pk`` is what makes that correction legible. Without
    it a reversal is just another voucher that happens to carry mirrored
    amounts, and neither a user interface nor an auditor can tell which entry
    it undoes, or whether one has already been undone twice. The unique index
    enforces at most one reversal per voucher.
    """

    __tablename__ = "gl_transaction"
    __table_args__ = (
        UniqueConstraint("journal_id", "transaction_id", name="uq_gl_transaction_journal_id"),
        CheckConstraint("period BETWEEN 1 AND 12", name="period_is_a_month"),
        # An index rather than a UNIQUE constraint: SQLite can add a unique
        # index to an existing table, while a unique constraint would force a
        # full table rebuild in the migration.
        Index("uq_gl_transaction_reverses", "reverses_transaction_pk", unique=True),
        # Not unique: a replacement voucher can itself be corrected later, and
        # each link in that chain points at the entry before it. The listing
        # reads the register newest-first and then asks which of those vouchers
        # correct something, so the lookup goes through this column.
        Index("ix_gl_transaction_corrects", "corrects_transaction_pk"),
        # Supports fast period-sliced aggregations for /regnskap/, Analyse
        # charts, and /bilag/ listings over posted vouchers.
        Index(
            "ix_gl_transaction_journal_date",
            "journal_id",
            "transaction_date",
            sqlite_where=text("posted_at IS NOT NULL"),
            postgresql_where=text("posted_at IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    journal_id: Mapped[int] = mapped_column(ForeignKey("journal.id", ondelete="CASCADE"))
    # SAF-T TransactionID: the bilagsnummer the user sees.
    transaction_id: Mapped[str] = mapped_column(String(64))
    financial_year: Mapped[int] = mapped_column(Integer)
    period: Mapped[int] = mapped_column(Integer)
    # SAF-T keeps three distinct dates and they genuinely differ: the document
    # date, the date the system recorded it, and the date it hits the ledger.
    transaction_date: Mapped[date] = mapped_column(Date)
    gl_posting_date: Mapped[date] = mapped_column(Date)
    system_entry_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Who entered it. Nullable for historical rows or background jobs; SET NULL
    # so deleting an account never deletes posted bookkeeping (bokføringsloven § 13).
    # Exported as SAF-T Transaction/SourceID.
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    # The agent/integration key used when posted through an API key; stamped by
    # myntos.api.deps on flush. SET NULL so the voucher outlives every key.
    created_via_agent_key_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_key.id", ondelete="SET NULL")
    )
    description: Mapped[str] = mapped_column(String(255))
    # SAF-T TransactionType: bilagstype.
    voucher_type: Mapped[str | None] = mapped_column(String(64))
    # SAF-T SourceDocumentID.
    source_document_id: Mapped[str | None] = mapped_column(String(128))
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set on a reversing voucher, pointing at the one it undoes.
    reverses_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="CASCADE")
    )
    # Set on the replacement voucher a correction posts, pointing at the entry
    # it was written to replace (SET NULL so replacement survives independently).
    corrects_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL")
    )

    journal: Mapped[Journal] = relationship(back_populates="transactions")
    lines: Mapped[list[TransactionLine]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan"
    )

    @property
    def is_posted(self) -> bool:
        return self.posted_at is not None


class TransactionLine(Base):
    """One ledger line: SAF-T ``Transaction/Line``.

    Amounts are a debit/credit pair in NOK. Foreign-currency amounts sit
    alongside in ``currency_amount`` / ``exchange_rate``; the NOK columns are
    always populated, which is what SAF-T v1.40 requires for tax amounts when
    the transaction currency is not NOK (VAT is fixed in NOK,
    bokføringsforskriften § 4-2).

    ``TaxInformation`` belongs on the **basis** line, not on the VAT account
    line (the classic exporter bug). This model does not prevent it, but the
    posting engine's :func:`~myntos.domain.ledger.posting.apply_tax` puts it in
    the right place.
    """

    __tablename__ = "gl_transaction_line"
    __table_args__ = (
        UniqueConstraint(
            "transaction_pk", "record_id", name="uq_gl_transaction_line_transaction_pk"
        ),
        CheckConstraint("debit >= 0 AND credit >= 0", name="amounts_are_non_negative"),
        CheckConstraint("NOT (debit > 0 AND credit > 0)", name="one_side_only"),
        # Supports fast per-account and income/cost SUM(debit)/SUM(credit)
        # rollups (account_id is already company-scoped).
        Index("ix_gl_transaction_line_account_tx", "account_id", "transaction_pk"),
        # Partial index (skips NULL bank/VAT/internal lines) for fast customer
        # and supplier rollups, reskontro, and counterparty plots.
        Index(
            "ix_gl_transaction_line_party",
            "party_id",
            "transaction_pk",
            sqlite_where=text("party_id IS NOT NULL"),
            postgresql_where=text("party_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_pk: Mapped[int] = mapped_column(ForeignKey("gl_transaction.id", ondelete="CASCADE"))
    # SAF-T RecordID: unique within the transaction.
    record_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[int] = mapped_column(ForeignKey("account.id", ondelete="RESTRICT"))
    party_id: Mapped[int | None] = mapped_column(ForeignKey("party.id", ondelete="RESTRICT"))
    description: Mapped[str] = mapped_column(String(255))

    debit: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    credit: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))

    currency_code: Mapped[str] = mapped_column(String(3), default="NOK")
    currency_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    exchange_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))

    tax_code_id: Mapped[int | None] = mapped_column(ForeignKey("tax_code.id", ondelete="RESTRICT"))
    tax_rate: Mapped[Decimal | None] = mapped_column(RATE)
    tax_base: Mapped[Decimal | None] = mapped_column(MONEY)
    debit_tax_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    credit_tax_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    # MVA-melding spesifikasjon (uttak, tapPåKrav, justering,
    # tilbakeføringAvInngåendeMerverdiavgift).
    vat_specification: Mapped[str | None] = mapped_column(String(64))
    # Register category booked on this trade line (myntos.domain.ledger.cashflow).
    entry_type: Mapped[str | None] = mapped_column(String(64))
    # Issued sales invoice settled by this 1500 line (myntos.domain.faktura.payments).
    settles_document_pk: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="RESTRICT"), index=True
    )
    # Supplier invoice settled by this 2400 line (myntos.domain.leverandor).
    settles_supplier_invoice_pk: Mapped[int | None] = mapped_column(
        ForeignKey(
            "supplier_invoice.id",
            ondelete="RESTRICT",
            name="fk_gl_line_settles_supplier_invoice",
        ),
        nullable=True,
        index=True,
    )

    transaction: Mapped[Transaction] = relationship(back_populates="lines")
    account: Mapped[Account] = relationship()
    # SAF-T CustomerID / SupplierID on the line: who the trade was with.
    party: Mapped[Party | None] = relationship()
    tax_code: Mapped[TaxCode | None] = relationship()
    analysis: Mapped[list[TransactionLineAnalysis]] = relationship(
        back_populates="line", cascade="all, delete-orphan"
    )


class TransactionLineAnalysis(Base):
    """A dimension allocation on a line: SAF-T ``Line/Analysis`` (repeatable).

    The table is ``gl_line_analysis`` rather than the more symmetrical
    ``gl_transaction_line_analysis``: the latter pushes the generated foreign
    key name to 66 characters, and PostgreSQL truncates identifiers at 63,
    which makes the database disagree with the model in a way that only
    surfaces as autogenerate churn much later.
    """

    __tablename__ = "gl_line_analysis"
    __table_args__ = (
        UniqueConstraint("line_id", "dimension_value_id", name="uq_gl_line_analysis_line_id"),
        Index("ix_gl_line_analysis_dimension_value_id", "dimension_value_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    line_id: Mapped[int] = mapped_column(ForeignKey("gl_transaction_line.id", ondelete="CASCADE"))
    dimension_value_id: Mapped[int] = mapped_column(
        ForeignKey("dimension_value.id", ondelete="RESTRICT")
    )
    amount: Mapped[Decimal] = mapped_column(MONEY)

    line: Mapped[TransactionLine] = relationship(back_populates="analysis")
    dimension_value: Mapped[DimensionValue] = relationship()

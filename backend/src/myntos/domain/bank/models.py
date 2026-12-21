"""Imported bank statements and the lines they carry.

Three tables, one per thing that exists separately:

- :class:`BankStatementFile` is **the file**, as received. It is primary
  documentation (the bank's own account of what moved), so it is kept the
  way every other bilag is kept: the bytes in :mod:`myntos.storage`, the digest
  and the key here, and no delete path anywhere (bokføringsloven § 13).
- :class:`BankStatement` is **one statement** inside it: one account, one
  period, the opening and closing balance. A camt.053 file may hold several,
  one per account or per day.
- :class:`BankStatementLine` is **one movement** of money, and the thing the
  register is reconciled against.

Why the file is not a row in ``bilag_attachment``: an attachment documents one
voucher, and ``transaction_pk`` on it is NOT NULL for that reason. A statement
documents every voucher on the account for a period, including the ones nobody
has entered yet, so it has no single voucher to hang from. It follows the
precedent of :class:`~myntos.domain.mva.models.MvaFilingDocument` instead: the
same storage, the same digest, the same append-only rule, with the metadata
beside the thing it documents.

**Reconciling is a link, not a posting.** ``BankStatementLine.transaction_pk``
points at the voucher that books the movement. Setting it changes nothing in
the ledger, which is the point: a posted voucher is history, and confirming
that the bank agrees with it must not be able to alter it. Clearing the link is
allowed for the same reason; it was our claim, not the bank's and not the
ledger's.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import MONEY, CompanyBankAccount, Party, Transaction

_JSON_LIST = JSON().with_variant(JSONB(), "postgresql")

# Generous upper bound for bank_statement_line.bank_reference (stored as Text):
# PSD2 aggregators (such as ZTL for SpareBank 1) issue opaque encrypted
# ``enc!!`` transaction IDs well over 128 characters, while untrusted camt.053
# or CSV uploads still need a bounded ceiling.
MAX_BANK_REFERENCE_LENGTH = 2048
LEGACY_BANK_REFERENCE_LENGTH = 128


class BankStatementFile(Base):
    """An uploaded camt.053 file, kept whole as primary documentation."""

    __tablename__ = "bank_statement_file"
    __table_args__ = (
        # The same bytes uploaded twice are the same document, and the second
        # upload is answered with the first import rather than archived again.
        # Per company: two sets of books may both be sent the same file (the ENK
        # and the AS that took over its account), and each keeps its own copy.
        UniqueConstraint("company_id", "sha256", name="uq_bank_statement_file_sha256"),
        CheckConstraint("byte_size > 0", name="byte_size_is_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128))
    byte_size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(512), unique=True)
    # "001.02", "001.08": which camt.053 the bank sent, for when a bank changes
    # format and somebody needs to know which files came before it.
    camt_version: Mapped[str] = mapped_column(String(16))
    message_id: Mapped[str | None] = mapped_column(String(128))
    # Python-side, as on Attachment: the response is built from the row just
    # flushed, and a server default would be an expired attribute whose refresh
    # is a lazy load inside a running request.
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # SET NULL for the reason Attachment gives: erasing the person who uploaded
    # a statement must not erase the statement.
    uploaded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    statements: Mapped[list[BankStatement]] = relationship(
        back_populates="file", order_by="BankStatement.id"
    )


class BankStatement(Base):
    """One ``Stmt``: one of the company's accounts over one period."""

    __tablename__ = "bank_statement"
    __table_args__ = (
        CheckConstraint("to_date >= from_date", name="ends_after_start"),
        Index("ix_bank_statement_account_period", "bank_account_id", "from_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # Denormalised, as on Attachment, so every tenancy check is one predicate.
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    file_id: Mapped[int] = mapped_column(ForeignKey("bank_statement_file.id", ondelete="CASCADE"))
    # CASCADE, and that is safe only because of where the documentation lives.
    # Deleting an account on /organisasjon/ takes its statements and lines with
    # it, which is the reconciliation work and nothing the law asks us to keep;
    # the file itself hangs off the company, not the account, so the bank's own
    # record stays in the archive and can be imported again. RESTRICT was the
    # first choice and would have turned that delete into a 500 nobody could
    # act on.
    bank_account_id: Mapped[int] = mapped_column(
        ForeignKey("company_bank_account.id", ondelete="CASCADE")
    )
    # Stmt/Id as the bank wrote it. Not unique: banks reuse it across
    # re-exports of the same day, which is exactly the case dedup has to handle.
    statement_ref: Mapped[str] = mapped_column(String(128))
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date] = mapped_column(Date)
    # Signed, unlike everything else money-shaped in the ledger. A balance is a
    # position rather than a movement, and an overdrawn account is a negative
    # number on the bank's own statement; splitting it into a debit/credit pair
    # would invent a posting that does not exist.
    opening_balance: Mapped[Decimal] = mapped_column(MONEY)
    closing_balance: Mapped[Decimal] = mapped_column(MONEY)
    # True when opening_balance and closing_balance were explicitly reported by
    # the bank and arithmetically verified (camt.053, ZTL PSD2 with booked
    # balance, or a CSV whose running Saldo column checks out to the exact øre).
    # False for balance-less CSV exports (or PSD2 syncs where the bank omitted
    # booked_balance) so /avstemming/ never compares ledger 1920 against a
    # fabricated 0.00 closing balance.
    has_verified_balance: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # How many of the file's lines for this statement were new, and how many
    # were already held from an earlier, overlapping import.
    lines_new: Mapped[int] = mapped_column(Integer, default=0)
    lines_known: Mapped[int] = mapped_column(Integer, default=0)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    file: Mapped[BankStatementFile] = relationship(back_populates="statements")
    bank_account: Mapped[CompanyBankAccount] = relationship()


class BankStatementLine(Base):
    """One movement on the account, and the voucher that books it, if any.

    ``dedup_key`` is unique per bank account, and that constraint is the whole
    of the idempotency: re-importing a file, or one whose period overlaps a file
    already imported, finds the lines it already has and adds only the rest.
    How the key is made is in :func:`myntos.domain.bank.camt.dedup_keys`.
    """

    __tablename__ = "bank_statement_line"
    __table_args__ = (
        UniqueConstraint("bank_account_id", "dedup_key", name="uq_bank_statement_line_dedup_key"),
        CheckConstraint("amount > 0", name="amount_is_positive"),
        # One movement of money is booked by one voucher. A partial index would
        # be the precise statement (NULL is "not yet"), and a plain unique one
        # says the same thing on both dialects: NULLs never collide.
        UniqueConstraint("transaction_pk", name="uq_bank_statement_line_transaction_pk"),
        Index("ix_bank_statement_line_company_date", "company_id", "booking_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    # The statement that first brought the line in. A later overlapping import
    # repeats it and does not take it over.
    statement_id: Mapped[int] = mapped_column(ForeignKey("bank_statement.id", ondelete="CASCADE"))
    bank_account_id: Mapped[int] = mapped_column(
        ForeignKey("company_bank_account.id", ondelete="CASCADE")
    )
    dedup_key: Mapped[str] = mapped_column(String(160))

    booking_date: Mapped[date] = mapped_column(Date)
    value_date: Mapped[date | None] = mapped_column(Date)
    # Positive, with the direction beside it, as the register itself is shaped.
    amount: Mapped[Decimal] = mapped_column(MONEY)
    direction: Mapped[CashFlowDirection] = mapped_column(
        Enum(
            CashFlowDirection,
            name="cash_flow_direction",
            values_callable=lambda e: [m.value for m in e],
            # A CHECK rather than a PostgreSQL enum type: a new direction is
            # not coming, and a type would be one more object a migration has
            # to create and drop in the right order.
            native_enum=False,
            create_constraint=True,
        )
    )
    currency: Mapped[str] = mapped_column(String(3), default="NOK")
    counterparty_name: Mapped[str | None] = mapped_column(String(255))
    remittance: Mapped[str | None] = mapped_column(String(1000))
    kid: Mapped[str | None] = mapped_column(String(64))
    end_to_end_id: Mapped[str | None] = mapped_column(String(64))
    # Stored as Text because PSD2 aggregators (e.g. ZTL for SpareBank 1) return
    # opaque encrypted ``enc!!`` transaction identifiers longer than 128 chars
    # that fail live ``/entries/{transactionId}/details`` lookups if truncated.
    bank_reference: Mapped[str | None] = mapped_column(Text)
    additional_info: Mapped[str | None] = mapped_column(String(500))

    # --- Reconciliation ------------------------------------------------------
    #
    # SET NULL rather than RESTRICT or CASCADE. Vouchers are never deleted by
    # the application, so this only fires when a whole company goes, and then
    # the order the two cascades run in must not decide whether it can.
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL")
    )
    # "bekreftet" when somebody confirmed an existing voucher, "opprettet" when
    # the voucher was posted from this line, "flere_bilag" when the line is
    # reconciled against several existing vouchers via BankLineVoucherMatch,
    # "splittet_bilag" when one voucher is split across multiple bank lines via
    # BankVoucherSplitLine, or "overforing" when two own-account lines are
    # reconciled together via BankLineTransferPair.
    match_kind: Mapped[str | None] = mapped_column(String(16))
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    matched_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    statement: Mapped[BankStatement] = relationship()
    transaction: Mapped[Transaction | None] = relationship()
    voucher_matches: Mapped[list[BankLineVoucherMatch]] = relationship(
        back_populates="bank_line",
        cascade="all, delete-orphan",
        order_by="BankLineVoucherMatch.id",
    )

    @property
    def is_matched(self) -> bool:
        """True when reconciled to a voucher, several vouchers, a split, or an internal transfer."""
        return (
            self.transaction_pk is not None
            or bool(self.voucher_matches)
            or self.match_kind in {"splittet_bilag", "overforing"}
        )


class BankLineTransferPair(Base):
    """Link reconciling an internal transfer between two of the company's own bank accounts.

    Pairs an outgoing line (``from_line_id``, direction ``ut``) on one
    :class:`CompanyBankAccount` with the matching incoming line (``to_line_id``,
    direction ``inn``) of the exact same amount and currency on a second
    :class:`CompanyBankAccount` in the same company.

    - When the two physical bank accounts map to **different** GL accounts
      (for example ``1920`` Driftskonto and ``1921`` Sparekonto), reconciling
      the pair posts one balanced ``kontooverforing`` voucher
      (``Dr to_gl / Cr from_gl``) and stores its id in ``transaction_pk``.
    - When both physical bank accounts share the **same** GL account (for
      example both mapped to ``1920``), the net GL effect is ``0.00 kr`` and
      ``transaction_pk`` stays ``NULL`` so the ledger is not cluttered with
      redundant self-debit/self-credit vouchers.

    Removing the match on either side deletes this link and returns both lines
    to unmatched status; any posted voucher remains immutable in the ledger.
    """

    __tablename__ = "bank_line_transfer_pair"
    __table_args__ = (
        UniqueConstraint("from_line_id", name="uq_bank_transfer_from_line"),
        UniqueConstraint("to_line_id", name="uq_bank_transfer_to_line"),
        CheckConstraint("from_line_id != to_line_id", name="ck_bank_transfer_distinct_lines"),
        Index("ix_bank_transfer_company", "company_id"),
        Index("ix_bank_transfer_tx", "transaction_pk"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    from_line_id: Mapped[int] = mapped_column(
        ForeignKey("bank_statement_line.id", ondelete="CASCADE")
    )
    to_line_id: Mapped[int] = mapped_column(
        ForeignKey("bank_statement_line.id", ondelete="CASCADE")
    )
    transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL"), nullable=True
    )
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    matched_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )

    from_line: Mapped[BankStatementLine] = relationship(foreign_keys=[from_line_id])
    to_line: Mapped[BankStatementLine] = relationship(foreign_keys=[to_line_id])
    transaction: Mapped[Transaction | None] = relationship()


class BankLineVoucherMatch(Base):
    """Link between one bank statement line and one of several vouchers explaining it.

    Used when a single bank movement covers two or more already-posted vouchers
    (for example a batch payout or several receipts settled in one transfer)
    whose bank-account movements sum to ``bank_statement_line.amount`` to the
    exact øre.

    Like ``BankStatementLine.transaction_pk``, this is a reconciliation link
    and never modifies the vouchers. ``transaction_pk`` is unique across the
    table so a voucher can never be matched twice to the same line or to a
    second bank line. ``ON DELETE CASCADE`` on ``company_id``,
    ``bank_line_id``, and ``transaction_pk`` lets GDPR retention purge delete
    an expired company cleanly regardless of cascade order.
    """

    __tablename__ = "bank_line_voucher_match"
    __table_args__ = (
        UniqueConstraint("transaction_pk", name="uq_bank_line_voucher_match_tx"),
        Index("ix_bank_line_voucher_match_company", "company_id"),
        Index("ix_bank_line_voucher_match_line", "bank_line_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    bank_line_id: Mapped[int] = mapped_column(
        ForeignKey("bank_statement_line.id", ondelete="CASCADE")
    )
    transaction_pk: Mapped[int] = mapped_column(ForeignKey("gl_transaction.id", ondelete="CASCADE"))
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    matched_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )

    bank_line: Mapped[BankStatementLine] = relationship(back_populates="voucher_matches")
    transaction: Mapped[Transaction] = relationship()


class BankRule(Base):
    """Per-company rule proposing how an unexplained bank line should be booked.

    Rules never post silently on import: they attach a deterministic suggestion
    to unmatched bank lines that have no voucher or invoice match, and a person
    (or an agent with explicit confirmation) posts the voucher through the
    ordinary cash-flow path.

    ``match_text`` and ``match_counterparty`` use plain case-insensitive
    substring matching rather than regular expressions so untrusted bank text
    cannot trigger catastrophic backtracking.
    """

    __tablename__ = "bank_rule"
    __table_args__ = (
        CheckConstraint("priority >= 0", name="priority_non_negative"),
        CheckConstraint("direction IN ('inn', 'ut', 'begge')", name="valid_direction"),
        CheckConstraint("min_amount IS NULL OR min_amount >= 0", name="min_amount_non_negative"),
        CheckConstraint("max_amount IS NULL OR max_amount >= 0", name="max_amount_non_negative"),
        CheckConstraint(
            "min_amount IS NULL OR max_amount IS NULL OR max_amount >= min_amount",
            name="max_gte_min_amount",
        ),
        Index("ix_bank_rule_company_priority", "company_id", "priority", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Lower priority runs first; ties break by id so evaluation is deterministic.
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    # "inn", "ut", or "begge".
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    match_text: Mapped[str | None] = mapped_column(String(200), nullable=True)
    match_counterparty: Mapped[str | None] = mapped_column(String(200), nullable=True)
    min_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    max_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    # Cash-flow catalogue code (myntos.domain.ledger.cashflow).
    type_code: Mapped[str] = mapped_column(String(64), nullable=False)
    tax_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    party_id: Mapped[int | None] = mapped_column(
        ForeignKey("party.id", ondelete="SET NULL"), nullable=True
    )
    # Optional avdeling/prosjekt/driftsgren ids applied when booking from this rule.
    dimension_value_ids: Mapped[list[int]] = mapped_column(_JSON_LIST, nullable=False, default=list)
    description_template: Mapped[str | None] = mapped_column(String(255), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Operational template rather than statutory history: SET NULL on user
    # erasure without triggering a tombstone (docs/gdpr.md).
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    party: Mapped[Party | None] = relationship()

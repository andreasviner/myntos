"""Company-owned bank accounts and Enhetsregisteret snapshots.

Extracted from :mod:`myntos.domain.ledger.models` (and re-exported there) to
keep the core ledger model file modular.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.db.base import Base

if TYPE_CHECKING:
    from myntos.domain.ledger.models import Company


class BankAccountKind(enum.StrEnum):
    """Classification of a company bank, broker, or deposit account.

    - ``norsk_bank``: Standard 11-digit Norwegian BBAN (mod-11 checked, default
      GL account ``1920``, eligible for domestic NOK invoices, KID/OCR, and
      ISO 20022 ``pain.001``).
    - ``aksjemegler``: Brokerage or investment cash account (e.g. Nordnet, DNB
      Markets, Pareto, Saxo, IBKR). Auto-provisioned as a sub-account of
      ``1960`` (``1960``, ``1961``, ...) marked ``is_bank_account=True``. Never
      used as a customer invoice payment destination.
    - ``utenlandsk_bank``: Foreign bank account (IBAN + optional BIC/SWIFT and
      currency). Auto-provisioned under ``1960`` (``1960``, ``1961``, ...)
      marked ``is_bank_account=True``. Eligible for international/FX invoices
      when IBAN is present.
    - ``annet``: Other deposit/client balance account (e.g. PayPal, Wise,
      Stripe balance, foreign-currency deposit). Auto-provisioned under
      ``1960`` marked ``is_bank_account=True``. Never used as the default
      invoice payment destination.
    """

    NORSK_BANK = "norsk_bank"
    AKSJEMEGLER = "aksjemegler"
    UTENLANDSK_BANK = "utenlandsk_bank"
    ANNET = "annet"


INVOICE_ELIGIBLE_BANK_ACCOUNT_KINDS: frozenset[str] = frozenset(
    {BankAccountKind.NORSK_BANK.value, BankAccountKind.UTENLANDSK_BANK.value}
)
EXTERNAL_BANK_ACCOUNT_KINDS: frozenset[str] = frozenset(
    {
        BankAccountKind.AKSJEMEGLER.value,
        BankAccountKind.UTENLANDSK_BANK.value,
        BankAccountKind.ANNET.value,
    }
)


class CompanyBankAccount(Base):
    """One kontonummer the company is paid into.

    A table and not a column, because a company has as many accounts as its bank
    gave it: a driftskonto to invoice against, a skattetrekkskonto that
    skattebetalingsloven § 5-12 requires be kept apart from the operating money,
    a currency account, a savings account.

    Three rules, each one load-bearing:

    1. **The number is stored normalised**, eleven digits with no separators,
       checked by :func:`myntos.domain.ledger.bankkonto.validate_bank_account`
       before it is written.
    2. **Unique per company, not globally.** Two sets of books may legitimately
       name the same account (a sole trader's ENK and the AS that took it over
       is the ordinary case).
    3. **At most one primary**, enforced by a partial unique index rather than
       by hoping the service always clears the old one first.

    Deleting one is allowed and does not rewrite history: an issued
    salgsdokument carries its own copy of the number
    (``SalesDocument.seller_bank_account``), and the foreign key from the
    document is ``SET NULL`` so a closed account takes nothing with it.
    """

    __tablename__ = "company_bank_account"
    __table_args__ = (
        UniqueConstraint("company_id", "account", name="uq_company_bank_account_number"),
        Index(
            "uq_company_bank_account_primary",
            "company_id",
            unique=True,
            sqlite_where=text("is_primary"),
            postgresql_where=text("is_primary"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    account: Mapped[str] = mapped_column(String(64))
    account_kind: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default=BankAccountKind.NORSK_BANK.value,
        server_default=BankAccountKind.NORSK_BANK.value,
    )
    label: Mapped[str | None] = mapped_column(String(64))
    iban: Mapped[str | None] = mapped_column(String(34))
    bic: Mapped[str | None] = mapped_column(String(11))
    ledger_account_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="NOK", server_default="NOK"
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)
    ocr_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    ocr_kid_format: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unik", server_default="unik"
    )
    ocr_kid_length: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=10, server_default="10"
    )
    ocr_kid_modulus: Mapped[str] = mapped_column(
        String(8), nullable=False, default="mod10", server_default="mod10"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    company: Mapped[Company] = relationship(back_populates="bank_accounts")

    @property
    def effective_ledger_account(self) -> str:
        """GL account number mapped to this bank account (defaults to 1920)."""
        return self.ledger_account_number or "1920"

    @property
    def is_invoice_eligible(self) -> bool:
        """Whether customer invoices may direct payment to this account."""
        kind = getattr(self, "account_kind", BankAccountKind.NORSK_BANK.value)
        if kind == BankAccountKind.NORSK_BANK.value:
            return True
        if kind == BankAccountKind.UTENLANDSK_BANK.value:
            return bool(self.iban)
        return False


class CompanyRegisterSnapshot(Base):
    """Everything Enhetsregisteret answered about a company, kept whole.

    Held in its own table rather than on ``company`` because every page load
    lists companies and none of them wants a document-sized blob dragged along
    for the ride.
    """

    __tablename__ = "company_register_snapshot"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_company_register_snapshot_company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    orgnr: Mapped[str] = mapped_column(String(9))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    unit: Mapped[dict[str, object]] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    roles: Mapped[list[dict[str, object]]] = mapped_column(JSON().with_variant(JSONB, "postgresql"))

    company: Mapped[Company] = relationship(back_populates="register_snapshot")

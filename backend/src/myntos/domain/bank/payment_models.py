"""ORM models for ISO 20022 remittering (pain.001/pain.002), OCR/camt.054 imports,
Open Banking PSD2 consents, and many-to-one bank voucher splitting.

Every table is strictly company-scoped (``company_id NOT NULL`` with
``ON DELETE CASCADE``). Every ``app_user.id`` foreign key is nullable with
``ON DELETE SET NULL`` so GDPR account erasure never breaks accounting history.
All constraint, index, and foreign-key identifiers fit comfortably within
PostgreSQL's 63-byte limit.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.ledger.models import MONEY, CompanyBankAccount, Transaction

_JSON_PAYLOAD = JSON().with_variant(JSONB(), "postgresql")


class PaymentBatchKind(enum.StrEnum):
    """Primary payment source carried by a payment batch (remitteringsbunt)."""

    LEVERANDOR = "leverandor"
    LONN = "lonn"
    SKATT_MVA = "skatt_mva"
    BLANDET = "blandet"


class PaymentBatchStatus(enum.StrEnum):
    """Lifecycle status of an ISO 20022 pain.001 payment batch."""

    UTKAST = "utkast"
    GODKJENT = "godkjent"
    EKSPORTERT = "eksportert"
    SENDT = "sendt"
    BETALT = "betalt"
    DELVIS_BETALT = "delvis_betalt"
    AVVIST = "avvist"


class PaymentItemKind(enum.StrEnum):
    """Kind of payment instruction inside a payment batch."""

    LEVERANDORFAKTURA = "leverandorfaktura"
    NETTOLONN = "nettolonn"
    FORSKUDDSTREKK = "forskuddstrekk"
    MVA = "mva"
    SKATT = "skatt"
    MANUELL = "manuell"


class PaymentItemStatus(enum.StrEnum):
    """Bank execution status of one credit transfer instruction."""

    VENTER = "venter"
    AKSEPTERT = "akseptert"
    BETALT = "betalt"
    AVVIST = "avvist"


class OcrFileFormat(enum.StrEnum):
    """Supported incoming KID payment file formats."""

    NETS_OCR = "nets_ocr"
    CAMT054 = "camt054"


class OcrImportStatus(enum.StrEnum):
    """Settlement progress of an imported OCR / camt.054 file."""

    IMPORTERT = "importert"
    DELVIS_BOKFORT = "delvis_bokfort"
    BOKFORT = "bokfort"


class OpenBankingProviderCode(enum.StrEnum):
    """Registered Open Banking / PSD2 aggregator providers."""

    ZTL = "ztl"
    ARITMA = "aritma"
    NEONOMICS = "neonomics"


class BankConsentStatus(enum.StrEnum):
    """Lifecycle status of a PSD2 bank account consent."""

    VENTER = "venter"
    AKTIV = "aktiv"
    UTLOP_SNART = "utlop_snart"
    UTLOPT = "utlopt"
    TILBAKEKALT = "tilbakekalt"
    FEILET = "feilet"


class PaymentBatch(Base):
    """One ISO 20022 pain.001.001.03 remittering batch awaiting approval, export, and status."""

    __tablename__ = "payment_batch"
    __table_args__ = (
        UniqueConstraint("company_id", "batch_reference", name="uq_payment_batch_ref"),
        CheckConstraint(
            "status IN ('utkast','godkjent','eksportert','sendt',"
            "'betalt','delvis_betalt','avvist')",
            name="status",
        ),
        CheckConstraint(
            "batch_kind IN ('leverandor','lonn','skatt_mva','blandet')",
            name="kind",
        ),
        CheckConstraint("total_amount >= 0", name="non_neg_total"),
        CheckConstraint("item_count >= 0", name="non_neg_count"),
        Index("ix_payment_batch_company_status", "company_id", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_pay_batch_company"),
        nullable=False,
    )
    source_bank_account_id: Mapped[int] = mapped_column(
        ForeignKey("company_bank_account.id", ondelete="RESTRICT", name="fk_pay_batch_bank_acct"),
        nullable=False,
    )
    # ISO 20022 GrpHdr/MsgId (max 35 chars), unique per company.
    batch_reference: Mapped[str] = mapped_column(String(35), nullable=False)
    batch_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    execution_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PaymentBatchStatus.UTKAST.value
    )
    # Four-eyes control: when True, approving requires a different user than created_by_user_id.
    require_two_person_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    total_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_pay_batch_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_pay_batch_approved_by"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    second_approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_pay_batch_approved2_by"),
        nullable=True,
    )
    second_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    exported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exported_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_pay_batch_exported_by"),
        nullable=True,
    )
    pain001_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pain002_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    pain002_received_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    pain002_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    source_bank_account: Mapped[CompanyBankAccount] = relationship()
    items: Mapped[list[PaymentBatchItem]] = relationship(
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="PaymentBatchItem.id",
    )


class PaymentBatchItem(Base):
    """One credit transfer instruction inside a :class:`PaymentBatch`."""

    __tablename__ = "payment_batch_item"
    __table_args__ = (
        UniqueConstraint("batch_id", "end_to_end_id", name="uq_pay_item_batch_e2e"),
        CheckConstraint("amount > 0", name="pos_amount"),
        CheckConstraint(
            "item_kind IN ('leverandorfaktura','nettolonn','forskuddstrekk',"
            "'mva','skatt','manuell')",
            name="item_kind",
        ),
        CheckConstraint(
            "status IN ('venter','akseptert','betalt','avvist')",
            name="status",
        ),
        Index("ix_pay_item_company_batch", "company_id", "batch_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_pay_item_company"),
        nullable=False,
    )
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("payment_batch.id", ondelete="CASCADE", name="fk_pay_item_batch"),
        nullable=False,
    )
    # ISO 20022 EndToEndId (max 35 chars) matching pain.002 OrgnlEndToEndId.
    end_to_end_id: Mapped[str] = mapped_column(String(35), nullable=False)
    item_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    creditor_name: Mapped[str] = mapped_column(String(140), nullable=False)
    # 11-digit Norwegian BBAN (mod-11 verified) or compact uppercase ISO 13616 IBAN.
    creditor_account: Mapped[str] = mapped_column(String(34), nullable=False)
    creditor_bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    creditor_country: Mapped[str] = mapped_column(String(2), nullable=False, default="NO")
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    kid: Mapped[str | None] = mapped_column(String(25), nullable=True)
    remittance_info: Mapped[str | None] = mapped_column(String(140), nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    supplier_invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey("supplier_invoice.id", ondelete="SET NULL", name="fk_pay_item_supp_inv"),
        nullable=True,
    )
    payroll_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="SET NULL", name="fk_pay_item_pay_run"),
        nullable=True,
    )
    employee_id: Mapped[int | None] = mapped_column(
        ForeignKey("employee.id", ondelete="SET NULL", name="fk_pay_item_employee"),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PaymentItemStatus.VENTER.value
    )
    bank_status_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    bank_status_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    batch: Mapped[PaymentBatch] = relationship(back_populates="items")


class BankConsent(Base):
    """Per-company Open Banking / PSD2 consent record with 90/180-day expiry tracking."""

    __tablename__ = "bank_consent"
    __table_args__ = (
        CheckConstraint("provider IN ('ztl','aritma','neonomics')", name="provider"),
        CheckConstraint(
            "status IN ('venter','aktiv','utlop_snart','utlopt','tilbakekalt','feilet')",
            name="status",
        ),
        CheckConstraint("valid_days IN (90, 180)", name="valid_days"),
        Index("ix_bank_consent_company_provider", "company_id", "provider"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_consent_company"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    bank_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_bank_account.id", ondelete="SET NULL", name="fk_bank_consent_acct"),
        nullable=True,
    )
    external_consent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=BankConsentStatus.VENTER.value
    )
    consent_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    valid_days: Mapped[int] = mapped_column(Integer, nullable=False, default=180)
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bank_consent_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    bank_account: Mapped[CompanyBankAccount | None] = relationship()


class OcrImportFile(Base):
    """Archived Nets OCR Giro or ISO 20022 camt.054 incoming KID payment file.

    Deduplicated per company by SHA-256 so re-uploading the same file returns
    the existing import instead of posting duplicate invoice payments.
    """

    __tablename__ = "ocr_import_file"
    __table_args__ = (
        UniqueConstraint("company_id", "sha256", name="uq_ocr_import_file_sha256"),
        UniqueConstraint("storage_key", name="uq_ocr_import_file_storage_key"),
        CheckConstraint("byte_size > 0", name="pos_size"),
        CheckConstraint("file_format IN ('nets_ocr','camt054')", name="format"),
        CheckConstraint("status IN ('importert','delvis_bokfort','bokfort')", name="status"),
        CheckConstraint(
            "total_count >= 0 AND matched_count >= 0 AND settled_count >= 0",
            name="non_neg_cnt",
        ),
        Index("ix_ocr_import_file_company_at", "company_id", "uploaded_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_ocr_file_company"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(16), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    bank_account_number: Mapped[str | None] = mapped_column(String(11), nullable=True)
    message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=OcrImportStatus.IMPORTERT.value
    )
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    settled_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0.00"))
    # List of parsed payment records with settlement pointers (voucher_id / voucher_no).
    items_json: Mapped[list[dict[str, object]]] = mapped_column(
        _JSON_PAYLOAD, nullable=False, default=list
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    uploaded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_ocr_file_uploaded_by"),
        nullable=True,
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    settled_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_ocr_file_settled_by"),
        nullable=True,
    )


class BankVoucherSplitLine(Base):
    """Link reconciling ONE posted voucher across two or more bank statement lines.

    The mirror image of :class:`~myntos.domain.bank.models.BankLineVoucherMatch`:
    used when a single posted ledger voucher (for instance a total payout or
    settlement) arrived at the bank as two or more separate bank statement lines
    whose amounts sum to the voucher's bank movement to the exact øre.
    """

    __tablename__ = "bank_voucher_split_line"
    __table_args__ = (
        UniqueConstraint("bank_line_id", name="uq_bank_voucher_split_line_id"),
        UniqueConstraint("transaction_pk", "bank_line_id", name="uq_bv_split_tx_line"),
        CheckConstraint("allocated_amount > 0", name="pos_alloc"),
        Index("ix_bv_split_company_tx", "company_id", "transaction_pk"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_bv_split_company"),
        nullable=False,
    )
    transaction_pk: Mapped[int] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="CASCADE", name="fk_bv_split_tx"),
        nullable=False,
    )
    bank_line_id: Mapped[int] = mapped_column(
        ForeignKey("bank_statement_line.id", ondelete="CASCADE", name="fk_bv_split_line"),
        nullable=False,
    )
    allocated_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    matched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    matched_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bv_split_user"),
        nullable=True,
    )

    bank_line: Mapped[BankStatementLine] = relationship()
    transaction: Mapped[Transaction] = relationship()

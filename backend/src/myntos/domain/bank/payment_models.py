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

import sqlalchemy as sa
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


class BankPaymentKind(enum.StrEnum):
    """Category of a live PSD2 outgoing payment or payroll instruction."""

    DOMESTIC = "domestic"
    CROSS_BORDER = "cross_border"
    PAYROLL = "payroll"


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
    bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(140), nullable=True)
    bank_branch: Mapped[str | None] = mapped_column(String(64), nullable=True)
    usage: Mapped[str] = mapped_column(String(16), nullable=False, default="BUSINESS")
    provider_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sca_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    last_ztl_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=BankConsentStatus.VENTER.value
    )
    consent_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    valid_days: Mapped[int] = mapped_column(Integer, nullable=False, default=180)
    granted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_sync_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa.true()
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bank_consent_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    bank_account: Mapped[CompanyBankAccount | None] = relationship()
    connected_accounts: Mapped[list[BankConnectedAccount]] = relationship(
        back_populates="consent",
        cascade="all, delete-orphan",
        order_by="BankConnectedAccount.id",
    )


class BankOnboarding(Base):
    """Per-company PSD2 aggregator onboarding record (KYC and agreement signing).

    Preserves the provider's raw lifecycle status (``Created``,
    ``AwaitingCustomerAction``, ``Processing``, ``ManualHandling``, ``Accepted``,
    ``Rejected``) and non-sensitive signer progress so multi-signer and
    resume/cancel flows work cleanly across browser sessions without storing
    personal identity numbers (``personalNumber``).
    """

    __tablename__ = "bank_onboarding"
    __table_args__ = (
        CheckConstraint("provider IN ('ztl','aritma','neonomics')", name="provider"),
        Index("ix_bank_onboarding_company_prov", "company_id", "provider"),
        Index("ix_bank_onboarding_ext_id", "external_onboarding_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_onboard_company"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(24), nullable=False, default="ztl")
    ais_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa.false()
    )
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="NO")
    organization_number: Mapped[str] = mapped_column(String(32), nullable=False)
    external_onboarding_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="Created")
    signing_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    signers_json: Mapped[list[dict[str, object]]] = mapped_column(
        _JSON_PAYLOAD, nullable=False, default=list
    )
    onboarding_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    redirect_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    international_payments_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    international_payments_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    last_ztl_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bank_onboard_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankConnectedAccount(Base):
    """Bank-assigned AIS account ID discovered under an active :class:`BankConsent`.

    Account IDs are opaque per-consent identifiers issued by the bank: they can
    differ across consents and change when a consent is renewed, so they are
    stored explicitly here rather than reconstructed from BBAN or IBAN.
    """

    __tablename__ = "bank_connected_account"
    __table_args__ = (
        CheckConstraint("provider IN ('ztl','aritma','neonomics')", name="provider"),
        UniqueConstraint("consent_id", "external_account_id", name="uq_bank_conn_acct_ext"),
        Index("ix_bank_conn_acct_company", "company_id", "provider"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_conn_acct_company"),
        nullable=False,
    )
    consent_id: Mapped[int] = mapped_column(
        ForeignKey("bank_consent.id", ondelete="CASCADE", name="fk_bank_conn_acct_consent"),
        nullable=False,
    )
    company_bank_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_bank_account.id", ondelete="SET NULL", name="fk_bank_conn_acct_ba"),
        nullable=True,
    )
    provider: Mapped[str] = mapped_column(String(24), nullable=False, default="ztl")
    external_account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str | None] = mapped_column(String(140), nullable=True)
    bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    bban: Mapped[str | None] = mapped_column(String(34), nullable=True)
    iban: Mapped[str | None] = mapped_column(String(34), nullable=True)
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    account_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    owner_name: Mapped[str | None] = mapped_column(String(140), nullable=True)
    booked_balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    available_balance: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    balance_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    balance_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Tracks unattended AIS calls per Oslo calendar day to obey PSD2 RTS Art. 36(5)
    # (max 4 unattended AIS accesses per 24h without PSU present).
    last_auto_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    auto_sync_window_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    auto_sync_window_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    consent: Mapped[BankConsent] = relationship(back_populates="connected_accounts")
    company_bank_account: Mapped[CompanyBankAccount | None] = relationship()


class BankPaymentInstruction(Base):
    """Persisted live PSD2 payment or payroll instruction (domestic, cross-border/FX, payroll).

    Payment creation and bank approval (SCA) are separate resources in ZTL V2.
    Persisting the instruction before approval guarantees that aborting BankID
    or closing the browser never orphans an unsigned payment: the user can
    resume and start a fresh approval (or 2nd-approver four-eyes signing for
    ``PartlySigned``) directly from Myntos.
    """

    __tablename__ = "bank_payment_instruction"
    __table_args__ = (
        CheckConstraint("provider IN ('ztl','aritma','neonomics')", name="provider"),
        CheckConstraint("kind IN ('domestic','cross_border','payroll')", name="kind"),
        CheckConstraint("amount > 0", name="pos_amount"),
        Index("ix_bank_pay_instr_company_at", "company_id", "created_at"),
        Index("ix_bank_pay_instr_ext_id", "external_payment_id"),
        Index("ix_bank_pay_instr_supp_inv", "company_id", "supplier_invoice_id"),
        Index("ix_bank_pay_instr_mva", "company_id", "mva_filing_id"),
        Index("ix_bank_pay_instr_e2e", "company_id", "end_to_end_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_pay_instr_company"),
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(24), nullable=False, default="ztl")
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default=BankPaymentKind.DOMESTIC.value
    )
    basket_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payment_batch_id: Mapped[int | None] = mapped_column(
        ForeignKey("payment_batch.id", ondelete="SET NULL", name="fk_bank_pay_instr_batch"),
        nullable=True,
    )
    payment_batch_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("payment_batch_item.id", ondelete="SET NULL", name="fk_bank_pay_instr_bitem"),
        nullable=True,
    )
    consent_id: Mapped[int | None] = mapped_column(
        ForeignKey("bank_consent.id", ondelete="SET NULL", name="fk_bank_pay_instr_consent"),
        nullable=True,
    )
    connected_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("bank_connected_account.id", ondelete="SET NULL", name="fk_bank_pay_instr_acct"),
        nullable=True,
    )
    payroll_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("payroll_run.id", ondelete="SET NULL", name="fk_bank_pay_instr_prun"),
        nullable=True,
    )
    supplier_invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey("supplier_invoice.id", ondelete="SET NULL", name="fk_bank_pay_instr_supp_inv"),
        nullable=True,
    )
    mva_filing_id: Mapped[int | None] = mapped_column(
        ForeignKey("mva_filing.id", ondelete="SET NULL", name="fk_bank_pay_instr_mva"),
        nullable=True,
    )
    settled_transaction_pk: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL", name="fk_bank_pay_instr_settled_tx"),
        nullable=True,
    )

    external_payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    external_approval_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    external_cancellation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    end_to_end_id: Mapped[str] = mapped_column(String(64), nullable=False)

    source_account: Mapped[str] = mapped_column(String(34), nullable=False)
    source_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    creditor_name: Mapped[str] = mapped_column(String(140), nullable=False)
    creditor_account: Mapped[str] = mapped_column(String(34), nullable=False)
    creditor_bic: Mapped[str | None] = mapped_column(String(11), nullable=True)
    creditor_country: Mapped[str] = mapped_column(String(2), nullable=False, default="NO")
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    remittance_type: Mapped[str] = mapped_column(String(20), nullable=False, default="message")
    kid: Mapped[str | None] = mapped_column(String(25), nullable=True)
    message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    purpose_code: Mapped[str | None] = mapped_column(String(8), nullable=True)

    # Cross-border / FX quote snapshot returned verbatim by ZTL (never recomputed).
    cost_amount: Mapped[Decimal | None] = mapped_column(MONEY, nullable=True)
    cost_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    exchange_rate: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quote_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_forward: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fx_terms_accepted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    insufficient_balance_warned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    # Raw provider status and reason preserved verbatim to tolerate contract growth.
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="Unsigned")
    status_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status_reason_text: Mapped[str | None] = mapped_column(String(500), nullable=True)
    approval_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approval_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    cancellation_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cancellation_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Per-recipient payroll status entries for kind="payroll".
    payroll_transactions_json: Mapped[list[dict[str, object]] | None] = mapped_column(
        _JSON_PAYLOAD, nullable=True
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_ztl_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_status_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bank_pay_instr_user"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    payment_batch_item: Mapped[PaymentBatchItem | None] = relationship()


class BankWebhookEvent(Base):
    """Idempotency ledger for verified inbound Open Banking lifecycle webhooks.

    Deduplicates retries by ``(provider, event_id)`` and records ``occurred_at``
    so out-of-order delayed deliveries never overwrite a newer resource state.
    Contains only event envelope metadata, never secrets or personal data.
    """

    __tablename__ = "bank_webhook_event"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_bank_webhook_event_id"),
        Index("ix_bank_webhook_event_res", "provider", "resource_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(24), nullable=False, default="ztl")
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    delivery_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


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


class BankPaymentFeeAgreement(Base):
    """Per-company explicit billing agreement for pay-per-payment PSD2 fees.

    Captures the consenting human user, timestamp, terms version, and price and
    monthly threshold snapshots per Norwegian e-commerce law (ehandelsloven
    §§ 11-12) before any outgoing live PSD2 payment can be initiated or approved.
    """

    __tablename__ = "bank_payment_fee_agreement"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_bank_fee_agree_company"),
        CheckConstraint(
            "domestic_fee_nok >= 0 AND payroll_fee_nok >= 0 "
            "AND international_fee_nok >= 0 AND billing_threshold_nok >= 0",
            name="non_neg_rates",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_fee_agree_company"),
        nullable=False,
    )
    accepted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa.false()
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_bank_fee_agree_user"),
        nullable=True,
    )
    terms_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    domestic_fee_nok: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("2.50")
    )
    payroll_fee_nok: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("5.00"))
    international_fee_nok: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("0.00")
    )
    billing_threshold_nok: Mapped[Decimal] = mapped_column(
        MONEY, nullable=False, default=Decimal("100.00")
    )
    billing_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class BankPaymentFeeEntry(Base):
    """Idempotent per-transaction fee ledger entry for completed PSD2 payments.

    Each completed domestic payment (NOK 2.50), completed domestic employee
    salary transaction inside a payroll (NOK 5.00), or completed international
    payment (NOK 0.00) produces exactly one row keyed by
    ``(company_id, transaction_ref)``. Entries accumulate across months until
    closed-month unbilled fees reach the company's monthly invoicing threshold
    (default NOK 100.00 excl. VAT).
    """

    __tablename__ = "bank_payment_fee_entry"
    __table_args__ = (
        UniqueConstraint("company_id", "transaction_ref", name="uq_bank_fee_company_txref"),
        CheckConstraint("kind IN ('domestic','payroll','cross_border')", name="kind"),
        CheckConstraint("unit_price_excl_vat >= 0", name="non_neg_fee"),
        Index("ix_bank_fee_entry_unbilled", "company_id", "invoiced_at", "occurred_at"),
        Index("ix_bank_fee_entry_instr", "instruction_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE", name="fk_bank_fee_entry_company"),
        nullable=False,
    )
    instruction_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "bank_payment_instruction.id",
            ondelete="SET NULL",
            name="fk_bank_fee_entry_instr",
        ),
        nullable=True,
    )
    transaction_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    unit_price_excl_vat: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="NOK")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    invoiced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    billing_invoice_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    billing_period_month: Mapped[str | None] = mapped_column(String(7), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

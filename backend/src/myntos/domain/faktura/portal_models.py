"""Database models for the customer document portal, EEA document email log,
customer groups, invoice extra attachments, and scheduled auto-purring plans.

Kept in a dedicated module alongside :mod:`myntos.domain.faktura.models` so the
core statutory invoice schema stays focused on bokføringsforskriften § 5-1.

All constraints and indexes keep PostgreSQL identifiers strictly ``<= 63`` bytes,
and every ``app_user.id`` foreign key is nullable with ``ON DELETE SET NULL`` so
GDPR account erasure (docs/gdpr.md) never blocks or orphans company history.
"""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from myntos.core.clock import utc_now
from myntos.db.base import Base
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.ledger.models import Company, Party
from myntos.domain.tilbud.models import Quote


class ShareDocumentKind(enum.StrEnum):
    """Document type exposed through an opaque customer portal link."""

    FAKTURA = "faktura"
    TILBUD = "tilbud"


class DocumentEmailKind(enum.StrEnum):
    """Kind of business document sent through the dedicated EEA document mailer."""

    FAKTURA = "faktura"
    TILBUD = "tilbud"
    PURRING = "purring"
    LONNSSLIPP = "lonnsslipp"
    FRIST = "frist"


class DocumentEmailStatus(enum.StrEnum):
    """Recorded delivery outcome in :class:`DocumentEmailLog`."""

    SENDT = "sendt"
    FEILET = "feilet"


class DocumentShareLink(Base):
    """An opaque, revocable link giving a customer browser read access to one
    invoice or quote under ``/vis-dokument/#token=...``.

    Only the SHA-256 digest (``token_hash``) is stored; the raw 256-bit token is
    returned once on creation so a leaked database dump cannot open customer
    documents. Read receipts (``first_viewed_at``, ``last_viewed_at``,
    ``view_count``) and online quote decisions (``accepted_by_name``,
    ``accepted_at``, ``declined_reason``) are tracked directly on the link row.
    """

    __tablename__ = "document_share_link"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_doc_share_link_token_hash"),
        CheckConstraint("view_count >= 0", name="view_count_non_neg"),
        CheckConstraint(
            "(document_kind = 'faktura' AND sales_document_id IS NOT NULL AND quote_id IS NULL) "
            "OR (document_kind = 'tilbud' AND quote_id IS NOT NULL AND sales_document_id IS NULL)",
            name="target_matches_kind",
        ),
        Index("ix_doc_share_link_company_id", "company_id"),
        Index("ix_doc_share_link_sales_doc", "company_id", "sales_document_id"),
        Index("ix_doc_share_link_quote", "company_id", "quote_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    document_kind: Mapped[ShareDocumentKind] = mapped_column(
        Enum(
            ShareDocumentKind,
            name="document_share_kind",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    sales_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_document.id", ondelete="CASCADE", name="fk_doc_share_link_sales_doc"),
        nullable=True,
    )
    quote_id: Mapped[int | None] = mapped_column(
        ForeignKey("quote.id", ondelete="CASCADE", name="fk_doc_share_link_quote"),
        nullable=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    view_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    accepted_by_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    declined_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_doc_share_link_created_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    company: Mapped[Company] = relationship()
    sales_document: Mapped[SalesDocument | None] = relationship()
    quote: Mapped[Quote | None] = relationship()


class DocumentEmailLog(Base):
    """Audit trail of outbound business documents handed to the EEA mail transport.

    Strictly separate from account-level Cloudflare mail (invitations, password
    resets). Records who sent which document, to which recipient, and whether the
    EEA SMTP/HTTP transport accepted the message.
    """

    __tablename__ = "document_email_log"
    __table_args__ = (
        Index("ix_doc_email_log_company_sent", "company_id", "sent_at"),
        Index("ix_doc_email_log_company_ref", "company_id", "document_kind", "document_ref_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    document_kind: Mapped[DocumentEmailKind] = mapped_column(
        Enum(
            DocumentEmailKind,
            name="document_email_kind",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    document_ref_id: Mapped[int] = mapped_column(Integer, nullable=False)
    recipient_email: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[DocumentEmailStatus] = mapped_column(
        Enum(
            DocumentEmailStatus,
            name="document_email_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sent_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_doc_email_log_sent_by"),
        nullable=True,
    )
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    company: Mapped[Company] = relationship()


class CustomerGroup(Base):
    """A named group of customers used for one-click mass draft invoicing."""

    __tablename__ = "customer_group"
    __table_args__ = (
        UniqueConstraint("company_id", "name", name="uq_customer_group_company_name"),
        CheckConstraint(
            "default_payment_terms_days >= 0 AND default_payment_terms_days <= 365",
            name="terms_days_range",
        ),
        Index("ix_customer_group_company_id", "company_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    default_payment_terms_days: Mapped[int] = mapped_column(Integer, default=14, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    company: Mapped[Company] = relationship()
    members: Mapped[list[CustomerGroupMember]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="CustomerGroupMember.id",
    )


class CustomerGroupMember(Base):
    """Link row assigning one customer (:class:`Party`) to a :class:`CustomerGroup`."""

    __tablename__ = "customer_group_member"
    __table_args__ = (
        UniqueConstraint("group_id", "party_id", name="uq_cust_group_member_pair"),
        Index("ix_cust_group_member_company", "company_id", "group_id"),
        Index("ix_cust_group_member_party", "company_id", "party_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    group_id: Mapped[int] = mapped_column(
        ForeignKey("customer_group.id", ondelete="CASCADE", name="fk_cust_group_member_group"),
        nullable=False,
    )
    party_id: Mapped[int] = mapped_column(
        ForeignKey("party.id", ondelete="CASCADE", name="fk_cust_group_member_party"),
        nullable=False,
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    group: Mapped[CustomerGroup] = relationship(back_populates="members")
    party: Mapped[Party] = relationship()


class InvoiceExtraAttachment(Base):
    """Supplementary file (timesheet, specification, receipt, spreadsheet) attached
    to a sales invoice for EHF embedding (Peppol BIS Billing 3.0
    ``cac:AdditionalDocumentReference``), customer portal download, and EEA email
    delivery.

    Files with a Peppol-allowed MIME type attached before the invoice is issued are
    embedded in the frozen ``SalesDocument.ehf_xml`` at issue time and stamped
    ``included_in_ehf = True``, after which they cannot be deleted because they
    form part of the issued electronic sales document.

    Distinct from :class:`~myntos.domain.bilag.models.Attachment`, which stores
    append-only statutory voucher documentation for the general ledger.
    """

    __tablename__ = "invoice_extra_attachment"
    __table_args__ = (
        UniqueConstraint("storage_key", name="uq_inv_extra_att_storage_key"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        Index("ix_inv_extra_att_company_doc", "company_id", "sales_document_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    sales_document_id: Mapped[int] = mapped_column(
        ForeignKey("sales_document.id", ondelete="CASCADE", name="fk_inv_extra_att_sales_doc"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Optional human-readable description carried into UBL cbc:DocumentDescription.
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Stamped True at issue() once embedded in SalesDocument.ehf_xml; blocks deletion.
    included_in_ehf: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    uploaded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_inv_extra_att_uploaded_by"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    sales_document: Mapped[SalesDocument] = relationship()


class AutoPurringPlan(Base):
    """Per-company configuration for scheduled Norwegian reminder escalation.

    Timing thresholds respect Norwegian debt-collection legislation:
    - ``reminder_days_after_due``: informal ``betalingspaminnelse`` (no fee), default 7 days.
    - ``purring_days_after_due``: formal ``purring`` with statutory fee, ``>= 14`` days
      after original due date (inkassoforskriften § 1-2), default 15 days.
    - ``inkassovarsel_days_after_due``: formal ``inkassovarsel`` (inkassoloven § 9),
      ``>= 14`` days after original due date and at least 14 days after formal purring,
      default 30 days.
    """

    __tablename__ = "auto_purring_plan"
    __table_args__ = (
        UniqueConstraint("company_id", name="uq_auto_purring_plan_company"),
        CheckConstraint(
            "reminder_days_after_due >= 1 AND reminder_days_after_due <= 180",
            name="reminder_days_range",
        ),
        CheckConstraint(
            "purring_days_after_due >= 14 AND purring_days_after_due <= 365",
            name="purring_days_range",
        ),
        CheckConstraint(
            "inkassovarsel_days_after_due >= 14 AND inkassovarsel_days_after_due <= 365",
            name="inkasso_days_range",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reminder_days_after_due: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    purring_days_after_due: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    inkassovarsel_days_after_due: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    include_default_interest: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    auto_email_via_eea: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL", name="fk_auto_purring_plan_updated_by"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    company: Mapped[Company] = relationship()

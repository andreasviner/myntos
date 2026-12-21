"""ORM models for company email inbox addresses and received email invoice attachments.

Neither table holds a foreign key to ``app_user`` (following the same GDPR
tombstone principle as :mod:`myntos.domain.peppol.models`): who booked an
incoming email invoice is recorded on the resulting posted voucher's
``created_by_user_id``.
"""

from __future__ import annotations

import enum
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from myntos.core.clock import utc_now
from myntos.db.base import Base


class SenderPolicy(enum.StrEnum):
    """How strictly a company's email inbox filters incoming senders."""

    # Accept mail from any sender, displaying sender identity, auth checks
    # (SPF/DKIM/DMARC), and warnings for unknown or mismatched senders.
    ALLE_MED_VARSEL = "alle_med_varsel"
    # Accept mail only from verified company members or explicitly approved
    # sender addresses/domains; silently reject everything else before storage.
    KUN_GODKJENTE = "kun_godkjente"


class MailDocumentStatus(enum.StrEnum):
    """Lifecycle of an email attachment in the company's Mottatt inbox."""

    # Received and waiting to be reviewed and booked.
    NY = "ny"
    # Booked as an immutable voucher in the ledger, with the file copied into
    # the append-only bilag archive.
    BOKFORT = "bokfort"
    # Dismissed (spam, duplicate, or not a bilag). Retained for auditability
    # until the company's books are purged after statutory retention.
    AVVIST = "avvist"
    # Unconfirmed HTML/text-only email converted to PDF and quarantined in
    # Søppelpost. Automatically deleted (row + stored PDF) after 30 days unless
    # moved to Mottatt (ny) or approved via sender allowlist.
    SPAM = "spam"


class CompanyInboxAddress(Base):
    """A company's dedicated ``<local_part>@myntos.no`` email address for bilag intake.

    Allocated automatically when a company is created (for example ``Test AS``
    -> ``test@myntos.no``, falling back to ``testas@myntos.no`` and numbered
    suffixes if taken or reserved). ``enabled`` is switched off when a company
    is closed so mail cannot keep arriving in locked books.
    """

    __tablename__ = "company_inbox_address"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("company.id", ondelete="CASCADE"), unique=True
    )
    local_part: Mapped[str] = mapped_column(String(64), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sender_policy: Mapped[SenderPolicy] = mapped_column(
        Enum(
            SenderPolicy,
            name="mottak_sender_policy",
            native_enum=False,
            length=32,
            values_callable=lambda e: [m.value for m in e],
        ),
        default=SenderPolicy.ALLE_MED_VARSEL,
    )
    # JSON array of normalised lowercase entries: either full addresses
    # ("faktura@leverandor.no") or domain rules ("@leverandor.no").
    allowed_senders_json: Mapped[str] = mapped_column(Text, default="[]")
    # When set to a future UTC timestamp, temporarily disables the hourly email
    # rate limit for bulk forwarding bursts (e.g. before MVA or year-end deadlines).
    bulk_import_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When true (default) and the company has KI enabled, newly received Mottatt
    # documents (status == "ny", never Søppelpost) are automatically analysed in
    # the background at ``auto_analyze_level`` (default "free" = Løynd Lite) to
    # prefill amount, date, category, VAT, and description before the user opens them.
    auto_analyze_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    auto_analyze_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="free", server_default="free"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class MailDocumentSource(enum.StrEnum):
    """How a Mottatt document arrived in the company's inbox."""

    # Forwarded or sent to the company's @myntos.no inbox address.
    EPOST = "epost"
    # Uploaded directly in Myntos by an authenticated company member (or key).
    OPPLASTING = "opplasting"


class IncomingMailDocument(Base):
    """One validated invoice or receipt attachment in Mottatt (email or direct upload).

    An email carrying two PDFs produces two rows sharing ``message_id`` with
    distinct ``attachment_index`` values, so each invoice can be booked or
    dismissed independently. Direct uploads from ``POST .../mottak/last-opp``
    use ``source_kind = "opplasting"`` so they carry no fake SPF/DKIM warnings.
    The raw file bytes live in ``DocumentStorage`` (EU R2 in production) under
    ``storage_key``.
    """

    __tablename__ = "incoming_mail_document"
    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "message_id",
            "attachment_index",
            name="uq_incoming_mail_company_message_att",
        ),
        Index("ix_incoming_mail_company_status", "company_id", "status"),
        Index("ix_incoming_mail_company_received", "company_id", "received_at"),
        Index("ix_incoming_mail_spam_expires", "status", "spam_expires_at"),
        Index("ix_incoming_mail_company_sha256", "company_id", "sha256"),
        Index("ix_incoming_mail_company_body_fp", "company_id", "body_fingerprint"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("company.id", ondelete="CASCADE"))
    # "epost" for inbound email attachments, "opplasting" for direct uploads.
    source_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MailDocumentSource.EPOST.value, server_default="epost"
    )
    message_id: Mapped[str] = mapped_column(String(255))
    attachment_index: Mapped[int] = mapped_column(Integer)
    sender_email: Mapped[str] = mapped_column(String(320))
    sender_name: Mapped[str | None] = mapped_column(String(255))
    envelope_from: Mapped[str] = mapped_column(String(320))
    reply_to: Mapped[str | None] = mapped_column(String(320))
    recipient_address: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(500), default="")
    # Plain-text excerpt only (never HTML), capped at 1000 characters.
    body_excerpt: Mapped[str | None] = mapped_column(Text)
    # Authentication results parsed from the outermost Authentication-Results header.
    spf_result: Mapped[str | None] = mapped_column(String(32))
    dkim_result: Mapped[str | None] = mapped_column(String(32))
    dmarc_result: Mapped[str | None] = mapped_column(String(32))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(128))
    byte_size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str] = mapped_column(String(512), unique=True)
    # True when the stored PDF was rendered from an email body (HTML/plain text)
    # because the email carried no validated PDF/image attachment.
    rendered_from_body: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Original RFC 5322 ``Date:`` header from the email when present.
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Raw RFC 5322 ``.eml`` archive retained alongside body-rendered PDFs so
    # auditors can cryptographically verify the SHA-256 hash printed in the PDF footer.
    raw_eml_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    raw_eml_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Cached KI booking proposal (JSON matching SuggestionResponse) computed
    # automatically on Mottatt intake (never Søppelpost) or refreshed manually.
    ai_suggestion_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_analyzed_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Deterministic local metadata hints extracted on ingest (zero AI, zero network)
    # to rank unhandled Mottatt receipts against bank statement lines. Always nullable:
    # scanned photos or foreign-currency bills leave uncertain fields as NULL.
    hint_gross_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    hint_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    hint_vendor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    hint_invoice_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    hint_kid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    hint_is_credit_note: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    status: Mapped[MailDocumentStatus] = mapped_column(
        Enum(
            MailDocumentStatus,
            name="mottak_mail_status",
            native_enum=False,
            length=16,
            values_callable=lambda e: [m.value for m in e],
        ),
        default=MailDocumentStatus.NY,
    )
    voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey("gl_transaction.id", ondelete="SET NULL")
    )
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    booked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set to received_at + retention (default 30 days) while status == "spam";
    # cleared to NULL once rescued into Mottatt so retained records are never purged.
    spam_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Deterministic SHA-256 fingerprint of normalised sender + stripped subject +
    # readable email body for attachment-less emails so manual double-forwards and
    # duplicate spam blasts are detected even when Message-ID and PDF timestamps differ.
    body_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Non-null when deterministic duplicate checks on ingest matched an existing
    # Mottatt item or non-reversed booked voucher (flagged as "Mulig duplikat",
    # never silently dropped for legitimate Mottatt forwards).
    possible_duplicate_of_mail_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "incoming_mail_document.id",
            name="fk_incoming_mail_dup_mail",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    possible_duplicate_of_voucher_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "gl_transaction.id",
            name="fk_incoming_mail_dup_voucher",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    # Machine code: "same_file" | "same_email_body" | "same_invoice_number" | "same_amount_and_date"
    possible_duplicate_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

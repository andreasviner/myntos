"""Pydantic request and response schemas for Mottatt (inbound email & uploads)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from myntos.api.v1.cashflow.schemas import (
    _MAX_MONEY_AMOUNT,
    _MAX_PG_INT32,
    CompositeLineRequest,
    _validate_decimal_exponent,
)
from myntos.domain.ledger.service import MAX_COMPOSITE_PARTS, PaymentMethod
from myntos.domain.mottak.auto_ki import AutoAnalyzeLevel
from myntos.domain.mottak.duplicates import DuplicateReason
from myntos.domain.mottak.models import MailDocumentStatus, SenderPolicy
from myntos.domain.mottak.service import SenderTrust


class IncomingCountsResponse(BaseModel):
    """Live incoming invoice and Søppelpost counts in Mottatt (no approval required)."""

    # Total unhandled (``ny``) incoming invoices across EHF and e-mail (excludes Søppelpost).
    total: int
    # Unhandled (``ny``) EHF invoices and credit notes received over Peppol.
    ehf: int
    # Unhandled (``ny``) e-mail invoices and receipts waiting in Mottatt.
    epost: int
    # Unconfirmed HTML/text-only emails currently sitting in Søppelpost
    # (auto-deleted after 30 days unless moved to Mottatt).
    spam: int = 0
    # Total Mottatt e-mail items across ``ny``, ``bokfort``, and ``avvist`` (excludes ``spam``).
    epost_totalt: int = 0
    # Booked (``bokfort``) Mottatt e-mail items.
    epost_bokfort: int = 0
    # Dismissed (``avvist``) Mottatt e-mail items.
    epost_avvist: int = 0
    # Unhandled (``ny``) Mottatt e-mail items flagged as a possible duplicate.
    epost_mulige_duplikater: int = 0


class InboundEmailWebhookResponse(BaseModel):
    status: str
    stored: int
    skipped_attachments: int = 0
    dropped_attachments: int = 0
    dropped_attachment_names: list[str] = Field(default_factory=list)
    warning: str | None = None
    reason: str | None = None


class SpamSenderClusterResponse(BaseModel):
    """An unapproved sender with multiple emails currently waiting in Søppelpost."""

    sender_email: str
    count: int
    latest_received_at: datetime


class InboundEmailSettingsResponse(BaseModel):
    # Whether this Myntos deployment has inbound email intake configured.
    available: bool
    # Full email address assigned to this company (e.g. ``test@myntos.no``).
    address: str
    local_part: str
    domain: str
    # Whether the company's email inbox currently accepts incoming mail.
    enabled: bool
    # ``alle_med_varsel`` (default) or ``kun_godkjente`` (strict allowlist).
    sender_policy: SenderPolicy
    # Approved external sender emails (``faktura@leverandor.no``) and domain
    # rules (``@leverandor.no``).
    allowed_senders: list[str]
    # Verified email addresses of active company members, always recognised as
    # trusted senders in both policies.
    member_emails: list[str]
    # Current number of unconfirmed HTML/text-only emails waiting in Søppelpost
    # (auto-deleted after 30 days unless moved to Mottatt).
    spam_count: int = 0
    # Non-null while temporary bulk-import mode is active (hourly email rate limit
    # lifted until this UTC timestamp, auto-expires after 1-72 hours).
    bulk_import_until: datetime | None = None
    # Effective hourly email intake limit for non-spam mail when bulk-import mode is off.
    hourly_limit: int = 500
    # Maximum active items kept in Søppelpost per company (FIFO ring buffer).
    spam_max_items: int = 300
    # Number of distinct unapproved senders with >= 3 emails sitting in Søppelpost.
    spam_cluster_count: int = 0
    # Unapproved senders that currently have >= 3 emails sitting in Søppelpost,
    # surfaced so admins can approve them and move all waiting emails in one click.
    # Omitted (empty list) for external agent keys until direct Mottatt email
    # reading is approved on the key; ``spam_count`` and ``spam_cluster_count``
    # stay populated without approval.
    spam_sender_clusters: list[SpamSenderClusterResponse] = Field(default_factory=list)
    # Whether newly received Mottatt documents (status == "ny", never Søppelpost)
    # are automatically analysed in the background when the company has KI enabled.
    auto_analyze_enabled: bool = True
    # KI level used for automatic background analysis ("free" = Løynd Lite by default).
    auto_analyze_level: AutoAnalyzeLevel = "free"


class BulkImportModeRequest(BaseModel):
    # True to lift the hourly email limit for ``hours`` hours; false to turn it off immediately.
    enabled: bool = True
    # Duration in hours (1-72, default 24) when ``enabled=true``.
    hours: int = Field(default=24, ge=1, le=72)


class BulkImportModeResponse(BaseModel):
    enabled: bool
    bulk_import_until: datetime | None
    settings: InboundEmailSettingsResponse


class UpdateInboundEmailSettingsRequest(BaseModel):
    enabled: bool | None = None
    sender_policy: SenderPolicy | None = None
    allowed_senders: list[str] | None = Field(default=None, max_length=250)
    auto_analyze_enabled: bool | None = None
    auto_analyze_level: AutoAnalyzeLevel | None = None


class AddAllowedSenderRequest(BaseModel):
    # Full sender email address (``receipts@stripe.com``) or domain rule
    # (``@stripe.com``) to add to this company's approved Mottatt senders.
    sender: str = Field(min_length=3, max_length=320)
    # When true (default), any emails currently sitting in Søppelpost from this
    # sender or domain are immediately moved into Mottatt (``status=ny``).
    move_spam_to_inbox: bool = True


class AddAllowedSenderResponse(BaseModel):
    # Normalised lowercase rule added (or already present).
    sender: str
    # Whether the rule was already on the approved-sender list.
    already_approved: bool
    # How many quarantined Søppelpost emails from this sender were moved to Mottatt.
    rescued_from_spam: int
    # Fresh inbox settings including the updated ``allowed_senders`` and ``spam_count``.
    settings: InboundEmailSettingsResponse


class IncomingMailSummaryResponse(BaseModel):
    id: int
    # "epost" for items received via @myntos.no, "opplasting" for direct uploads.
    source_kind: Literal["epost", "opplasting"] = "epost"
    # Correlation ID shared by sibling attachments from the same email or upload batch.
    message_id: str | None = None
    sender_email: str
    sender_name: str | None
    envelope_from: str
    reply_to: str | None
    recipient_address: str
    subject: str
    spf_result: str | None
    dkim_result: str | None
    dmarc_result: str | None
    sender_trust: SenderTrust
    security_warnings: list[str]
    # Non-security intake notices (for example when an email exceeded the
    # 10-attachment cap and extra attachments were skipped).
    intake_warnings: list[str] = Field(default_factory=list)
    filename: str
    content_type: str
    byte_size: int
    # True when the PDF was rendered from the email body (HTML/plain text)
    # because the email carried no validated PDF/image attachment.
    rendered_from_body: bool = False
    # Original RFC 5322 Date: header from the inbound email when present.
    sent_at: datetime | None = None
    # Timestamp and KI level of the latest automatic or manual KI analysis on this item.
    ai_analyzed_at: datetime | None = None
    ai_analyzed_level: str | None = None
    ai_type_label: str | None = None
    # Local deterministic hints extracted on ingest (zero AI, zero network).
    hint_gross_amount: Decimal | None = None
    hint_date: date | None = None
    hint_vendor: str | None = None
    hint_invoice_number: str | None = None
    hint_kid: str | None = None
    hint_is_credit_note: bool = False
    status: MailDocumentStatus
    voucher_id: int | None
    supplier_invoice_id: int | None = None
    received_at: datetime
    booked_at: datetime | None
    dismissed_at: datetime | None
    # Non-null while status == "spam": UTC timestamp when the item will be
    # automatically purged unless rescued into Mottatt.
    spam_expires_at: datetime | None = None
    # Non-null when deterministic duplicate checks matched an existing Mottatt
    # item or active booked voucher (always stored, never silently dropped).
    possible_duplicate_of_mail_id: int | None = None
    possible_duplicate_of_voucher_id: int | None = None
    possible_duplicate_reason: DuplicateReason | None = None


class IncomingMailDetailResponse(IncomingMailSummaryResponse):
    message_id: str
    attachment_index: int
    body_excerpt: str | None
    sha256: str
    # True when the original raw RFC 5322 .eml file is archived alongside a
    # body-rendered PDF and downloadable at GET .../mottak/epost/{mail_id}/eml.
    has_raw_eml: bool = False
    # Full 64-character SHA-256 digest of the archived raw .eml file.
    raw_eml_sha256: str | None = None
    # Cached KI booking suggestion (same shape as SuggestionResponse) populated
    # automatically on Mottatt intake (never Søppelpost) or via manual analysis.
    ai_suggestion: dict[str, Any] | None = None


class BookIncomingMailRequest(BaseModel):
    # Category from GET /api/v1/companies/{company_id}/cashflow/types
    # (for example ``varekjop`` or ``datakostnad``). Optional when
    # ``account_number`` is supplied to book directly against any active,
    # non-locked account in the company's kontoplan.
    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    # Payment or invoice date (YYYY-MM-DD).
    occurred_on: date
    # Gross amount in NOK (VAT included), as a decimal string. Required for
    # single-line booking; may be omitted when ``lines`` specifies a composite
    # multi-line voucher.
    gross_amount: Decimal | None = Field(default=None, gt=0, le=_MAX_MONEY_AMOUNT)
    # Optional composite voucher lines (2 to 40). When provided, posts one
    # composite voucher (``sammensatt`` when paid, or multi-line supplier
    # invoice onto 2400 when ``as_supplier_invoice=true``) and archives the
    # received attachment on it.
    lines: list[CompositeLineRequest] | None = Field(
        default=None, min_length=2, max_length=MAX_COMPOSITE_PARTS
    )
    # Voucher text. Defaults to the email subject or attachment filename.
    description: str | None = Field(default=None, min_length=1, max_length=255)
    # Input VAT code override (e.g. "1", "11", "13", "0"). Defaults to the
    # category's default.
    tax_code: str | None = Field(default=None, max_length=32)
    payment_method: PaymentMethod = PaymentMethod.BANK
    party_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    # Active 4-digit NS 4102 account number from the company's kontoplan
    # (e.g. "6600", "1700", "2910"). May be sent on its own (without
    # ``type_code``) or as a same-type override alongside ``type_code``.
    account_number: str | None = Field(default=None, max_length=32)
    dimension_value_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] = Field(
        default_factory=list, max_length=9
    )
    # Optional project (time_project.id) shortcut; resolves and merges the
    # project's unified SAF-T PROSJEKT dimension value automatically.
    project_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    # Additional unhandled (status="ny") Innboks documents to archive onto the
    # same posted voucher in one atomic transaction (at most 10).
    extra_mail_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] = Field(
        default_factory=list, max_length=10
    )
    # Book onto 2400 Leverandørgjeld as an unpaid supplier invoice instead of a
    # paid cash-flow entry against 1920/1900. Requires party_id and invoice_number.
    as_supplier_invoice: bool = False
    # Book as a private outlay paid out of pocket by the owner or an employee
    # instead of from the company's bank/cash/credit card. Credits 2060
    # Privatkonto on ENK/ANS/DA/PRIVAT (or 2910 when paid_by_role="ansatt"),
    # and credits 2910 Gjeld til ansatte (or 2915 Kortsiktig gjeld til aksjonær
    # when paid_by_role="eier") on AS/ASA/NUF/etc. Cannot be combined with
    # as_supplier_invoice=true.
    paid_privately: bool = False
    paid_by_role: Literal["eier", "ansatt"] | None = None
    paid_by_name: str | None = Field(default=None, max_length=200)
    invoice_number: str | None = Field(default=None, max_length=128)
    due_date: date | None = None
    payment_reference: str | None = Field(default=None, max_length=64)
    supplier_bank_account: str | None = Field(default=None, max_length=32)
    is_credit_note: bool = False
    # Explicit duplicate confirmation when booking onto 2400 if the same
    # (supplier, invoice_number) already exists as an active supplier invoice.
    allow_duplicate: bool = False

    @field_validator("gross_amount")
    @classmethod
    def _validate_gross_amount(cls, value: Decimal | None) -> Decimal | None:
        return _validate_decimal_exponent(value)

    @model_validator(mode="after")
    def _require_type_or_account(self) -> BookIncomingMailRequest:
        if self.lines is not None:
            total = sum((line.gross_amount for line in self.lines), Decimal("0.00"))
            if not total.is_finite() or total > _MAX_MONEY_AMOUNT:
                raise ValueError("beløpet er for stort")
            return self
        has_type = bool(self.type_code and self.type_code.strip())
        has_account = bool(self.account_number and self.account_number.strip())
        if not has_type and not has_account:
            raise ValueError("oppgi enten kategori (type_code) eller kontonummer (account_number)")
        if self.gross_amount is None:
            raise ValueError("oppgi beløp (gross_amount) når du ikke sender linjer (lines)")
        return self


class AttachInboxDocumentsRequest(BaseModel):
    """Attach 1 to 10 unhandled Innboks documents onto an already-posted voucher."""

    voucher_id: int = Field(ge=1, le=_MAX_PG_INT32)
    mail_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] = Field(
        min_length=1, max_length=10
    )


class AttachInboxDocumentsResponse(BaseModel):
    """Result after archiving Innboks documents onto an existing voucher."""

    voucher_id: int
    voucher_no: str
    attached_count: int
    items: list[IncomingMailSummaryResponse]

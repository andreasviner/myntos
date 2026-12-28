"""Pydantic request and response schemas for recurring invoices (faste fakturaer)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from myntos.domain.faktura.models import (
    DEFAULT_PAYMENT_TERM_DAYS,
    MAX_INVOICE_NOTE_LENGTH,
    PdfStyle,
    RecurringAutomationMode,
    RecurringDeliveryChannel,
    RecurringInterval,
    RecurringRunStatus,
    RecurringRunTrigger,
)

from .schemas import (
    FakturaResponse,
    LinePayload,
    LineResponse,
    TaxSubtotalResponse,
    ViolationResponse,
)


class RecurringInvoiceResponse(BaseModel):
    id: int
    party_id: int
    party_name: str
    party_orgnr: str | None = None
    title: str
    interval: RecurringInterval
    next_issue_date: date
    anchor_day: int | None = None
    end_date: date | None
    payment_terms_days: int
    language: str
    pdf_style: PdfStyle | None = None
    currency_code: str = "NOK"
    bank_account_id: int | None = None
    payment_reference_auto: bool | None = None
    buyer_is_business: bool = True
    reverse_charge: bool = False
    delivery_place: str | None
    buyer_reference: str | None
    order_reference: str | None
    project_reference: str | None = None
    project_id: int | None = None
    project_code: str | None = None
    project_name: str | None = None
    dimension_value_ids: list[int] = Field(default_factory=list)
    note: str | None
    document_discount_percent: Decimal
    document_discount_amount: Decimal
    lines: list[LinePayload]
    automation_mode: RecurringAutomationMode = RecurringAutomationMode.MANUELL
    delivery_channel: RecurringDeliveryChannel = RecurringDeliveryChannel.AUTO
    recipient_email: str | None = None
    bcc_email: str | None = None
    email_subject: str | None = None
    email_message: str | None = None
    include_share_link: bool = True
    active: bool
    last_generated_at: datetime | None
    last_sent_at: datetime | None = None
    last_run_status: RecurringRunStatus | None = None
    last_run_error: str | None = None
    last_document_id: int | None = None
    failure_count: int = 0
    created_at: datetime
    updated_at: datetime


class CreateRecurringInvoiceRequest(BaseModel):
    party_id: int
    title: str = Field(max_length=255)
    interval: RecurringInterval
    next_issue_date: date
    end_date: date | None = None
    payment_terms_days: int = DEFAULT_PAYMENT_TERM_DAYS
    language: str | None = Field(default=None, max_length=8)
    pdf_style: PdfStyle | None = None
    currency_code: str = Field(default="NOK", max_length=16)
    bank_account_id: int | None = None
    payment_reference_auto: bool | None = None
    buyer_is_business: bool | None = None
    reverse_charge: bool = False
    delivery_place: str | None = Field(default=None, max_length=255)
    buyer_reference: str | None = Field(default=None, max_length=128)
    order_reference: str | None = Field(default=None, max_length=128)
    project_reference: str | None = Field(default=None, max_length=128)
    project_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    document_discount_percent: Decimal = Field(default=Decimal(0))
    document_discount_amount: Decimal = Field(default=Decimal(0))
    lines: list[LinePayload] = Field(default_factory=list, max_length=500)
    automation_mode: RecurringAutomationMode = RecurringAutomationMode.MANUELL
    delivery_channel: RecurringDeliveryChannel = RecurringDeliveryChannel.AUTO
    recipient_email: str | None = Field(default=None, max_length=255)
    bcc_email: str | None = Field(default=None, max_length=255)
    email_subject: str | None = Field(default=None, max_length=255)
    email_message: str | None = Field(default=None, max_length=4000)
    include_share_link: bool = True
    active: bool = True


class UpdateRecurringInvoiceRequest(BaseModel):
    party_id: int | None = None
    title: str | None = Field(default=None, max_length=255)
    interval: RecurringInterval | None = None
    next_issue_date: date | None = None
    end_date: date | None = None
    payment_terms_days: int | None = None
    language: str | None = Field(default=None, max_length=8)
    pdf_style: PdfStyle | None = None
    currency_code: str | None = Field(default=None, max_length=16)
    bank_account_id: int | None = None
    payment_reference_auto: bool | None = None
    buyer_is_business: bool | None = None
    reverse_charge: bool | None = None
    delivery_place: str | None = Field(default=None, max_length=255)
    buyer_reference: str | None = Field(default=None, max_length=128)
    order_reference: str | None = Field(default=None, max_length=128)
    project_reference: str | None = Field(default=None, max_length=128)
    project_id: int | None = None
    dimension_value_ids: list[int] | None = Field(default=None, max_length=9)
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    document_discount_percent: Decimal | None = None
    document_discount_amount: Decimal | None = None
    lines: list[LinePayload] | None = Field(default=None, max_length=500)
    automation_mode: RecurringAutomationMode | None = None
    delivery_channel: RecurringDeliveryChannel | None = None
    recipient_email: str | None = Field(default=None, max_length=255)
    bcc_email: str | None = Field(default=None, max_length=255)
    email_subject: str | None = Field(default=None, max_length=255)
    email_message: str | None = Field(default=None, max_length=4000)
    include_share_link: bool | None = None
    active: bool | None = None
    catch_up_missed: bool = False


class RecurringAutomationRequest(BaseModel):
    """Configure scheduled automatic issuing and external delivery on a recurring template."""

    automation_mode: RecurringAutomationMode
    delivery_channel: RecurringDeliveryChannel = RecurringDeliveryChannel.AUTO
    recipient_email: str | None = Field(default=None, max_length=255)
    bcc_email: str | None = Field(default=None, max_length=255)
    email_subject: str | None = Field(default=None, max_length=255)
    email_message: str | None = Field(default=None, max_length=4000)
    include_share_link: bool = True


class RecurringPreviewRequest(BaseModel):
    """Unsaved template input used to preview totals, PDF, compliance, and delivery."""

    party_id: int
    title: str = Field(default="", max_length=255)
    interval: RecurringInterval = RecurringInterval.MAANEDLIG
    next_issue_date: date
    end_date: date | None = None
    payment_terms_days: int = DEFAULT_PAYMENT_TERM_DAYS
    language: str | None = Field(default=None, max_length=8)
    pdf_style: PdfStyle | None = None
    currency_code: str = Field(default="NOK", max_length=16)
    bank_account_id: int | None = None
    payment_reference_auto: bool | None = None
    buyer_is_business: bool | None = None
    reverse_charge: bool = False
    delivery_place: str | None = Field(default=None, max_length=255)
    buyer_reference: str | None = Field(default=None, max_length=128)
    order_reference: str | None = Field(default=None, max_length=128)
    project_reference: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=MAX_INVOICE_NOTE_LENGTH)
    document_discount_percent: Decimal = Field(default=Decimal(0))
    document_discount_amount: Decimal = Field(default=Decimal(0))
    lines: list[LinePayload] = Field(default_factory=list, max_length=500)
    automation_mode: RecurringAutomationMode = RecurringAutomationMode.MANUELL
    delivery_channel: RecurringDeliveryChannel = RecurringDeliveryChannel.AUTO
    recipient_email: str | None = Field(default=None, max_length=255)
    bcc_email: str | None = Field(default=None, max_length=255)
    email_subject: str | None = Field(default=None, max_length=255)
    email_message: str | None = Field(default=None, max_length=4000)
    include_share_link: bool = True


class RecurringUpcomingRunResponse(BaseModel):
    issue_date: date
    due_date: date
    period_label: str
    is_final: bool


class RecurringDeliveryPreviewResponse(BaseModel):
    automation_mode: RecurringAutomationMode
    delivery_channel: RecurringDeliveryChannel
    peppol_configured: bool
    company_peppol_verified: bool
    buyer_can_receive_ehf: bool | None
    eea_email_configured: bool
    will_send_ehf: bool
    will_send_email: bool
    from_email: str | None
    reply_to: str | None
    recipient_email: str | None
    bcc_email: str | None = None
    email_subject: str | None
    email_text_body: str | None
    email_html_body: str | None = None
    pdf_filename: str
    include_share_link: bool
    summary: str
    blockers: list[str]
    warnings: list[str]


class RecurringPreviewResponse(BaseModel):
    """Full live preview of what the next recurring invoice will look like and how it sends."""

    buyer_name: str
    buyer_orgnr: str | None
    buyer_address_line: str | None
    buyer_postal_code: str | None
    buyer_city: str | None
    buyer_country: str
    buyer_is_business: bool
    seller_bank_account: str | None
    preview_document_number: str
    preview_payment_reference: str | None
    issue_date: date
    delivery_date: date
    due_date: date
    currency_code: str
    language: str
    pdf_style: PdfStyle
    buyer_reference: str | None
    order_reference: str | None
    project_reference: str | None
    note: str | None
    lines: list[LineResponse]
    subtotals: list[TaxSubtotalResponse]
    line_total: Decimal
    allowance_total: Decimal
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    markings: list[str]
    violations: list[ViolationResponse]
    delivery: RecurringDeliveryPreviewResponse
    upcoming: list[RecurringUpcomingRunResponse]
    can_auto_send: bool


class RecurringRunResponse(BaseModel):
    id: int
    recurring_invoice_id: int
    sales_document_id: int | None
    document_number: str | None = None
    scheduled_for: date
    trigger: RecurringRunTrigger
    status: RecurringRunStatus
    delivery_summary: str | None
    error_message: str | None
    skipped_periods: list[date] = Field(default_factory=list)
    executed_at: datetime


class GenerateRecurringResponse(BaseModel):
    draft: FakturaResponse
    template: RecurringInvoiceResponse


class ExecuteRecurringResponse(BaseModel):
    document: FakturaResponse
    template: RecurringInvoiceResponse
    run: RecurringRunResponse


class RecurringSetupResponse(BaseModel):
    """Company-level prerequisites and default delivery settings for recurring invoices."""

    ready: bool
    has_bank_account: bool
    email: str | None = None
    invoice_bcc_email: str | None = None
    recurring_default_channel: RecurringDeliveryChannel = RecurringDeliveryChannel.AUTO
    recurring_setup_completed: bool = False
    recurring_setup_completed_at: datetime | None = None
    can_complete: bool = False
    missing_requirements: list[Literal["bank_account", "email", "confirmation"]] = Field(
        default_factory=list
    )


class UpdateRecurringSetupRequest(BaseModel):
    """Configure reply-to email, default delivery channel, and optional BCC for recurring."""

    email: str | None = Field(default=None, max_length=320, json_schema_extra={"format": "email"})
    invoice_bcc_email: str | None = Field(
        default=None, max_length=320, json_schema_extra={"format": "email"}
    )
    recurring_default_channel: RecurringDeliveryChannel | None = None
    complete_recurring_setup: bool = True

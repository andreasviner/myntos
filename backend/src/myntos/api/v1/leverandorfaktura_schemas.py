"""Pydantic schemas for supplier invoices, prepayments, and FX revaluation routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from myntos.api.v1.cashflow.schemas import RemovedAttachmentResponse
from myntos.domain.faktura.vat import clean_decimal
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor.prepayments import SupplierPrepaymentStatus
from myntos.domain.leverandor.revaluation import FxRevaluationKind
from myntos.domain.leverandor.service import (
    MAX_SUPPLIER_INVOICE_LINES,
    SupplierPaymentState,
)


def _reject_nul_values(value: Any) -> None:
    """Reject PostgreSQL-illegal NUL bytes in any incoming string value or dict key."""
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("feltet inneholder ugyldige tegn")
    elif isinstance(value, dict):
        for k, v in value.items():
            _reject_nul_values(k)
            _reject_nul_values(v)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_nul_values(item)


class _NoNulRequest(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _no_nul_bytes(cls, data: Any) -> Any:
        _reject_nul_values(data)
        return data


class SupplierInvoiceLineRequest(_NoNulRequest):
    """One cost line of a supplier invoice or supplier credit note."""

    type_code: str = Field(min_length=1, max_length=64)
    gross_amount: Decimal = Field(gt=0)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=255)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    project_id: int | None = None


class CreateSupplierInvoiceRequest(_NoNulRequest):
    """Register an unpaid supplier invoice or supplier credit note onto 2400.

    Supply either ``lines`` (one or more cost lines) or the single-line
    shorthand fields ``type_code`` + ``gross_amount`` (with optional
    ``tax_code``, ``account_number`` and ``dimension_value_ids``).
    """

    party_id: int
    invoice_number: str = Field(min_length=1, max_length=128)
    invoice_date: date
    due_date: date
    payment_reference: str | None = Field(default=None, max_length=64)
    supplier_bank_account: str | None = Field(default=None, max_length=32)
    currency: str = Field(default="NOK", min_length=3, max_length=3)
    exchange_rate: Decimal | None = Field(default=None, gt=0)
    exchange_rate_date: date | None = None
    is_credit_note: bool = False
    allow_duplicate: bool = False
    description: str | None = Field(default=None, max_length=255)
    # Multi-line payload (preferred for bills spanning several accounts or VAT rates).
    lines: list[SupplierInvoiceLineRequest] | None = Field(
        default=None, min_length=1, max_length=MAX_SUPPLIER_INVOICE_LINES
    )
    # Single-line shorthand when the whole bill belongs to one category.
    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    gross_amount: Decimal | None = Field(default=None, gt=0)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    project_id: int | None = None


class SupplierPaymentRequest(BaseModel):
    """Record a full or partial payment of a supplier invoice (or refund of a credit note)."""

    paid_on: date
    amount: Decimal = Field(gt=0)
    payment_method: PaymentMethod = PaymentMethod.BANK
    nok_paid_amount: Decimal | None = Field(default=None, gt=0)
    payment_exchange_rate: Decimal | None = Field(default=None, gt=0)


class SupplierInvoiceLineResponse(BaseModel):
    type_code: str | None
    type_label: str | None
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    description: str
    dimension_value_ids: list[int] = []
    currency_amount: Decimal | None = None


class SupplierPaymentResponse(BaseModel):
    voucher_id: int
    voucher_no: str
    paid_on: date
    amount: Decimal
    payment_account: str
    paid_nok: Decimal = Decimal("0.00")
    settled_nok: Decimal = Decimal("0.00")
    fx_gain_loss: Decimal = Decimal("0.00")


class SupplierAttachmentResponse(BaseModel):
    id: int
    filename: str
    content_type: str
    byte_size: int
    sha256: str


class SupplierCreditNoteApplicationResponse(BaseModel):
    """One offset application linking a supplier credit note to a supplier invoice on 2400."""

    id: int
    company_id: int
    credit_note_id: int
    credit_note_number: str
    supplier_invoice_id: int
    supplier_invoice_number: str
    party_id: int
    supplier_name: str
    currency: str
    applied_amount: Decimal
    applied_date: date
    voucher_id: int
    voucher_no: str
    reversed_by_voucher_id: int | None
    reversed_by_voucher_no: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime


class SupplierInvoiceResponse(BaseModel):
    id: int
    company_id: int
    party_id: int
    supplier_name: str
    supplier_orgnr: str | None
    supplier_country: str = "NO"
    invoice_number: str
    invoice_date: date
    due_date: date
    payment_reference: str | None
    supplier_bank_account: str | None
    currency: str
    exchange_rate: Decimal
    exchange_rate_date: date | None

    @field_validator("exchange_rate", mode="after")
    @classmethod
    def _clean_exchange_rate(cls, value: Decimal) -> Decimal:
        return clean_decimal(value)

    gross_amount: Decimal
    prepaid_amount: Decimal = Decimal("0.00")
    payable_amount: Decimal = Decimal("0.00")
    net_total: Decimal
    vat_total: Decimal
    nok_net_total: Decimal
    nok_vat_total: Decimal
    nok_gross_total: Decimal
    is_credit_note: bool
    description: str
    voucher_id: int
    voucher_no: str
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    updated_at: datetime
    paid_amount: Decimal
    outstanding: Decimal
    paid_nok: Decimal
    outstanding_nok: Decimal
    payment_state: SupplierPaymentState
    overdue: bool
    reversed_by_voucher_id: int | None
    payments: list[SupplierPaymentResponse]
    lines: list[SupplierInvoiceLineResponse]
    attachments: list[SupplierAttachmentResponse]
    removed_attachments: list[RemovedAttachmentResponse] = []
    credit_note_applications: list[SupplierCreditNoteApplicationResponse] = []


class SupplierInvoiceListResponse(BaseModel):
    company_id: int
    unpaid_total: Decimal
    unpaid_count: int
    overdue_total: Decimal
    overdue_count: int
    items: list[SupplierInvoiceResponse]


# --- Supplier prepayments (forskuddsbetaling til leverandør) ---------------------


class CreateSupplierPrepaymentRequest(_NoNulRequest):
    """Record a supplier advance payment on account 1480 (default) or 1570."""

    party_id: int
    payment_date: date
    amount: Decimal = Field(gt=0)
    prepayment_account_code: Literal["1480", "1570"] = "1480"
    payment_account_code: str = Field(default="1920", min_length=4, max_length=32)
    description: str | None = Field(default=None, max_length=255)
    reference: str | None = Field(default=None, max_length=128)


class ApplySupplierPrepaymentRequest(BaseModel):
    """Apply part or all of an open supplier prepayment against an unpaid 2400 invoice."""

    supplier_invoice_id: int
    amount: Decimal = Field(gt=0)
    applied_date: date


class ReversePrepaymentRequest(_NoNulRequest):
    """Written reason required to reverse a supplier prepayment or application."""

    reason: str = Field(min_length=5, max_length=4000)


class SupplierPrepaymentApplicationResponse(BaseModel):
    id: int
    prepayment_id: int
    supplier_invoice_id: int
    supplier_invoice_number: str
    applied_amount: Decimal
    applied_date: date
    voucher_id: int
    voucher_no: str
    reversed_by_voucher_id: int | None
    reversed_by_voucher_no: str | None
    created_at: datetime


class SupplierPrepaymentResponse(BaseModel):
    id: int
    company_id: int
    party_id: int
    supplier_name: str
    supplier_orgnr: str | None
    prepayment_account_code: str
    payment_account_code: str
    payment_date: date
    amount: Decimal
    applied_amount: Decimal
    remaining_amount: Decimal
    status: SupplierPrepaymentStatus
    description: str
    reference: str | None
    voucher_id: int
    voucher_no: str
    reversed_by_voucher_id: int | None
    reversed_by_voucher_no: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    applications: list[SupplierPrepaymentApplicationResponse]


class SupplierPrepaymentListResponse(BaseModel):
    company_id: int
    open_total: Decimal
    open_count: int
    items: list[SupplierPrepaymentResponse]


# --- Supplier credit-note offsets (avregning av leverandørkreditnota på 2400) ----


class ApplySupplierCreditNoteRequest(BaseModel):
    """Apply part or all of an open supplier credit note against an unpaid 2400 invoice."""

    supplier_invoice_id: int
    applied_amount: Decimal | None = Field(default=None, gt=0)
    applied_date: date | None = None


class ReverseCreditNoteOffsetRequest(_NoNulRequest):
    """Written reason required to reverse a supplier credit-note offset application."""

    reason: str = Field(min_length=5, max_length=4000)


class SupplierCreditNoteApplicationListResponse(BaseModel):
    """Offset applications and remaining balance for a credit note or supplier invoice."""

    company_id: int
    document_id: int
    is_credit_note: bool
    currency: str
    gross_amount: Decimal
    applied_amount: Decimal
    remaining_amount: Decimal
    payment_state: SupplierPaymentState
    items: list[SupplierCreditNoteApplicationResponse]


class SupplierCreditNoteOffsetResponse(BaseModel):
    """Result of applying or reversing a supplier credit-note offset, with updated balances."""

    company_id: int
    application: SupplierCreditNoteApplicationResponse
    credit_note_paid_amount: Decimal
    credit_note_outstanding: Decimal
    credit_note_payment_state: SupplierPaymentState
    invoice_paid_amount: Decimal
    invoice_outstanding: Decimal
    invoice_payment_state: SupplierPaymentState


# --- Foreign-currency rate lookup & year-end FX revaluation (valutavurdering) ----


class SupplierExchangeRateResponse(BaseModel):
    """Norges Bank published midkurs (NOK per 1 unit of foreign currency)."""

    currency_code: str
    quoted_on: date
    exchange_rate: Decimal


class FxClosingRateResponse(BaseModel):
    """Closing exchange rate applied for one foreign currency on ``as_of_date``."""

    currency: str
    closing_rate: Decimal
    quoted_on: date
    source: Literal["norges_bank", "manuell"]


class FxRevaluationItemResponse(BaseModel):
    """One open foreign-currency receivable (1500) or payable (2400) item."""

    kind: FxRevaluationKind
    account_number: str
    document_id: int
    document_number: str
    document_date: date
    party_id: int | None
    party_name: str
    is_credit_note: bool
    currency: str
    open_foreign_amount: Decimal
    carrying_rate: Decimal
    carrying_nok: Decimal
    closing_rate: Decimal
    closing_nok: Decimal
    unrealized_gain: Decimal
    unrealized_loss: Decimal
    fx_difference: Decimal


class FxRevaluationVoucherLineResponse(BaseModel):
    """One balanced double-entry line in the year-end FX revaluation voucher."""

    account_number: str
    account_description: str
    party_id: int | None
    party_name: str | None
    description: str
    debit: Decimal
    credit: Decimal


class FxRevaluationPreviewResponse(BaseModel):
    """Read-only preview of unrealized FX gains (8060) and losses (8160) per closing date."""

    company_id: int
    as_of_date: date
    closing_rates: list[FxClosingRateResponse]
    items: list[FxRevaluationItemResponse]
    total_unrealized_gain: Decimal
    total_unrealized_loss: Decimal
    net_fx_effect: Decimal
    total_debit: Decimal
    total_credit: Decimal
    lines: list[FxRevaluationVoucherLineResponse]
    warnings: list[str]


class PostFxRevaluationRequest(_NoNulRequest):
    """Post a single balanced VAT-free year-end FX revaluation voucher on ``as_of_date``."""

    as_of_date: date
    rates: dict[str, Decimal] | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=255)


class ReverseFxRevaluationRequest(_NoNulRequest):
    """Optional parameters for reversing an FX revaluation voucher."""

    mode: Literal["nytt_aar", "rett"] | None = None
    reversal_date: date | None = None
    description: str | None = Field(default=None, max_length=255)


class FxRevaluationBookedResponse(FxRevaluationPreviewResponse):
    """Posted year-end FX revaluation voucher plus its full item breakdown."""

    voucher_id: int
    voucher_no: str
    journal_id: str
    voucher_type: str
    description: str

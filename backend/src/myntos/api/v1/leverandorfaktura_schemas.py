"""Pydantic schemas for supplier invoices and accounts payable routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from myntos.api.v1.cashflow.schemas import RemovedAttachmentResponse
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor.service import (
    MAX_SUPPLIER_INVOICE_LINES,
    SupplierPaymentState,
)


class SupplierInvoiceLineRequest(BaseModel):
    """One cost line of a supplier invoice or supplier credit note."""

    type_code: str = Field(min_length=1, max_length=64)
    gross_amount: Decimal = Field(gt=0)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=255)
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)


class CreateSupplierInvoiceRequest(BaseModel):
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
    gross_amount: Decimal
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


class SupplierInvoiceListResponse(BaseModel):
    company_id: int
    unpaid_total: Decimal
    unpaid_count: int
    overdue_total: Decimal
    overdue_count: int
    items: list[SupplierInvoiceResponse]

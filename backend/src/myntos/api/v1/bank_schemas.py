"""Pydantic request/response schemas for bank voucher and multi-invoice matching."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from myntos.domain.bank.multi_match import MAX_ALLOCATIONS
from myntos.domain.bank.service import MAX_MULTI_VOUCHER_MATCHES
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.service import MAX_COMPOSITE_PARTS


class MatchedVoucherResponse(BaseModel):
    """One posted voucher linked to a reconciled bank statement line."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    description: str
    amount: Decimal
    direction: CashFlowDirection
    reversed: bool = False


class UnmatchedBankVoucherResponse(BaseModel):
    """Standing posted bank voucher available for 1:1 or multi-voucher bank matching."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    description: str
    amount: Decimal
    direction: CashFlowDirection
    bank_account: str
    party_name: str | None


class CustomerAllocationRequest(BaseModel):
    document_id: int
    amount: Decimal = Field(gt=0)


class SupplierAllocationRequest(BaseModel):
    supplier_invoice_id: int
    amount: Decimal = Field(gt=0)


class MultiMatchInvoicesRequest(BaseModel):
    allocations: list[CustomerAllocationRequest] = Field(
        default_factory=list, max_length=MAX_ALLOCATIONS
    )
    supplier_allocations: list[SupplierAllocationRequest] = Field(
        default_factory=list, max_length=MAX_ALLOCATIONS
    )
    description: str | None = Field(default=None, max_length=255)
    allow_overpayment: bool = False
    overpayment_account_number: str | None = Field(default=None, max_length=32)


class CompositeFromLineItemRequest(BaseModel):
    """One trade line in a composite entry booked straight from a bank line."""

    type_code: str | None = Field(default=None, min_length=1, max_length=64)
    direction: CashFlowDirection | None = None
    gross_amount: Decimal = Field(gt=0)
    tax_code: str | None = Field(default=None, max_length=32)
    account_number: str | None = Field(default=None, max_length=32)
    party_id: int | None = None
    project_id: int | None = None
    dimension_value_ids: list[int] = Field(default_factory=list, max_length=9)
    description: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _validate_target(self) -> CompositeFromLineItemRequest:
        if not (
            (self.type_code and self.type_code.strip())
            or (self.account_number and self.account_number.strip())
        ):
            raise ValueError("oppgi enten kategori (type_code) eller kontonummer (account_number)")
        return self


class CreateCompositeFromLineRequest(BaseModel):
    description: str = Field(min_length=1, max_length=255)
    lines: list[CompositeFromLineItemRequest] = Field(min_length=2, max_length=MAX_COMPOSITE_PARTS)
    party_id: int | None = None


class ConfirmMatchRequest(BaseModel):
    voucher_id: int


class MatchMultipleVouchersRequest(BaseModel):
    voucher_ids: list[int] = Field(min_length=1, max_length=MAX_MULTI_VOUCHER_MATCHES)

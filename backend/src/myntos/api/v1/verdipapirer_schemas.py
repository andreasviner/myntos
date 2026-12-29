"""Pydantic request and response schemas for ``/api/v1/companies/{company_id}/verdipapirer``."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

_ZERO = Decimal("0.00")
_MAX_PG_INT32 = 2_147_483_647


class SecurityCreatePayload(BaseModel):
    security_type: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=255)
    orgnr: str | None = Field(default=None, max_length=16)
    isin: str | None = Field(default=None, max_length=32)
    country_code: str = Field(default="NO", min_length=2, max_length=2)
    quantity: Decimal = Field(default=Decimal("0"))
    acquisition_cost: Decimal = Field(default=_ZERO)
    account_code: str = Field(default="1350", min_length=1, max_length=32)
    broker_account_number: str | None = Field(default=None, max_length=32)
    book_value_adjustment: Decimal = Field(default=_ZERO)
    # Rule 12 safe default: never grant sktl. § 2-38 fritaksmetoden implicitly.
    fritaksmetoden_eligible: bool = False
    acquired_on: date | None = None
    disposed_on: date | None = None
    realized_gain_loss: Decimal = Field(default=_ZERO)
    dividends_received: Decimal = Field(default=_ZERO)
    note: str | None = Field(default=None, max_length=1000)


class SecurityPatchPayload(BaseModel):
    security_type: str | None = Field(default=None, min_length=1, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    orgnr: str | None = Field(default=None, max_length=16)
    isin: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    quantity: Decimal | None = None
    acquisition_cost: Decimal | None = None
    account_code: str | None = Field(default=None, min_length=1, max_length=32)
    broker_account_number: str | None = Field(default=None, max_length=32)
    book_value_adjustment: Decimal | None = None
    fritaksmetoden_eligible: bool | None = None
    acquired_on: date | None = None
    disposed_on: date | None = None
    realized_gain_loss: Decimal | None = None
    dividends_received: Decimal | None = None
    note: str | None = Field(default=None, max_length=1000)


class SecurityTransactionResponse(BaseModel):
    id: int
    security_id: int
    event_type: str
    event_date: date
    quantity: Decimal
    price_per_unit: Decimal | None
    gross_amount: Decimal
    fee_amount: Decimal
    withholding_tax: Decimal
    cost_basis_delta: Decimal
    book_value_adjustment_delta: Decimal
    realized_gain_loss: Decimal
    payment_account_number: str | None
    counter_account_number: str | None
    transaction_id: int | None
    voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    reversed: bool
    note: str | None
    created_at: datetime


class OwnedSecurityResponse(BaseModel):
    id: int
    company_id: int
    security_type: str
    name: str
    orgnr: str | None
    isin: str | None
    country_code: str
    quantity: Decimal
    acquisition_cost: Decimal
    account_code: str
    broker_account_number: str | None = None
    book_value_adjustment: Decimal = _ZERO
    book_value: Decimal = _ZERO
    average_cost_per_unit: Decimal | None = None
    fritaksmetoden_eligible: bool
    acquired_on: date | None
    disposed_on: date | None
    realized_gain_loss: Decimal
    dividends_received: Decimal
    note: str | None
    created_at: datetime
    updated_at: datetime
    transactions: list[SecurityTransactionResponse] = Field(default_factory=list)


class SecuritiesListResponse(BaseModel):
    company_id: int
    securities: list[OwnedSecurityResponse]
    total_acquisition_cost: Decimal
    total_book_value: Decimal = _ZERO
    total_dividends_received: Decimal
    total_realized_gain_loss: Decimal


class SecurityPurchasePayload(BaseModel):
    event_date: date
    quantity: Decimal = Field(gt=0)
    gross_amount: Decimal = Field(gt=0)
    fee_amount: Decimal = Field(default=_ZERO, ge=0)
    payment_account: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=500)


class SecuritySalePayload(BaseModel):
    event_date: date
    quantity: Decimal = Field(gt=0)
    gross_amount: Decimal = Field(ge=0)
    fee_amount: Decimal = Field(default=_ZERO, ge=0)
    payment_account: str | None = Field(default=None, max_length=32)
    cost_method: Literal["fifo", "snitt"] = "fifo"
    note: str | None = Field(default=None, max_length=500)


class SecurityDividendPayload(BaseModel):
    event_date: date
    gross_amount: Decimal = Field(gt=0)
    withholding_tax: Decimal = Field(default=_ZERO, ge=0)
    payment_account: str | None = Field(default=None, max_length=32)
    income_account: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=500)


class SecurityValuationPayload(BaseModel):
    event_date: date
    new_book_value: Decimal = Field(ge=0)
    note: str | None = Field(default=None, max_length=500)


class SecurityReversalPayload(BaseModel):
    explanation: str = Field(min_length=1, max_length=500)


class SecurityEventPostedResponse(BaseModel):
    company_id: int
    journal: str
    voucher_id: int
    voucher_no: str
    event: SecurityTransactionResponse
    security: OwnedSecurityResponse


class AccountTransferPayload(BaseModel):
    occurred_on: date
    from_account: str = Field(min_length=1, max_length=32)
    to_account: str = Field(min_length=1, max_length=32)
    amount: Decimal = Field(gt=0)
    fee_amount: Decimal = Field(default=_ZERO, ge=0)
    description: str | None = Field(default=None, max_length=255)


class AccountTransferPostedResponse(BaseModel):
    company_id: int
    journal: str
    voucher_id: int
    voucher_no: str
    occurred_on: date
    from_account: str
    to_account: str
    amount: Decimal
    fee_amount: Decimal
    description: str


class BrokerAccountBalanceResponse(BaseModel):
    bank_account_id: int | None
    account_kind: str
    account: str | None
    label: str
    currency: str
    ledger_account_number: str
    ledger_account_description: str
    gl_balance: Decimal


class SecurityGlReconciliationResponse(BaseModel):
    account_number: str
    description: str
    register_book_value: Decimal
    gl_balance: Decimal
    difference: Decimal
    status: Literal["avstemt", "avvik"]


class FritaksmetodenOverviewResponse(BaseModel):
    exempt_dividends: Decimal
    taxable_three_percent: Decimal
    exempt_realized_gain: Decimal
    non_deductible_realized_loss: Decimal
    security_count: int


class AccountTransferItemResponse(BaseModel):
    voucher_id: int
    voucher_no: str
    occurred_on: date
    from_account: str
    from_account_description: str
    to_account: str
    to_account_description: str
    amount: Decimal
    fee_amount: Decimal
    description: str
    reversed: bool
    reversal_voucher_no: str | None
    created_at: datetime


class SecuritiesOverviewResponse(BaseModel):
    company_id: int
    year: int
    as_of: date
    broker_accounts: list[BrokerAccountBalanceResponse]
    gl_reconciliation: list[SecurityGlReconciliationResponse]
    year_fritaksmetoden: FritaksmetodenOverviewResponse
    recent_transfers: list[AccountTransferItemResponse]


class FormueCreatePayload(BaseModel):
    tax_year: int = Field(ge=2000, le=2100)
    asset_kind: str = Field(min_length=1, max_length=32)
    security_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    fixed_asset_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    label: str = Field(min_length=1, max_length=255)
    kommune_nr: str | None = Field(default=None, max_length=4)
    gnr_bnr: str | None = Field(default=None, max_length=64)
    book_value: Decimal = Field(default=_ZERO)
    formue_value: Decimal
    note: str | None = Field(default=None, max_length=1000)


class FormuePatchPayload(BaseModel):
    tax_year: int | None = Field(default=None, ge=2000, le=2100)
    asset_kind: str | None = Field(default=None, min_length=1, max_length=32)
    security_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    fixed_asset_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    label: str | None = Field(default=None, min_length=1, max_length=255)
    kommune_nr: str | None = Field(default=None, max_length=4)
    gnr_bnr: str | None = Field(default=None, max_length=64)
    book_value: Decimal | None = None
    formue_value: Decimal | None = None
    note: str | None = Field(default=None, max_length=1000)


class FormueValuationResponse(BaseModel):
    id: int
    company_id: int
    tax_year: int
    asset_kind: str
    security_id: int | None
    fixed_asset_id: int | None
    label: str
    kommune_nr: str | None
    gnr_bnr: str | None
    book_value: Decimal
    formue_value: Decimal
    note: str | None
    created_at: datetime
    updated_at: datetime


class FormueValuationListResponse(BaseModel):
    company_id: int
    tax_year: int | None
    valuations: list[FormueValuationResponse]
    total_book_value: Decimal
    total_formue_value: Decimal

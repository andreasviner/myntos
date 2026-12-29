"""Pydantic request and response schemas for loans (laan) and AS dividends (utbytte)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from myntos.domain.laan import service
from myntos.domain.laan.models import (
    DividendKind,
    DividendStatus,
    LoanEventType,
    LoanInterestSettlement,
    LoanStatus,
    LoanType,
    RepaymentType,
)
from myntos.domain.ledger.chart import BANK_ACCOUNT

_MAX_PG_INT32 = 2_147_483_647


class NextInstalmentResponse(BaseModel):
    period_no: int
    due_date: date
    opening_balance: Decimal
    principal: Decimal
    interest: Decimal
    fee: Decimal
    total_payment: Decimal
    closing_balance: Decimal


class ScheduleRowResponse(BaseModel):
    period_no: int
    due_date: date
    opening_balance: Decimal
    principal: Decimal
    interest: Decimal
    fee: Decimal
    total_payment: Decimal
    closing_balance: Decimal


class LoanEventResponse(BaseModel):
    id: int
    loan_id: int
    event_type: LoanEventType
    event_date: date
    principal_amount: Decimal
    interest_amount: Decimal
    fee_amount: Decimal
    total_amount: Decimal
    settlement_mode: LoanInterestSettlement
    interest_account_number: str | None
    transaction_id: int | None
    voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    reversed: bool
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime


class LoanResponse(BaseModel):
    company_id: int
    id: int
    journal: str
    name: str
    lender_name: str
    party_id: int | None
    party_name: str | None
    loan_type: LoanType
    liability_account_number: str
    interest_account_number: str
    principal_amount: Decimal
    annual_interest_rate: Decimal
    term_months: int | None
    repayment_type: RepaymentType
    start_date: date
    first_payment_date: date | None
    monthly_fee: Decimal
    status: LoanStatus
    notes: str | None
    drawdown_transaction_id: int | None
    drawdown_voucher_no: str | None
    drawdown_booked: bool
    principal_expanded: Decimal
    principal_repaid: Decimal
    interest_paid: Decimal
    fees_paid: Decimal
    remaining_principal: Decimal
    posted_termin_count: int
    next_instalment: NextInstalmentResponse | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    events: list[LoanEventResponse]


class LoanListResponse(BaseModel):
    company_id: int
    journal: str
    loans: list[LoanResponse]


class LoanScheduleResponse(BaseModel):
    company_id: int
    loan_id: int
    loan_name: str
    repayment_type: RepaymentType
    principal_amount: Decimal
    annual_interest_rate: Decimal
    term_months: int
    monthly_fee: Decimal
    total_principal: Decimal
    total_interest: Decimal
    total_fees: Decimal
    total_payments: Decimal
    remaining_principal: Decimal
    next_instalment: NextInstalmentResponse | None
    rows: list[ScheduleRowResponse]


class LoanActionResponse(BaseModel):
    company_id: int
    loan: LoanResponse
    event: LoanEventResponse
    voucher_id: int
    voucher_no: str


class LoanDeleteReversalResponse(BaseModel):
    company_id: int
    deleted_loan_id: int
    deleted_loan_name: str
    reversed_count: int
    reversal_voucher_ids: list[int]
    reversal_voucher_nos: list[str]


class CreateLoanRequest(BaseModel):
    name: str = Field(min_length=1, max_length=service.MAX_NAME)
    lender_name: str = Field(min_length=1, max_length=service.MAX_NAME)
    loan_type: LoanType
    liability_account_number: str | None = Field(default=None, max_length=32)
    interest_account_number: str | None = Field(default=None, max_length=32)
    party_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    principal_amount: Decimal = Decimal("0.00")
    annual_interest_rate: Decimal = Decimal("0.0000")
    term_months: int | None = Field(default=None, ge=1, le=600)
    repayment_type: RepaymentType
    start_date: date
    first_payment_date: date | None = None
    monthly_fee: Decimal = Decimal("0.00")
    notes: str | None = Field(default=None, max_length=service.MAX_NOTES)


class UpdateLoanRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=service.MAX_NAME)
    lender_name: str | None = Field(default=None, min_length=1, max_length=service.MAX_NAME)
    loan_type: LoanType | None = None
    liability_account_number: str | None = Field(default=None, max_length=32)
    interest_account_number: str | None = Field(default=None, max_length=32)
    party_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    principal_amount: Decimal | None = None
    annual_interest_rate: Decimal | None = None
    term_months: int | None = Field(default=None, ge=1, le=600)
    repayment_type: RepaymentType | None = None
    start_date: date | None = None
    first_payment_date: date | None = None
    monthly_fee: Decimal | None = None
    notes: str | None = Field(default=None, max_length=service.MAX_NOTES)


class BookDrawdownRequest(BaseModel):
    event_date: date | None = None
    payment_account: str = Field(default=BANK_ACCOUNT, max_length=32)
    description: str | None = Field(default=None, max_length=255)


class BookExpansionRequest(BaseModel):
    event_date: date | None = None
    amount: Decimal
    payment_account: str = Field(default=BANK_ACCOUNT, max_length=32)
    description: str | None = Field(default=None, max_length=255)


class BookInstalmentRequest(BaseModel):
    event_date: date | None = None
    principal_amount: Decimal = Decimal("0.00")
    interest_amount: Decimal = Decimal("0.00")
    fee_amount: Decimal = Decimal("0.00")
    event_type: LoanEventType = LoanEventType.TERMIN
    payment_account: str = Field(default=BANK_ACCOUNT, max_length=32)
    interest_account_number: str | None = Field(default=None, max_length=32)
    description: str | None = Field(default=None, max_length=255)
    allow_duplicate: bool = False


class BookInterestRequest(BaseModel):
    event_date: date | None = None
    interest_amount: Decimal = Decimal("0.00")
    fee_amount: Decimal = Decimal("0.00")
    settlement_mode: LoanInterestSettlement = LoanInterestSettlement.BANK
    interest_account_number: str | None = Field(default=None, max_length=32)
    payment_account: str = Field(default=BANK_ACCOUNT, max_length=32)
    description: str | None = Field(default=None, max_length=255)


class ReverseRequest(BaseModel):
    explanation: str = Field(min_length=1, max_length=service.MAX_EXPLANATION)


class DividendPayoutResponse(BaseModel):
    id: int
    decision_id: int
    paid_on: date
    amount: Decimal
    payment_account: str
    transaction_id: int | None
    voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    reversed: bool
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime


class DividendResponse(BaseModel):
    company_id: int
    id: int
    journal: str
    fiscal_year: int
    decision_date: date
    kind: DividendKind
    total_amount: Decimal
    paid_amount: Decimal
    remaining_amount: Decimal
    status: DividendStatus
    provision_transaction_id: int | None
    provision_voucher_no: str | None
    provision_reversal_id: int | None
    provision_reversal_voucher_no: str | None
    notes: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    payouts: list[DividendPayoutResponse]


class DividendListResponse(BaseModel):
    company_id: int
    journal: str
    is_enk: bool
    dividends: list[DividendResponse]


class DividendActionResponse(BaseModel):
    company_id: int
    dividend: DividendResponse
    voucher_id: int
    voucher_no: str


class CreateDividendRequest(BaseModel):
    fiscal_year: int = Field(ge=2000, le=2100)
    decision_date: date
    kind: DividendKind = DividendKind.ORDINAERT
    total_amount: Decimal
    notes: str | None = Field(default=None, max_length=service.MAX_NOTES)


class BookProvisionRequest(BaseModel):
    posting_date: date | None = None


class BookDividendPayoutRequest(BaseModel):
    paid_on: date | None = None
    amount: Decimal
    payment_account: str = Field(default=BANK_ACCOUNT, max_length=32)

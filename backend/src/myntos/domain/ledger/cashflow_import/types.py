"""Data types for cash-flow bulk import inputs, candidates, and results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import PaymentMethod


@dataclass(frozen=True)
class CashFlowImportRowInput:
    """One reviewed/edited payment row submitted as structured JSON."""

    row_number: int
    occurred_on: date | None = None
    direction: CashFlowDirection | None = None
    type_code: str | None = None
    account_number: str | None = None
    tax_code: str | None = None
    description: str = ""
    party_name: str | None = None
    orgnr: str | None = None
    payment_method: PaymentMethod = PaymentMethod.BANK
    gross_amount: Decimal | None = None
    explicit_vat_amount: Decimal | None = None


@dataclass(frozen=True)
class CashFlowImportRowOutcome:
    row_number: int
    occurred_on: date | None
    direction: CashFlowDirection | None
    type_code: str | None
    type_label: str | None
    account_number: str | None
    tax_code: str | None
    description: str
    party_name: str | None
    party_action: str  # "existing" | "will_create" | "created" | "none" | "error"
    payment_method: PaymentMethod
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    requires_bilag: bool
    possible_duplicate: bool
    status: str  # "preview" | "booked" | "error"
    message: str
    explicit_vat_amount: Decimal | None = None
    vat_free_amount: Decimal = ZERO
    high_vat_warning: bool = False
    reverse_charge: bool = False
    reverse_charge_deductible: bool = False
    voucher_id: int | None = None
    voucher_no: str | None = None


@dataclass(frozen=True)
class CashFlowImportResult:
    dry_run: bool
    total_rows: int
    valid_count: int
    booked_count: int
    error_count: int
    duplicate_warning_count: int
    missing_bilag_count: int
    total_in: Decimal
    total_out: Decimal
    net: Decimal
    total_vat: Decimal
    rows: tuple[CashFlowImportRowOutcome, ...]
    total_credit_card: Decimal = ZERO
    high_vat_warning_count: int = 0
    total_reverse_charge_vat: Decimal = ZERO
    reverse_charge_count: int = 0


@dataclass(frozen=True)
class _RowCandidate:
    """Common pre-validation shape shared by spreadsheet rows and JSON review rows."""

    row_number: int
    occurred_on: date | None
    date_error: str | None
    direction: CashFlowDirection | None
    direction_error: str | None
    payment_method: PaymentMethod
    method_error: str | None
    raw_category: str
    raw_account: str
    raw_desc: str
    gross_input: Decimal | None
    net_input: Decimal | None
    amount_error: str | None
    raw_vat: str
    explicit_vat_input: Decimal | None
    explicit_vat_error: str | None
    raw_party: str
    raw_orgnr: str

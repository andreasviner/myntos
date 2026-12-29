"""Constants, value objects, and pure accrual installment calculation helpers."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation

from myntos.domain.arsoppgjor.closing import CLOSING_ACCOUNTS
from myntos.domain.ledger.chart import (
    BANK_ACCOUNT,
    CASH_ACCOUNT,
    INPUT_VAT_ACCOUNT,
    OUTPUT_VAT_ACCOUNT,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
)
from myntos.domain.ledger.errors import InvalidAmountError
from myntos.domain.ledger.models import Account, DimensionValue, Party, Transaction
from myntos.domain.periodisering.errors import InvalidAccrualError
from myntos.domain.periodisering.models import (
    AccrualKind,
    AccrualSchedule,
    AccrualStatus,
    InstallmentStatus,
)

ZERO = Decimal("0.00")
ORE = Decimal("0.01")
_MAX_ACCRUAL_AMOUNT = Decimal("999999999999.99")
_MAX_PG_INT32 = 2_147_483_647
_CTRL_SINGLE_RE = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_MULTI_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _is_valid_pg_int32(value: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= _MAX_PG_INT32


def _reject_control_chars(value: str | None, *, multiline: bool = False) -> None:
    if value is None:
        return
    pattern = _CTRL_MULTI_RE if multiline else _CTRL_SINGLE_RE
    if pattern.search(value):
        raise InvalidAccrualError("feltet inneholder ugyldige tegn")


MIN_MONTHS = 2
MAX_MONTHS = 60
MIN_EXPLANATION = 10
MAX_DESCRIPTION = 255
MAX_NOTE = 1000
MAX_CANCEL_REASON = 500

_START_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")

DEFAULT_BALANCE_ACCOUNT: dict[AccrualKind, str] = {
    AccrualKind.FORSKUDDSBETALT_KOSTNAD: "1700",
    AccrualKind.FORSKUDDSFAKTURERT_INNTEKT: "2970",
}

_KIND_LABELS: dict[AccrualKind, str] = {
    AccrualKind.FORSKUDDSBETALT_KOSTNAD: "forskuddsbetalt kostnad",
    AccrualKind.FORSKUDDSFAKTURERT_INNTEKT: "forskuddsfakturert inntekt",
}

# Accounts with dedicated sub-ledger or statutory rules that must never be used
# as an accrual deferral balance account.
_FORBIDDEN_BALANCE_ACCOUNTS: frozenset[str] = (
    frozenset(
        {
            BANK_ACCOUNT,
            CASH_ACCOUNT,
            RECEIVABLES_ACCOUNT,
            PAYABLES_ACCOUNT,
            OUTPUT_VAT_ACCOUNT,
            INPUT_VAT_ACCOUNT,
            VAT_SETTLEMENT_ACCOUNT,
        }
    )
    | CLOSING_ACCOUNTS
)

_FORBIDDEN_RESULT_ACCOUNTS: frozenset[str] = (
    frozenset({OUTPUT_VAT_ACCOUNT, INPUT_VAT_ACCOUNT}) | CLOSING_ACCOUNTS
)


@dataclass(frozen=True)
class PlannedInstallment:
    """One calculated monthly installment before persistence."""

    installment_no: int
    period_year: int
    period_month: int
    posting_date: date
    amount: Decimal


@dataclass(frozen=True)
class PreviewWarning:
    """A non-fatal notice or blocking issue surfaced during preview."""

    code: str
    blocking: bool
    message: str


@dataclass(frozen=True)
class ReclassificationPreview:
    """The upfront deferral voucher that will be posted when for_omklassifisering is True."""

    posting_date: date
    debit_account_number: str
    debit_account_description: str
    credit_account_number: str
    credit_account_description: str
    amount: Decimal


@dataclass(frozen=True)
class AccrualPreview:
    """Exact schedule calculation returned without writing anything to the database."""

    kind: AccrualKind
    description: str
    note: str | None
    total_amount: Decimal
    result_account_number: str
    result_account_description: str
    balance_account_number: str
    balance_account_description: str
    will_create_balance_account: bool
    start_year: int
    start_month: int
    months: int
    for_omklassifisering: bool
    reclassification: ReclassificationPreview | None
    source_transaction_id: int | None
    source_voucher_no: str | None
    party_id: int | None
    party_name: str | None
    dimension_value_ids: tuple[int, ...]
    installments: list[PlannedInstallment]
    warnings: list[PreviewWarning]

    @property
    def postable(self) -> bool:
        return not any(w.blocking for w in self.warnings)


@dataclass(frozen=True)
class InstallmentView:
    """One installment read back with linked voucher numbers."""

    id: int
    installment_no: int
    period_year: int
    period_month: int
    posting_date: date
    amount: Decimal
    status: InstallmentStatus
    transaction_id: int | None
    voucher_no: str | None
    reversal_transaction_id: int | None
    reversal_voucher_no: str | None
    posted_at: datetime | None
    reversed_at: datetime | None


@dataclass(frozen=True)
class ScheduleView:
    """One accrual schedule read back with derived totals and linked vouchers."""

    id: int
    company_id: int
    kind: AccrualKind
    status: AccrualStatus
    description: str
    note: str | None
    total_amount: Decimal
    result_account_number: str
    result_account_description: str | None
    balance_account_number: str
    balance_account_description: str | None
    start_year: int
    start_month: int
    months: int
    for_omklassifisering: bool
    reclassification_date: date | None
    reclassification_transaction_id: int | None
    reclassification_voucher_no: str | None
    reclassification_reversal_transaction_id: int | None
    reclassification_reversal_voucher_no: str | None
    source_transaction_id: int | None
    source_voucher_no: str | None
    party_id: int | None
    party_name: str | None
    dimension_value_ids: tuple[int, ...]
    posted_count: int
    remaining_count: int
    cancelled_count: int
    reversed_count: int
    due_count: int
    posted_amount: Decimal
    remaining_amount: Decimal
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_by_id: int | None
    created_by_name: str | None
    created_at: datetime
    installments: list[InstallmentView]


@dataclass(frozen=True)
class AccrualInput:
    """Validated request shape shared by preview and creation."""

    kind: AccrualKind
    description: str
    total_amount: Decimal
    result_account_number: str
    start_month: str
    months: int
    balance_account_number: str | None = None
    for_omklassifisering: bool = True
    reclassification_date: date | None = None
    source_transaction_pk: int | None = None
    party_pk: int | None = None
    dimension_value_ids: tuple[int, ...] = ()
    note: str | None = None


@dataclass(frozen=True)
class _ResolvedInput:
    kind: AccrualKind
    description: str
    note: str | None
    total_amount: Decimal
    result_account: Account
    balance_account_number: str
    balance_account: Account | None
    balance_account_description: str
    will_create_balance_account: bool
    start_year: int
    start_month: int
    months: int
    for_omklassifisering: bool
    reclassification_date: date | None
    source_transaction: Transaction | None
    party: Party | None
    dimension_values: tuple[DimensionValue, ...]
    installments: list[PlannedInstallment]


def parse_start_month(value: str) -> tuple[int, int]:
    """Parse ``YYYY-MM`` into ``(year, month)`` or raise :class:`InvalidAccrualError`."""
    cleaned = value.strip()
    match = _START_MONTH_RE.match(cleaned)
    if not match:
        raise InvalidAccrualError("startmåned må oppgis på formatet ÅÅÅÅ-MM, for eksempel 2026-01")
    year = int(match.group(1))
    month = int(match.group(2))
    if not 2000 <= year <= 2100:
        raise InvalidAccrualError("startåret må være mellom 2000 og 2100")
    return year, month


def split_amount(total_amount: Decimal, months: int) -> list[Decimal]:
    """Split ``total_amount`` evenly into ``months`` øre-exact installments.

    Any rounding remainder is placed deterministically on the final installment
    so the sum of installments equals ``total_amount`` to the exact øre and
    every installment is strictly positive.
    """
    if not isinstance(total_amount, Decimal) or not total_amount.is_finite():
        raise InvalidAmountError("beløpet må være et desimaltall")
    exponent = total_amount.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidAmountError("beløpet kan ikke ha brøkdeler av et øre")
    if total_amount <= ZERO:
        raise InvalidAmountError("beløpet må være større enn null")
    if total_amount > _MAX_ACCRUAL_AMOUNT:
        raise InvalidAmountError("beløpet er for stort")
    if not MIN_MONTHS <= months <= MAX_MONTHS:
        raise InvalidAccrualError(f"antall måneder må være mellom {MIN_MONTHS} og {MAX_MONTHS}")
    minimum_total = ORE * months
    if total_amount < minimum_total:
        raise InvalidAccrualError(
            f"beløpet ({total_amount:.2f} kr) er for lavt til å fordeles på {months} måneder "
            f"(minst {minimum_total:.2f} kr, ett øre per måned)"
        )

    try:
        quantised_total = total_amount.quantize(ORE)
    except InvalidOperation:
        raise InvalidAmountError("beløpet er for stort") from None
    base = (quantised_total / Decimal(months)).quantize(ORE, rounding=ROUND_HALF_UP)
    last = quantised_total - base * (months - 1)
    if last <= ZERO:
        # Tiny amounts where ROUND_HALF_UP pushes (months - 1) * base >= total
        # (for example 1.00 kr over 60 months): floor the monthly base so the
        # final installment remains positive and absorbs the remainder.
        base = (quantised_total / Decimal(months)).quantize(ORE, rounding=ROUND_DOWN)
        last = quantised_total - base * (months - 1)
    return [base] * (months - 1) + [last]


def build_installment_plan(
    start_year: int, start_month: int, months: int, total_amount: Decimal
) -> list[PlannedInstallment]:
    """Generate monthly installments dated the 1st of each covered month."""
    amounts = split_amount(total_amount, months)
    start_ordinal = start_year * 12 + (start_month - 1)
    plan: list[PlannedInstallment] = []
    for index, amount in enumerate(amounts):
        year, zero_month = divmod(start_ordinal + index, 12)
        month = zero_month + 1
        plan.append(
            PlannedInstallment(
                installment_no=index + 1,
                period_year=year,
                period_month=month,
                posting_date=date(year, month, 1),
                amount=amount,
            )
        )
    if plan and plan[-1].period_year > 2100:
        raise InvalidAccrualError("periodiseringen kan ikke løpe forbi år 2100")
    return plan


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _has_standing_clearing_voucher(schedule: AccrualSchedule) -> bool:
    return any(
        item.status == InstallmentStatus.AVBRUTT.value
        and item.transaction_pk is not None
        and item.reversal_transaction_pk is None
        for item in schedule.installments
    )


def is_fully_reversed(schedule: AccrualSchedule) -> bool:
    """Return True when every posted voucher on ``schedule`` has been reversed."""
    statuses = {InstallmentStatus(item.status) for item in schedule.installments}
    if InstallmentStatus.PLANLAGT in statuses or InstallmentStatus.BOKFORT in statuses:
        return False
    if _has_standing_clearing_voucher(schedule):
        return False
    if (
        schedule.reclassification_transaction_pk is not None
        and schedule.reclassification_reversal_transaction_pk is None
    ):
        return False
    if schedule.reclassification_reversal_transaction_pk is not None:
        return True
    # Without an upfront reclassification voucher, full reversal holds once
    # zero posted/planned/clearing vouchers remain and at least one installment
    # or clearing voucher was reversed (distinguishing reversed schedules from
    # schedules cancelled before anything was ever posted).
    return any(
        item.reversal_transaction_pk is not None or item.status == InstallmentStatus.REVERSERT.value
        for item in schedule.installments
    )


def derive_status(schedule: AccrualSchedule) -> AccrualStatus:
    """Derive overall schedule status from its installment and voucher states."""
    statuses = {InstallmentStatus(item.status) for item in schedule.installments}
    if InstallmentStatus.PLANLAGT in statuses:
        return AccrualStatus.AKTIV
    if is_fully_reversed(schedule):
        return AccrualStatus.REVERSERT
    if InstallmentStatus.AVBRUTT in statuses or schedule.cancelled_at is not None:
        return AccrualStatus.AVBRUTT
    if statuses == {InstallmentStatus.BOKFORT}:
        return AccrualStatus.FULLFORT
    # Partial reversal left unreleased deferral balance (e.g. {BOKFORT, REVERSERT}
    # or {REVERSERT} with an unreversed reclassification): stay AKTIV so the
    # remaining balance on 1700/2970 stays visible and actionable.
    if InstallmentStatus.BOKFORT in statuses or InstallmentStatus.REVERSERT in statuses:
        return AccrualStatus.AKTIV
    return AccrualStatus.AVBRUTT

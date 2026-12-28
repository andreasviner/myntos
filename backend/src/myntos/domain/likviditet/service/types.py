"""Data types, constants, and formatting helpers for liquidity forecasting."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from myntos.core.clock import OSLO, oslo_today
from myntos.core.formatting import format_kroner
from myntos.domain.bank.payment_models import BankConsentStatus
from myntos.domain.ledger.posting import ZERO, quantize_money

_OSLO = OSLO
MIN_HORIZON_DAYS = 7
MAX_HORIZON_DAYS = 365
DEFAULT_HORIZON_DAYS = 90
OVERDUE_RECEIVABLES_WARNING_THRESHOLD = Decimal("10000.00")
LIVE_BANK_DIFF_WARNING_THRESHOLD = Decimal("1.00")

_ACTIVE_CONSENT_STATUSES = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)
_FINAL_PSD2_PAYMENT_STATUSES = frozenset({"Completed", "Rejected", "Cancelled", "Failed"})

_MAX_RECURRING_STEPS = 600
_MVA_OVERDUE_LOOKBACK_DAYS = 365

_MONTH_NAMES_NB: tuple[str, ...] = (
    "Januar",
    "Februar",
    "Mars",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Desember",
)

_MONTH_SHORT_EN: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

_AGA_TERM_LABELS: dict[int, str] = {
    1: "jan-feb",
    2: "jan-feb",
    3: "mar-apr",
    4: "mar-apr",
    5: "mai-jun",
    6: "mai-jun",
    7: "jul-aug",
    8: "jul-aug",
    9: "sep-okt",
    10: "sep-okt",
    11: "nov-des",
    12: "nov-des",
}


class ForecastCategory(enum.StrEnum):
    """Origin category for a forecasted or overdue cash movement."""

    KUNDEFORDRING = "kundefordring"
    LEVERANDORGJELD = "leverandorgjeld"
    FAST_FAKTURA = "fast_faktura"
    MVA = "mva"
    LONN = "lonn"
    FORSKUDDSTREKK = "forskuddstrekk"
    AGA = "aga"


CATEGORY_LABELS: dict[ForecastCategory, str] = {
    ForecastCategory.KUNDEFORDRING: "Kundefordring",
    ForecastCategory.LEVERANDORGJELD: "Leverandørgjeld",
    ForecastCategory.FAST_FAKTURA: "Fast faktura",
    ForecastCategory.MVA: "MVA",
    ForecastCategory.LONN: "Lønn",
    ForecastCategory.FORSKUDDSTREKK: "Forskuddstrekk",
    ForecastCategory.AGA: "Arbeidsgiveravgift",
}


@dataclass(frozen=True)
class CashAccountBalance:
    """Opening balance of one cash/bank account included in the forecast."""

    account_number: str
    description: str
    balance: Decimal


@dataclass(frozen=True)
class LiveBankAccountSnapshot:
    """Latest stored balance for one bank account that is connected to the bank.

    ``connected_account_id`` and ``consent_status`` belong to PSD2, and are ``None`` for an
    account a direct bank connection delivers for.
    """

    connected_account_id: int | None
    name: str | None
    account: str | None
    currency: str
    booked_balance: Decimal | None
    available_balance: Decimal | None
    balance_fetched_at: datetime | None
    last_synced_at: datetime | None
    consent_status: str | None
    #: The day the balance is true for.
    balance_date: date | None = None
    bank_account_id: int | None = None


@dataclass(frozen=True)
class CashForecastEvent:
    """One expected (or overdue) cash inflow or outflow."""

    event_date: date
    category: ForecastCategory
    category_label: str
    description: str
    counterparty: str | None
    reference: str | None
    # Signed NOK amount: > 0 inflow, < 0 outflow.
    amount: Decimal
    # False for booked/open obligations; True for forward projections.
    is_projected: bool
    # True for items in overdue_items (event_date < today).
    is_overdue: bool
    source_route: str
    source_id: int | None = None
    currency_note: str | None = None
    # True when projected figures fell back to the latest enacted tax/AGA year.
    is_provisional: bool = False


@dataclass(frozen=True)
class CashForecastPoint:
    """Cumulative cash flow bucket (one ISO week or one calendar month)."""

    period: str
    label: str
    start_date: date
    end_date: date
    opening_balance: Decimal
    inflows: Decimal
    outflows: Decimal
    net_change: Decimal
    closing_balance: Decimal
    event_count: int


@dataclass(frozen=True)
class CashForecast:
    """Complete deterministic cash flow forecast for a single company."""

    company_id: int
    as_of: date
    horizon_days: int
    horizon_end: date
    include_recurring: bool
    include_payroll: bool
    include_mva: bool
    opening_balance: Decimal
    ending_balance: Decimal
    lowest_balance: Decimal
    lowest_balance_date: date
    goes_negative: bool
    total_inflows: Decimal
    total_outflows: Decimal
    net_change: Decimal
    overdue_receivables_total: Decimal
    overdue_payables_total: Decimal
    cash_accounts: tuple[CashAccountBalance, ...]
    weekly_points: tuple[CashForecastPoint, ...]
    monthly_points: tuple[CashForecastPoint, ...]
    events: tuple[CashForecastEvent, ...]
    overdue_items: tuple[CashForecastEvent, ...]
    warnings: tuple[str, ...]
    opening_balance_source: Literal["gl", "live_bank"] = "gl"
    gl_opening_balance: Decimal = ZERO
    live_bank_accounts: tuple[LiveBankAccountSnapshot, ...] = ()
    live_booked_total: Decimal | None = None
    live_available_total: Decimal | None = None
    gl_vs_live_bank_diff: Decimal | None = None
    pending_psd2_payments_count: int = 0
    pending_psd2_payments_total: Decimal = ZERO
    # True when projected payroll/tax/AGA events extend into a year without enacted
    # Skatteetaten tables yet and reuse the latest supported year as provisional rates.
    provisional: bool = False
    provisional_years: tuple[int, ...] = ()


today_in_norway = oslo_today


def _to_decimal(value: object) -> Decimal:
    if value is None:
        return ZERO
    if isinstance(value, Decimal):
        return quantize_money(value)
    return quantize_money(Decimal(str(value)))


def _kroner(value: Decimal) -> str:
    """Format Decimal as Norwegian kroner text without currency suffix (e.g. ``12 345,67``)."""
    return format_kroner(quantize_money(value))


def _nok_en(value: Decimal) -> str:
    """Format Decimal as English NOK text (e.g. ``NOK 12,345.67`` or ``-NOK 15,000.00``)."""
    quantized = quantize_money(value)
    sign = "-" if quantized < ZERO else ""
    formatted = format_kroner(abs(quantized), thousands_sep=",", decimal_sep=".")
    return f"{sign}NOK {formatted}"


def _date_en(value: date) -> str:
    """Format a date in concise English form matching the UI (e.g. ``15 Apr 2026``)."""
    return f"{value.day} {_MONTH_SHORT_EN[value.month - 1]} {value.year}"


def _aga_term_label(year: int, month: int) -> str:
    return f"{_AGA_TERM_LABELS[month]} {year}"


def _next_month(year: int, month: int) -> tuple[int, int]:
    if month == 12:
        return year + 1, 1
    return year, month + 1

"""Statutory rate tables, pure fee/interest calculators, and result types for reminders."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from myntos.domain.faktura.models import InvoiceReminder, ReminderKind, SalesDocument
from myntos.domain.faktura.payments import PaymentState
from myntos.domain.ledger.posting import ZERO, quantize_money

# --- Statutory rate tables --------------------------------------------------------------

# Inkassosats (inkassoforskriften § 1-3), sorted ascending by effective_from date.
# Purregebyr cap is 1/20 of inkassosats since 2020-10-01 (rounded half-up to whole krone).
INKASSOSATS_SCHEDULE: tuple[tuple[date, Decimal], ...] = (
    (date(2020, 10, 1), Decimal("700.00")),
    (date(2026, 1, 1), Decimal("750.00")),
)
# Last calendar date covered by an enacted inkassosats regulation. Dates beyond
# this fall back to the latest known rate and are flagged as provisional so
# users can verify the statutory fee cap once the new year's rate is published.
INKASSOSATS_ENACTED_THROUGH = date(2026, 12, 31)

# Statutory half-yearly default interest rates (forsinkelsesrenteloven § 3),
# stored as annual fractions matching the ledger's RATE convention.
# 2027 H1: FOR-2026-12-17-2976 (Finanstilsynet, 12.50 % p.a., standardkompensasjon 420 kr).
DEFAULT_INTEREST_RATES: tuple[tuple[date, date, Decimal], ...] = (
    (date(2024, 1, 1), date(2024, 6, 30), Decimal("0.125000")),
    (date(2024, 7, 1), date(2024, 12, 31), Decimal("0.125000")),
    (date(2025, 1, 1), date(2025, 6, 30), Decimal("0.125000")),
    (date(2025, 7, 1), date(2025, 12, 31), Decimal("0.122500")),
    (date(2026, 1, 1), date(2026, 6, 30), Decimal("0.120000")),
    (date(2026, 7, 1), date(2026, 12, 31), Decimal("0.122500")),
    (date(2027, 1, 1), date(2027, 6, 30), Decimal("0.125000")),
)

MIN_DAYS_BEFORE_FEE = 14
MIN_DAYS_BEFORE_INKASSOVARSEL = 14
MIN_STATUTORY_PAYMENT_DEADLINE_DAYS = 14
DEFAULT_INFORMAL_PAYMENT_DEADLINE_DAYS = 7
MAX_FEE_BEARING_NOTICES = 2

_KRONE = Decimal("1")
_DAYS_IN_YEAR = Decimal("365")
_DESCRIPTION_LENGTH = 255
_MAX_NOTE_LENGTH = 500
_MAX_REASON_LENGTH = 1000

# Standard output VAT codes on a sales invoice mapped to the corresponding
# input deduction code used for tapPåKrav (mval § 4-7) in the MVA-melding.
_OUTPUT_TO_INPUT_VAT_CODE: dict[str, str] = {
    "3": "1",
    "31": "11",
    "32": "12",
    "33": "13",
}

_KIND_VOUCHER_LABELS: dict[ReminderKind, str] = {
    ReminderKind.BETALINGSPAMINNELSE: "Betalingspåminnelse",
    ReminderKind.PURRING: "Purring",
    ReminderKind.INKASSOVARSEL: "Inkassovarsel",
}


# --- Pure statutory rate & interest calculators -----------------------------------------


def inkassosats_on(on: date) -> Decimal:
    """Norwegian inkassosats effective on ``on`` (inkassoforskriften § 1-3)."""
    chosen = INKASSOSATS_SCHEDULE[0][1]
    for effective_from, sats in INKASSOSATS_SCHEDULE:
        if on >= effective_from:
            chosen = sats
    return chosen


def inkassosats_status_on(on: date) -> tuple[Decimal, bool]:
    """Return ``(inkassosats, is_provisional)`` on ``on``.

    ``is_provisional`` is ``True`` when ``on`` is later than
    :data:`INKASSOSATS_ENACTED_THROUGH` (for example 2027+ before the statutory
    regulation is published), in which case the latest enacted rate is returned
    as a fallback alongside a clear warning.
    """
    return inkassosats_on(on), on > INKASSOSATS_ENACTED_THROUGH


def max_purregebyr_on(on: date) -> Decimal:
    """Statutory ceiling for purregebyr / inkassovarsel fee on ``on``.

    Inkassoforskriften § 1-2 sets the cap at 1/20 of the inkassosats, rounded
    half-up to the nearest whole krone (35.00 kr in 2020-2025, 38.00 kr from 2026).
    """
    raw = inkassosats_on(on) / Decimal("20")
    whole_krone = raw.quantize(_KRONE, rounding=ROUND_HALF_UP)
    return whole_krone.quantize(Decimal("0.01"))


def statutory_interest_rate_on(on: date) -> tuple[Decimal, bool]:
    """Annual statutory default interest fraction on ``on`` and whether fallback was used.

    Returns ``(rate, is_fallback)``. ``is_fallback`` is ``True`` when ``on`` falls
    outside the published half-year table, in which case the nearest published rate
    is returned so preview can warn the user clearly.
    """
    for start, end, rate in DEFAULT_INTEREST_RATES:
        if start <= on <= end:
            return rate, False
    if on < DEFAULT_INTEREST_RATES[0][0]:
        return DEFAULT_INTEREST_RATES[0][2], True
    return DEFAULT_INTEREST_RATES[-1][2], True


def calculate_default_interest(
    principal: Decimal,
    *,
    interest_from: date,
    through: date,
    override_rate: Decimal | None = None,
) -> tuple[Decimal, int, Decimal, bool]:
    """Compute exact daily non-compounding statutory default interest.

    Counts inclusive calendar days from ``interest_from`` through ``through``
    (where ``interest_from`` is the day after the due date or the day after the
    previous interest-bearing reminder's ``sent_date``). Splits across half-year
    statutory rate boundaries when ``override_rate`` is ``None`` and rounds once
    half-up to øre using ``(principal * annual_rate * days) / 365``.

    Returns ``(interest_amount, interest_days, rate_on_through, used_fallback)``.
    """
    if override_rate is not None:
        effective_rate = override_rate
        used_fallback = False
    else:
        effective_rate, used_fallback = statutory_interest_rate_on(through)

    if principal <= ZERO or through < interest_from:
        return ZERO, 0, effective_rate, used_fallback

    total_days = (through - interest_from).days + 1
    if override_rate is not None:
        raw_interest = (principal * override_rate * Decimal(total_days)) / _DAYS_IN_YEAR
        return quantize_money(raw_interest), total_days, override_rate, False

    raw_interest = Decimal("0")
    cursor = interest_from
    any_fallback = False

    # Walk each published half-year bracket overlapping [interest_from, through],
    # plus any leading/trailing days outside the table.
    first_start, _, first_rate = DEFAULT_INTEREST_RATES[0]
    if cursor < first_start:
        seg_end = min(through, first_start - timedelta(days=1))
        seg_days = (seg_end - cursor).days + 1
        raw_interest += (principal * first_rate * Decimal(seg_days)) / _DAYS_IN_YEAR
        any_fallback = True
        cursor = seg_end + timedelta(days=1)

    for start, end, rate in DEFAULT_INTEREST_RATES:
        if cursor > through:
            break
        if cursor > end or through < start:
            continue
        seg_start = max(cursor, start)
        seg_end = min(through, end)
        seg_days = (seg_end - seg_start).days + 1
        raw_interest += (principal * rate * Decimal(seg_days)) / _DAYS_IN_YEAR
        cursor = seg_end + timedelta(days=1)

    if cursor <= through:
        _, _, last_rate = DEFAULT_INTEREST_RATES[-1]
        seg_days = (through - cursor).days + 1
        raw_interest += (principal * last_rate * Decimal(seg_days)) / _DAYS_IN_YEAR
        any_fallback = True

    return quantize_money(raw_interest), total_days, effective_rate, any_fallback


# --- Result dataclasses -----------------------------------------------------------------


@dataclass(frozen=True)
class ReminderRecord:
    """One persisted reminder enriched with its voucher number and reversal status."""

    reminder: InvoiceReminder
    voucher_no: str | None
    voucher_reversed: bool


@dataclass(frozen=True)
class ReminderEligibility:
    """Current reminder and write-off eligibility snapshot for an issued invoice."""

    can_remind: bool
    reason_not_eligible: str | None
    payment_state: PaymentState
    invoice_total: Decimal
    paid: Decimal
    reminder_charges: Decimal
    written_off: Decimal
    remaining_principal: Decimal
    outstanding: Decimal
    due_date: date | None
    as_of_date: date
    days_overdue: int
    inkassosats: Decimal
    max_legal_fee: Decimal
    fee_allowed: bool
    fee_reason: str | None
    inkassovarsel_allowed: bool
    inkassovarsel_reason: str | None
    statutory_interest_rate: Decimal
    interest_days: int
    suggested_interest: Decimal
    fee_bearing_notices_sent: int
    can_write_off: bool
    write_off_voucher_id: int | None
    write_off_voucher_no: str | None
    write_off_date: date | None
    inkassosats_is_provisional: bool = False


@dataclass(frozen=True)
class ReminderPreview:
    """Computed figures, statutory text, and warnings for a proposed reminder."""

    kind: ReminderKind
    sequence_no: int
    sent_date: date
    new_due_date: date
    days_overdue: int
    invoice_total: Decimal
    previously_paid: Decimal
    prior_charges: Decimal
    principal_amount: Decimal
    max_legal_fee: Decimal
    fee_amount: Decimal
    interest_days: int
    interest_rate: Decimal
    interest_amount: Decimal
    total_amount: Decimal
    will_post_voucher: bool
    statutory_notice: str | None
    warnings: tuple[str, ...]
    allowed: bool
    blocking_reason: str | None
    inkassosats_is_provisional: bool = False
    previously_credited: Decimal = ZERO


@dataclass(frozen=True)
class WriteOffVatLine:
    """One proportional VAT reclamation group booked on a bad-debt write-off."""

    input_tax_code: str
    rate: Decimal
    net_amount: Decimal
    vat_amount: Decimal


@dataclass(frozen=True)
class WriteOffResult:
    """Summary of a posted bad-debt write-off voucher (tap på fordring)."""

    document: SalesDocument
    voucher_id: int
    voucher_no: str
    written_off_on: date
    gross_written_off: Decimal
    net_loss: Decimal
    vat_reclaimed: Decimal
    vat_lines: tuple[WriteOffVatLine, ...]
    payment_state: PaymentState

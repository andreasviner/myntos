"""Norwegian statutory invoice reminders (purring, inkassovarsel), default interest,
and bad-debt write-offs (tap på fordring, konto 7830).

Legal basis encoded here:

1. **Inkassoforskriften § 1-2 (purregebyr / inkassovarsel fee):**
   A reminder fee may only be charged when the notice is sent at least 14 days
   after the original due date and grants at least a 14-day new payment deadline.
   Since 1 October 2020 (forskrift 12. juni 2020 nr. 1221), the fee is capped at
   **1/20 of the current inkassosats** (reduced from the pre-2020 1/10 cap),
   rounded half-up to the nearest whole krone:
   - 2020-10-01 to 2025-12-31: inkassosats 700 kr -> max 35.00 kr (700 / 20)
   - From 2026-01-01: inkassosats 750 kr -> max 38.00 kr (750 / 20 = 37.50 -> 38)

2. **Inkassoforskriften § 1-3 (maximum fee-bearing notices):**
   At most two fee-bearing pre-collection notices may be charged per claim
   (either two ``purring``, or one ``purring`` plus one ``inkassovarsel``; at
   most one fee-bearing ``inkassovarsel``), and each subsequent fee-bearing
   notice requires at least 14 days after the previous one. Further reminders
   remain allowed with ``fee_amount = 0.00``.

3. **Inkassoloven § 9 (inkassovarsel):**
   May be sent earliest 14 days after original due date, must grant at least a
   14-day payment deadline, and must state in writing that failure to pay may
   lead to debt collection with additional costs (:data:`INKASSOVARSEL_STATUTORY_TEXT`).

4. **Forsinkelsesrenteloven § 3 (forsinkelsesrente):**
   Finansdepartementet sets the statutory annual interest rate every 1 January
   and 1 July (Norges Bank policy rate + 8 percentage points). Interest accrues
   strictly on remaining unpaid invoice principal (never compounding prior
   interest or fees), computed day-by-day as ``(principal * rate * days) / 365``
   and rounded half-up to øre. Each interest-bearing reminder bills only the
   increment since the previous interest-bearing reminder so interest is never
   double-booked.

5. **Merverdiavgiftsloven § 4-7 (tap på fordring):**
   When an unpaid receivable is written off as finally lost, account 1500 is
   credited for the open balance (with ``party`` and ``settles_document_pk``),
   7830 is debited for the net loss, and output VAT originally charged on the
   unpaid portion is reclaimed on 2710 via ``vat_specification = 'tapPåKrav'``
   (codes 1/11/12/13) when the company is VAT-registered. Because the MVA
   aggregator reads every posted line carrying ``vat_specification``, this
   integrates cleanly with the MVA-melding with zero double-deduction.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.i18n import is_english
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE, VoucherExplanation
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura import payments as payment_service
from myntos.domain.faktura import reminders_pdf
from myntos.domain.faktura.errors import (
    InvalidReminderError,
    InvalidWriteOffError,
    InvoiceNotWritableOffError,
    ReminderNotAllowedError,
    ReminderNotFoundError,
)
from myntos.domain.faktura.models import (
    InvoiceReminder,
    ReminderKind,
    SalesDocument,
)
from myntos.domain.faktura.payments import PaymentState, Settlement, today_in_norway
from myntos.domain.faktura.reminders_pdf import (
    INKASSOVARSEL_STATUTORY_TEXT,
    INKASSOVARSEL_STATUTORY_TEXT_EN,
)
from myntos.domain.faktura.service import _sales_journal, _voucher_number, get_document
from myntos.domain.faktura.totals import totals
from myntos.domain.faktura.vat import VatCategory, category_for
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    BAD_DEBT_ACCOUNT,
    BAD_DEBT_VOUCHER_TYPE,
    INPUT_VAT_ACCOUNT,
    INTEREST_INCOME_ACCOUNT,
    RECEIVABLES_ACCOUNT,
    REMINDER_FEE_ACCOUNT,
    REMINDER_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import ChartIncompleteError, InactiveAccountError
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.vatstatus import registered_on
from myntos.domain.mva.codes import Spesifikasjon
from myntos.storage.base import DocumentStorage

# --- Statutory rate tables --------------------------------------------------------------

# Inkassosats (inkassoforskriften § 1-3), sorted ascending by effective_from date.
# Purregebyr cap is 1/20 of inkassosats since 2020-10-01 (rounded half-up to whole krone).
INKASSOSATS_SCHEDULE: tuple[tuple[date, Decimal], ...] = (
    (date(2020, 10, 1), Decimal("700.00")),
    (date(2026, 1, 1), Decimal("750.00")),
)

# Statutory half-yearly default interest rates (forsinkelsesrenteloven § 3),
# stored as annual fractions matching the ledger's RATE convention.
DEFAULT_INTEREST_RATES: tuple[tuple[date, date, Decimal], ...] = (
    (date(2024, 1, 1), date(2024, 6, 30), Decimal("0.125000")),
    (date(2024, 7, 1), date(2024, 12, 31), Decimal("0.125000")),
    (date(2025, 1, 1), date(2025, 6, 30), Decimal("0.125000")),
    (date(2025, 7, 1), date(2025, 12, 31), Decimal("0.122500")),
    (date(2026, 1, 1), date(2026, 6, 30), Decimal("0.120000")),
    (date(2026, 7, 1), date(2026, 12, 31), Decimal("0.122500")),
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


# --- Internal helpers -------------------------------------------------------------------


def _check_money_precision(value: Decimal, *, field_name: str) -> Decimal:
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidReminderError(f"{field_name} kan ikke ha brøkdeler av et øre")
    if value < ZERO:
        raise InvalidReminderError(f"{field_name} kan ikke være negativt")
    return value.quantize(Decimal("0.01"))


def _remaining_principal(invoice_total: Decimal, settlement: Settlement) -> Decimal:
    """Unpaid portion of the original invoice principal (never includes fees/interest)."""
    unpaid_invoice = max(ZERO, invoice_total - settlement.credited - settlement.paid)
    return max(ZERO, min(settlement.outstanding, unpaid_invoice))


async def _load_reminders(
    db: AsyncSession, *, company: Company, document_pk: int
) -> list[ReminderRecord]:
    """All reminders issued on one invoice, oldest first, with reversal info."""
    rows = list(
        await db.scalars(
            select(InvoiceReminder)
            .where(
                InvoiceReminder.company_id == company.id,
                InvoiceReminder.sales_document_id == document_pk,
            )
            .order_by(InvoiceReminder.sequence_no, InvoiceReminder.id)
        )
    )
    voucher_pks = [r.transaction_pk for r in rows if r.transaction_pk is not None]
    voucher_nos: dict[int, str] = {}
    reversed_pks: set[int] = set()
    if voucher_pks:
        tx_rows = (
            await db.execute(
                select(Transaction.id, Transaction.transaction_id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(Journal.company_id == company.id, Transaction.id.in_(voucher_pks))
            )
        ).all()
        voucher_nos = {row.id: row.transaction_id for row in tx_rows}
        rev_rows = await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(voucher_pks),
            )
        )
        reversed_pks = {pk for pk in rev_rows if pk is not None}

    return [
        ReminderRecord(
            reminder=item,
            voucher_no=(
                voucher_nos.get(item.transaction_pk) if item.transaction_pk is not None else None
            ),
            voucher_reversed=(
                item.transaction_pk in reversed_pks if item.transaction_pk is not None else False
            ),
        )
        for item in rows
    ]


def _notice_history_stats(
    records: list[ReminderRecord],
) -> tuple[int, bool, date | None, date | None, date | None]:
    """Summarise standing fee/interest history across prior reminders.

    A reminder whose fee/interest voucher was reversed is not counted against
    the fee/interest caps, because the erroneous booking was undone.
    """
    fee_count = 0
    had_fee_inkassovarsel = False
    last_fee_date: date | None = None
    last_interest_date: date | None = None
    last_sent_date: date | None = None
    for rec in records:
        rem = rec.reminder
        if last_sent_date is None or rem.sent_date > last_sent_date:
            last_sent_date = rem.sent_date
        if rec.voucher_reversed:
            continue
        if rem.fee_amount > ZERO:
            fee_count += 1
            if rem.kind is ReminderKind.INKASSOVARSEL:
                had_fee_inkassovarsel = True
            if last_fee_date is None or rem.sent_date > last_fee_date:
                last_fee_date = rem.sent_date
        if rem.interest_amount > ZERO and (
            last_interest_date is None or rem.sent_date > last_interest_date
        ):
            last_interest_date = rem.sent_date
    return fee_count, had_fee_inkassovarsel, last_fee_date, last_interest_date, last_sent_date


def _fee_eligibility(
    *,
    kind: ReminderKind,
    sent_date: date,
    days_overdue: int,
    fee_count: int,
    had_fee_inkassovarsel: bool,
    last_fee_date: date | None,
) -> tuple[Decimal, str | None]:
    """Return ``(max_legal_fee, refusal_reason_if_zero)`` for ``kind`` on ``sent_date``."""
    en = is_english()
    if kind is ReminderKind.BETALINGSPAMINNELSE:
        return (
            ZERO,
            (
                "A payment reminder is sent without a reminder fee. Choose overdue notice "
                "(purring) or debt collection notice (inkassovarsel) to add a fee."
                if en
                else (
                    "Betalingspåminnelse sendes uten purregebyr. Velg purring eller inkassovarsel "
                    "for å legge på gebyr."
                )
            ),
        )
    if days_overdue < MIN_DAYS_BEFORE_FEE:
        remaining = MIN_DAYS_BEFORE_FEE - max(0, days_overdue)
        if en:
            day_word = "day" if remaining == 1 else "days"
            return (
                ZERO,
                "A reminder fee can only be charged 14 days after the due date "
                f"(Debt Collection Regulation § 1-2). {remaining} {day_word} remaining.",
            )
        day_word = "dag" if remaining == 1 else "dager"
        return (
            ZERO,
            f"Purregebyr kan først kreves 14 dager etter forfallsdato (inkassoforskriften § 1-2). "
            f"Det gjenstår {remaining} {day_word}.",
        )
    if fee_count >= MAX_FEE_BEARING_NOTICES:
        return (
            ZERO,
            (
                "The maximum number of fee-bearing notices (2) has already been sent for this "
                "claim under Debt Collection Regulation § 1-3. Further notices must be sent "
                "without a fee."
                if en
                else (
                    "Det er allerede sendt maksimalt antall gebyrbelagte varsler (2 stk.) for "
                    "dette kravet etter inkassoforskriften § 1-3. Nye varsler må sendes uten gebyr."
                )
            ),
        )
    if had_fee_inkassovarsel:
        return (
            ZERO,
            (
                "A fee-bearing debt collection notice (inkassovarsel) has already been sent for "
                "this invoice (Debt Collection Regulation § 1-3). Further notices must be sent "
                "without a fee."
                if en
                else (
                    "Det er allerede sendt gebyrbelagt inkassovarsel på denne fakturaen "
                    "(inkassoforskriften § 1-3). Nye varsler må sendes uten gebyr."
                )
            ),
        )
    if last_fee_date is not None:
        days_since_fee = (sent_date - last_fee_date).days
        if days_since_fee < MIN_DAYS_BEFORE_FEE:
            wait = MIN_DAYS_BEFORE_FEE - max(0, days_since_fee)
            if en:
                day_word = "day" if wait == 1 else "days"
                return (
                    ZERO,
                    "At least 14 days must pass after the previous fee-bearing reminder before "
                    f"a new fee can be charged (Debt Collection Regulation § 1-3). "
                    f"{wait} {day_word} remaining.",
                )
            day_word = "dag" if wait == 1 else "dager"
            return (
                ZERO,
                "Det må gå minst 14 dager etter forrige gebyrbelagte purring før nytt "
                "purregebyr kan kreves (inkassoforskriften § 1-3). "
                f"Det gjenstår {wait} {day_word}.",
            )
    return max_purregebyr_on(sent_date), None


def _compute_eligibility(
    *,
    document: SalesDocument,
    settlement: Settlement | None,
    records: list[ReminderRecord],
    as_of: date,
) -> ReminderEligibility:
    """Pure eligibility computation for listing reminders and UI state."""
    en = is_english()
    invoice_total = totals(document).payable
    sats = inkassosats_on(as_of)
    stat_rate, _ = statutory_interest_rate_on(as_of)
    fee_count, had_fee_inkasso, last_fee_date, last_interest_date, _ = _notice_history_stats(
        records
    )

    if document.is_credit_note:
        cn_short = (
            "A credit note cannot receive reminders." if en else "Kreditnota kan ikke purres."
        )
        return ReminderEligibility(
            can_remind=False,
            reason_not_eligible=(
                "A payment reminder cannot be sent for a credit note."
                if en
                else "Det kan ikke sendes purring på en kreditnota."
            ),
            payment_state=PaymentState.KREDITERT,
            invoice_total=invoice_total,
            paid=ZERO,
            reminder_charges=ZERO,
            written_off=ZERO,
            remaining_principal=ZERO,
            outstanding=ZERO,
            due_date=document.due_date,
            as_of_date=as_of,
            days_overdue=0,
            inkassosats=sats,
            max_legal_fee=ZERO,
            fee_allowed=False,
            fee_reason=cn_short,
            inkassovarsel_allowed=False,
            inkassovarsel_reason=cn_short,
            statutory_interest_rate=stat_rate,
            interest_days=0,
            suggested_interest=ZERO,
            fee_bearing_notices_sent=fee_count,
            can_write_off=False,
            write_off_voucher_id=None,
            write_off_voucher_no=None,
            write_off_date=None,
        )

    if not document.is_issued or settlement is None:
        draft_short = (
            "A draft invoice cannot receive reminders." if en else "Utkast kan ikke purres."
        )
        return ReminderEligibility(
            can_remind=False,
            reason_not_eligible=(
                "The invoice is a draft and must be issued before sending a reminder."
                if en
                else "Fakturaen er et utkast og må utstedes før den kan purres."
            ),
            payment_state=PaymentState.UBETALT,
            invoice_total=invoice_total,
            paid=ZERO,
            reminder_charges=ZERO,
            written_off=ZERO,
            remaining_principal=ZERO,
            outstanding=ZERO,
            due_date=document.due_date,
            as_of_date=as_of,
            days_overdue=0,
            inkassosats=sats,
            max_legal_fee=ZERO,
            fee_allowed=False,
            fee_reason=draft_short,
            inkassovarsel_allowed=False,
            inkassovarsel_reason=draft_short,
            statutory_interest_rate=stat_rate,
            interest_days=0,
            suggested_interest=ZERO,
            fee_bearing_notices_sent=fee_count,
            can_write_off=False,
            write_off_voucher_id=None,
            write_off_voucher_no=None,
            write_off_date=None,
        )

    principal = _remaining_principal(invoice_total, settlement)
    open_invoice = settlement.state in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}
    can_write_off = open_invoice and settlement.outstanding > ZERO
    due_date = document.due_date
    days_overdue = (as_of - due_date).days if due_date is not None else 0

    if not open_invoice or settlement.outstanding <= ZERO:
        if en:
            reasons = {
                PaymentState.BETALT: "The invoice is already paid.",
                PaymentState.KREDITERT: (
                    "The invoice has been credited and cannot receive reminders."
                ),
                PaymentState.TAPSFORT: (
                    "The invoice has been written off and cannot receive reminders."
                ),
            }
            why = reasons.get(settlement.state, "The invoice has no outstanding balance.")
        else:
            reasons = {
                PaymentState.BETALT: "Fakturaen er allerede betalt.",
                PaymentState.KREDITERT: "Fakturaen er kreditert og kan ikke purres.",
                PaymentState.TAPSFORT: "Fakturaen er tapsført og kan ikke purres.",
            }
            why = reasons.get(settlement.state, "Fakturaen har ikke noe utestående beløp.")
        return ReminderEligibility(
            can_remind=False,
            reason_not_eligible=why,
            payment_state=settlement.state,
            invoice_total=invoice_total,
            paid=settlement.paid,
            reminder_charges=settlement.reminder_charges,
            written_off=settlement.written_off,
            remaining_principal=principal,
            outstanding=settlement.outstanding,
            due_date=due_date,
            as_of_date=as_of,
            days_overdue=max(0, days_overdue),
            inkassosats=sats,
            max_legal_fee=ZERO,
            fee_allowed=False,
            fee_reason=why,
            inkassovarsel_allowed=False,
            inkassovarsel_reason=why,
            statutory_interest_rate=stat_rate,
            interest_days=0,
            suggested_interest=ZERO,
            fee_bearing_notices_sent=fee_count,
            can_write_off=False,
            write_off_voucher_id=settlement.write_off_voucher_id,
            write_off_voucher_no=settlement.write_off_voucher_no,
            write_off_date=settlement.write_off_date,
        )

    if due_date is None or days_overdue <= 0:
        if en:
            why = (
                "The invoice has no due date."
                if due_date is None
                else f"The invoice is not due until {due_date:%d.%m.%Y} and is not overdue yet."
            )
        else:
            why = (
                "Fakturaen har ikke forfallsdato."
                if due_date is None
                else f"Fakturaen forfaller først {due_date:%d.%m.%Y} og er ikke forfalt ennå."
            )
        return ReminderEligibility(
            can_remind=False,
            reason_not_eligible=why,
            payment_state=settlement.state,
            invoice_total=invoice_total,
            paid=settlement.paid,
            reminder_charges=settlement.reminder_charges,
            written_off=settlement.written_off,
            remaining_principal=principal,
            outstanding=settlement.outstanding,
            due_date=due_date,
            as_of_date=as_of,
            days_overdue=0,
            inkassosats=sats,
            max_legal_fee=ZERO,
            fee_allowed=False,
            fee_reason=why,
            inkassovarsel_allowed=False,
            inkassovarsel_reason=why,
            statutory_interest_rate=stat_rate,
            interest_days=0,
            suggested_interest=ZERO,
            fee_bearing_notices_sent=fee_count,
            can_write_off=can_write_off,
            write_off_voucher_id=settlement.write_off_voucher_id,
            write_off_voucher_no=settlement.write_off_voucher_no,
            write_off_date=settlement.write_off_date,
        )

    max_fee, fee_reason = _fee_eligibility(
        kind=ReminderKind.PURRING,
        sent_date=as_of,
        days_overdue=days_overdue,
        fee_count=fee_count,
        had_fee_inkassovarsel=had_fee_inkasso,
        last_fee_date=last_fee_date,
    )
    inkasso_allowed = days_overdue >= MIN_DAYS_BEFORE_INKASSOVARSEL
    inkasso_reason: str | None = None
    if not inkasso_allowed:
        remaining = MIN_DAYS_BEFORE_INKASSOVARSEL - days_overdue
        if en:
            day_word = "day" if remaining == 1 else "days"
            inkasso_reason = (
                "A debt collection notice (inkassovarsel) can be sent earliest 14 days after the "
                f"due date (Debt Collection Act § 9). {remaining} {day_word} remaining."
            )
        else:
            day_word = "dag" if remaining == 1 else "dager"
            inkasso_reason = (
                "Inkassovarsel kan tidligst sendes 14 dager etter forfallsdato "
                f"(inkassoloven § 9). Det gjenstår {remaining} {day_word}."
            )

    interest_base_date = max(due_date, last_interest_date) if last_interest_date else due_date
    interest_from = interest_base_date + timedelta(days=1)
    suggested_interest, interest_days, eff_rate, _ = calculate_default_interest(
        principal, interest_from=interest_from, through=as_of
    )

    return ReminderEligibility(
        can_remind=True,
        reason_not_eligible=None,
        payment_state=settlement.state,
        invoice_total=invoice_total,
        paid=settlement.paid,
        reminder_charges=settlement.reminder_charges,
        written_off=settlement.written_off,
        remaining_principal=principal,
        outstanding=settlement.outstanding,
        due_date=due_date,
        as_of_date=as_of,
        days_overdue=days_overdue,
        inkassosats=sats,
        max_legal_fee=max_fee,
        fee_allowed=max_fee > ZERO,
        fee_reason=fee_reason,
        inkassovarsel_allowed=inkasso_allowed,
        inkassovarsel_reason=inkasso_reason,
        statutory_interest_rate=eff_rate,
        interest_days=interest_days,
        suggested_interest=suggested_interest,
        fee_bearing_notices_sent=fee_count,
        can_write_off=can_write_off,
        write_off_voucher_id=settlement.write_off_voucher_id,
        write_off_voucher_no=settlement.write_off_voucher_no,
        write_off_date=settlement.write_off_date,
    )


def _evaluate_reminder(
    *,
    document: SalesDocument,
    settlement: Settlement | None,
    records: list[ReminderRecord],
    kind: ReminderKind,
    sent_date: date,
    new_due_date: date | None,
    fee_amount: Decimal | None,
    include_interest: bool,
    interest_rate_override: Decimal | None,
    today: date,
    strict: bool,
) -> ReminderPreview:
    """Validate and compute one reminder; raises when ``strict=True`` and blocked."""
    if document.is_credit_note:
        raise ReminderNotAllowedError("det kan ikke sendes purring på en kreditnota")
    if not document.is_issued or settlement is None:
        raise ReminderNotAllowedError("fakturaen er et utkast og må utstedes før den kan purres")
    if settlement.state is PaymentState.KREDITERT:
        raise ReminderNotAllowedError(
            f"faktura {document.document_number} er kreditert og kan ikke purres"
        )
    if settlement.state is PaymentState.TAPSFORT:
        raise ReminderNotAllowedError(
            f"faktura {document.document_number} er tapsført og kan ikke purres"
        )
    if settlement.state is PaymentState.BETALT or settlement.outstanding <= ZERO:
        raise ReminderNotAllowedError(f"faktura {document.document_number} er allerede betalt")
    if document.due_date is None:
        raise ReminderNotAllowedError("fakturaen mangler forfallsdato")
    if sent_date > today:
        raise InvalidReminderError(
            f"datoen {sent_date:%d.%m.%Y} er fram i tid. Velg dagens dato eller tidligere"
        )

    days_overdue = (sent_date - document.due_date).days
    if days_overdue <= 0:
        raise ReminderNotAllowedError(
            f"faktura {document.document_number} forfaller {document.due_date:%d.%m.%Y} "
            "og er ikke forfalt ennå"
        )

    fee_count, had_fee_inkasso, last_fee_date, last_interest_date, last_sent_date = (
        _notice_history_stats(records)
    )
    if last_sent_date is not None and sent_date < last_sent_date:
        raise InvalidReminderError(
            f"purredatoen ({sent_date:%d.%m.%Y}) kan ikke være tidligere enn forrige varsel "
            f"({last_sent_date:%d.%m.%Y})"
        )

    if interest_rate_override is not None and (
        interest_rate_override < ZERO or interest_rate_override > Decimal("1")
    ):
        raise InvalidReminderError("forsinkelsesrenten må være mellom 0 % og 100 %")

    default_term = (
        DEFAULT_INFORMAL_PAYMENT_DEADLINE_DAYS
        if kind is ReminderKind.BETALINGSPAMINNELSE
        else MIN_STATUTORY_PAYMENT_DEADLINE_DAYS
    )
    chosen_due = new_due_date or (sent_date + timedelta(days=default_term))

    invoice_total = totals(document).payable
    principal = _remaining_principal(invoice_total, settlement)
    prior_charges = settlement.reminder_charges

    max_legal_fee, fee_reason = _fee_eligibility(
        kind=kind,
        sent_date=sent_date,
        days_overdue=days_overdue,
        fee_count=fee_count,
        had_fee_inkassovarsel=had_fee_inkasso,
        last_fee_date=last_fee_date,
    )

    if fee_amount is None:
        chosen_fee = ZERO if kind is ReminderKind.BETALINGSPAMINNELSE else max_legal_fee
    else:
        chosen_fee = _check_money_precision(fee_amount, field_name="purregebyr")

    en = is_english()
    warnings: list[str] = []
    blocking_reason: str | None = None

    # Check statutory constraints in priority order.
    if chosen_due < sent_date:
        msg = (
            "New due date cannot be earlier than the reminder date."
            if (en and not strict)
            else "ny forfallsdato kan ikke være før purredatoen"
        )
        if strict:
            raise InvalidReminderError(msg)
        blocking_reason = blocking_reason or msg

    if (
        kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
        and (chosen_due - sent_date).days < MIN_STATUTORY_PAYMENT_DEADLINE_DAYS
    ):
        msg = (
            (
                "New payment deadline must be at least 14 days from the reminder date "
                "(Debt Collection Act § 9 / Debt Collection Regulation § 1-2)."
            )
            if (en and not strict)
            else (
                "ny betalingsfrist må være minst 14 dager fra purredatoen "
                "(inkassoloven § 9 / inkassoforskriften § 1-2)"
            )
        )
        if strict:
            raise InvalidReminderError(msg)
        blocking_reason = blocking_reason or msg

    if kind is ReminderKind.INKASSOVARSEL and days_overdue < MIN_DAYS_BEFORE_INKASSOVARSEL:
        remaining = MIN_DAYS_BEFORE_INKASSOVARSEL - days_overdue
        if en and not strict:
            day_word = "day" if remaining == 1 else "days"
            msg = (
                "A debt collection notice (inkassovarsel) can be sent earliest 14 days after the "
                f"due date (Debt Collection Act § 9). {remaining} {day_word} remaining."
            )
        else:
            day_word = "dag" if remaining == 1 else "dager"
            msg = (
                "inkassovarsel kan tidligst sendes 14 dager etter forfallsdato "
                f"(inkassoloven § 9). Det gjenstår {remaining} {day_word}"
            )
        if strict:
            raise ReminderNotAllowedError(msg)
        blocking_reason = blocking_reason or msg

    if chosen_fee > ZERO:
        if kind is ReminderKind.BETALINGSPAMINNELSE:
            msg = (
                "A payment reminder cannot carry a reminder fee. Choose overdue notice "
                "(purring) or debt collection notice (inkassovarsel)."
                if (en and not strict)
                else "betalingspåminnelse kan ikke ha purregebyr. Velg purring eller inkassovarsel"
            )
            if strict:
                raise InvalidReminderError(msg)
            blocking_reason = blocking_reason or msg
        elif max_legal_fee == ZERO:
            msg = fee_reason or (
                "A reminder fee is not permitted for this notice."
                if (en and not strict)
                else "purregebyr er ikke tillatt for dette varselet"
            )
            if strict:
                raise ReminderNotAllowedError(msg)
            blocking_reason = blocking_reason or msg
        elif chosen_fee > max_legal_fee:
            sats = inkassosats_on(sent_date)
            msg = (
                (
                    f"The reminder fee ({chosen_fee:.2f} NOK) exceeds the legal maximum of "
                    f"{max_legal_fee:.2f} NOK (1/20 of the {sats:.0f} NOK collection rate "
                    "under Debt Collection Regulation § 1-2)."
                )
                if (en and not strict)
                else (
                    f"purregebyret ({chosen_fee:.2f} kr) overstiger lovlig maksgrense på "
                    f"{max_legal_fee:.2f} kr (1/20 av inkassosatsen på {sats:.0f} kr etter "
                    "inkassoforskriften § 1-2)"
                )
            )
            if strict:
                raise InvalidReminderError(msg)
            blocking_reason = blocking_reason or msg
    elif (
        kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL}
        and fee_amount is None
        and fee_reason is not None
    ):
        warnings.append(fee_reason)

    # Calculate default interest only on remaining unpaid principal, incrementally
    # from the day after due date (or after the previous interest-bearing reminder).
    if include_interest:
        base_date = (
            max(document.due_date, last_interest_date)
            if last_interest_date is not None
            else document.due_date
        )
        interest_from = base_date + timedelta(days=1)
        interest_amount, interest_days, effective_rate, used_fallback = calculate_default_interest(
            principal,
            interest_from=interest_from,
            through=sent_date,
            override_rate=interest_rate_override,
        )
        if used_fallback:
            warnings.append(
                (
                    "The date is outside the published half-yearly statutory default interest "
                    "rates; the latest known statutory rate was used. Verify the rate against "
                    "the Norwegian Ministry of Finance."
                )
                if en
                else (
                    "Datoen ligger utenfor de publiserte halvårssatsene for forsinkelsesrente; "
                    "sist kjente lovbestemte sats er benyttet. Kontroller satsen mot "
                    "Finansdepartementet."
                )
            )
    else:
        interest_amount = ZERO
        interest_days = 0
        effective_rate = ZERO

    total_amount = settlement.outstanding + chosen_fee + interest_amount
    statutory_notice = (
        (INKASSOVARSEL_STATUTORY_TEXT_EN if en else INKASSOVARSEL_STATUTORY_TEXT)
        if kind is ReminderKind.INKASSOVARSEL
        else None
    )

    return ReminderPreview(
        kind=kind,
        sequence_no=len(records) + 1,
        sent_date=sent_date,
        new_due_date=chosen_due,
        days_overdue=days_overdue,
        invoice_total=invoice_total,
        previously_paid=settlement.paid,
        prior_charges=prior_charges,
        principal_amount=principal,
        max_legal_fee=max_legal_fee,
        fee_amount=chosen_fee,
        interest_days=interest_days,
        interest_rate=effective_rate,
        interest_amount=interest_amount,
        total_amount=total_amount,
        will_post_voucher=(chosen_fee > ZERO or interest_amount > ZERO),
        statutory_notice=statutory_notice,
        warnings=tuple(warnings),
        allowed=blocking_reason is None,
        blocking_reason=blocking_reason,
    )


async def _require_active_accounts(
    db: AsyncSession, company: Company, numbers: set[str]
) -> dict[str, Account]:
    """Fetch required chart accounts for ``company`` and verify none are deactivated."""
    rows = await db.scalars(
        select(Account).where(Account.company_id == company.id, Account.account_number.in_(numbers))
    )
    accounts = {acc.account_number: acc for acc in rows}
    missing = numbers - accounts.keys()
    if missing:
        raise ChartIncompleteError(
            f"kontoplanen mangler konto {', '.join(sorted(missing))}, som bilaget skal føres på"
        )
    for number in sorted(numbers):
        if not accounts[number].is_active:
            raise InactiveAccountError(
                f"konto {number} er deaktivert. Aktiver den i kontoplanen før du bokfører"
            )
    return accounts


# --- Public service functions -----------------------------------------------------------


async def list_reminders_and_eligibility(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    today: date | None = None,
) -> tuple[SalesDocument, list[ReminderRecord], ReminderEligibility]:
    """List reminder history and current statutory eligibility for an invoice."""
    document = await get_document(db, company=company, document_pk=document_pk)
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    records = await _load_reminders(db, company=company, document_pk=document.id)
    as_of = today or today_in_norway()
    eligibility = _compute_eligibility(
        document=document, settlement=settlement, records=records, as_of=as_of
    )
    return document, records, eligibility


async def preview_reminder(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    kind: ReminderKind,
    sent_date: date | None = None,
    new_due_date: date | None = None,
    fee_amount: Decimal | None = None,
    include_interest: bool = False,
    interest_rate_override: Decimal | None = None,
    today: date | None = None,
) -> ReminderPreview:
    """Preview reminder figures and statutory compliance without persisting anything."""
    now_date = today or today_in_norway()
    effective_sent = sent_date or now_date
    document = await get_document(db, company=company, document_pk=document_pk)
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    records = await _load_reminders(db, company=company, document_pk=document.id)
    return _evaluate_reminder(
        document=document,
        settlement=settlement,
        records=records,
        kind=kind,
        sent_date=effective_sent,
        new_due_date=new_due_date,
        fee_amount=fee_amount,
        include_interest=include_interest,
        interest_rate_override=interest_rate_override,
        today=now_date,
        strict=False,
    )


async def create_reminder(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    kind: ReminderKind,
    sent_date: date | None = None,
    new_due_date: date | None = None,
    fee_amount: Decimal | None = None,
    include_interest: bool = False,
    interest_rate_override: Decimal | None = None,
    note: str | None = None,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> ReminderRecord:
    """Issue a reminder, archive its PDF, and post a fee/interest voucher if non-zero."""
    now_date = today or today_in_norway()
    effective_sent = sent_date or now_date
    cleaned_note = note.strip() if note else None
    if cleaned_note and len(cleaned_note) > _MAX_NOTE_LENGTH:
        raise InvalidReminderError(f"merknaden kan ikke være lengre enn {_MAX_NOTE_LENGTH} tegn")

    # Lock the invoice row so two concurrent reminder requests cannot collide
    # on sequence_no or bypass the two-fee statutory cap.
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    records = await _load_reminders(db, company=company, document_pk=document.id)

    preview = _evaluate_reminder(
        document=document,
        settlement=settlement,
        records=records,
        kind=kind,
        sent_date=effective_sent,
        new_due_date=new_due_date,
        fee_amount=fee_amount,
        include_interest=include_interest,
        interest_rate_override=interest_rate_override,
        today=now_date,
        strict=True,
    )
    if preview.will_post_voucher and document.currency_code != "NOK":
        raise InvalidReminderError(
            "purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for fakturaer "
            f"i NOK (faktura {document.document_number} er i {document.currency_code})"
        )

    logo = await logo_service.load_logo(storage, company=company)
    pdf_bytes = reminders_pdf.render_reminder(
        document=document,
        kind=preview.kind,
        sequence_no=preview.sequence_no,
        sent_date=preview.sent_date,
        new_due_date=preview.new_due_date,
        invoice_total=preview.invoice_total,
        previously_paid=preview.previously_paid,
        prior_charges=preview.prior_charges,
        principal_amount=preview.principal_amount,
        fee_amount=preview.fee_amount,
        interest_amount=preview.interest_amount,
        interest_rate=preview.interest_rate,
        interest_days=preview.interest_days,
        total_amount=preview.total_amount,
        note=cleaned_note,
        logo=logo,
    )
    filename = reminders_pdf.filename_for_reminder(document, preview.kind, preview.sequence_no)

    transaction: Transaction | None = None
    if preview.will_post_voucher:
        financial_year = await ledger_service.ensure_financial_year(
            db, company, preview.sent_date.year, on=preview.sent_date
        )
        needed_accounts = {RECEIVABLES_ACCOUNT}
        if preview.fee_amount > ZERO:
            await kontoplan.ensure_seeded_account(db, company=company, number=REMINDER_FEE_ACCOUNT)
            needed_accounts.add(REMINDER_FEE_ACCOUNT)
        if preview.interest_amount > ZERO:
            await kontoplan.ensure_seeded_account(
                db, company=company, number=INTEREST_INCOME_ACCOUNT
            )
            needed_accounts.add(INTEREST_INCOME_ACCOUNT)

        accounts = await _require_active_accounts(db, company, needed_accounts)
        journal = await _sales_journal(db, company)
        voucher_no = await _voucher_number(db, journal, financial_year.year)

        kind_label = _KIND_VOUCHER_LABELS[preview.kind]
        doc_no = document.document_number or str(document.id)
        raw_desc = f"{kind_label} nr. {preview.sequence_no} faktura {doc_no}, {document.buyer_name}"
        description = raw_desc[:_DESCRIPTION_LENGTH]
        charge_total = preview.fee_amount + preview.interest_amount

        lines: list[TransactionLine] = [
            TransactionLine(
                record_id="1",
                account=accounts[RECEIVABLES_ACCOUNT],
                party=document.party,
                settles_document_pk=document.id,
                description=description,
                debit=charge_total,
                credit=ZERO,
            )
        ]
        next_record_id = 2
        if preview.fee_amount > ZERO:
            lines.append(
                TransactionLine(
                    record_id=str(next_record_id),
                    account=accounts[REMINDER_FEE_ACCOUNT],
                    description=f"Purregebyr faktura {doc_no}",
                    debit=ZERO,
                    credit=preview.fee_amount,
                )
            )
            next_record_id += 1
        if preview.interest_amount > ZERO:
            lines.append(
                TransactionLine(
                    record_id=str(next_record_id),
                    account=accounts[INTEREST_INCOME_ACCOUNT],
                    description=f"Forsinkelsesrente faktura {doc_no}",
                    debit=ZERO,
                    credit=preview.interest_amount,
                )
            )

        transaction = Transaction(
            journal_id=journal.id,
            transaction_id=voucher_no,
            financial_year=financial_year.year,
            period=preview.sent_date.month,
            transaction_date=preview.sent_date,
            gl_posting_date=preview.sent_date,
            description=description,
            source_document_id=document.document_number,
            voucher_type=REMINDER_VOUCHER_TYPE,
            created_by_user_id=created_by_user_id,
            lines=lines,
        )
        posting.post(transaction)
        db.add(transaction)
        await db.flush()

        # Archive the reminder PDF as primary documentation on the ledger voucher
        # so the voucher is backed in /bilag/ without storing duplicate blobs.
        attachment = await bilag_service.attach_document(
            db,
            storage,
            company=company,
            transaction=transaction,
            content=pdf_bytes,
            filename=filename,
            uploaded_by_user_id=created_by_user_id,
            content_type=PDF_CONTENT_TYPE,
        )
        storage_key = attachment.storage_key
        sha256 = attachment.sha256
    else:
        storage_key = await storage.save(
            content=pdf_bytes, filename=filename, content_type=PDF_CONTENT_TYPE
        )
        sha256 = hashlib.sha256(pdf_bytes).hexdigest()

    reminder = InvoiceReminder(
        company_id=company.id,
        sales_document_id=document.id,
        kind=preview.kind,
        sequence_no=preview.sequence_no,
        sent_date=preview.sent_date,
        new_due_date=preview.new_due_date,
        principal_amount=preview.principal_amount,
        fee_amount=preview.fee_amount,
        interest_amount=preview.interest_amount,
        interest_rate=preview.interest_rate,
        total_amount=preview.total_amount,
        transaction_pk=transaction.id if transaction is not None else None,
        pdf_storage_key=storage_key,
        pdf_sha256=sha256,
        created_by_user_id=created_by_user_id,
    )
    db.add(reminder)
    await db.flush()
    return ReminderRecord(
        reminder=reminder,
        voucher_no=transaction.transaction_id if transaction is not None else None,
        voucher_reversed=False,
    )


async def get_reminder_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    document_pk: int,
    reminder_id: int,
) -> tuple[bytes, str]:
    """Load the archived PDF for one reminder, strictly scoped to company and invoice."""
    document = await get_document(db, company=company, document_pk=document_pk)
    reminder = await db.scalar(
        select(InvoiceReminder).where(
            InvoiceReminder.id == reminder_id,
            InvoiceReminder.company_id == company.id,
            InvoiceReminder.sales_document_id == document.id,
        )
    )
    if reminder is None:
        raise ReminderNotFoundError("finner ikke purringen")
    content = await storage.load(reminder.pdf_storage_key)
    filename = reminders_pdf.filename_for_reminder(document, reminder.kind, reminder.sequence_no)
    return content, filename


# --- Bad-debt write-off (tap på fordring, konto 7830) -----------------------------------


def _group_invoice_gross(
    document: SalesDocument,
) -> list[tuple[str, VatCategory, Decimal, Decimal, Decimal]]:
    """Group an invoice's discount-adjusted VAT buckets matching ``totals(document).subtotals``.

    Uses ``totals(document).subtotals`` so document-level percentage or fixed
    discounts are reflected to the exact øre, preventing ``UnbalancedEntryError``
    when writing off discounted invoices. Returns tuples of
    ``(tax_code, category, rate, orig_net, orig_vat)`` sorted deterministically.
    """
    code_by_bucket: dict[tuple[str, Decimal], str] = {}
    for line in document.lines:
        treatment = category_for(line.tax_code, reverse_charge=document.reverse_charge)
        rate = line.tax_rate if treatment.category is VatCategory.STANDARD else ZERO
        code_by_bucket.setdefault((treatment.category.value, rate), line.tax_code)

    result: list[tuple[str, VatCategory, Decimal, Decimal, Decimal]] = []
    for sub in totals(document).subtotals:
        tax_code = code_by_bucket.get((sub.category.value, sub.rate), "0")
        result.append((tax_code, sub.category, sub.rate, sub.taxable_amount, sub.tax_amount))
    return result


def _subtract_credit_note_groups(
    groups: list[tuple[str, VatCategory, Decimal, Decimal, Decimal]],
    credit_notes: list[SalesDocument],
) -> list[tuple[str, VatCategory, Decimal, Decimal, Decimal]]:
    """Subtract issued credit-note VAT buckets so partially credited invoices
    never reclaim output VAT that was already refunded via a credit note.
    """
    if not credit_notes:
        return groups
    credited: dict[tuple[VatCategory, Decimal], tuple[Decimal, Decimal]] = {}
    for cn in credit_notes:
        for _, cat, rate, cn_net, cn_vat in _group_invoice_gross(cn):
            prev_net, prev_vat = credited.get((cat, rate), (ZERO, ZERO))
            credited[(cat, rate)] = (prev_net + cn_net, prev_vat + cn_vat)

    remaining: list[tuple[str, VatCategory, Decimal, Decimal, Decimal]] = []
    for tax_code, cat, rate, orig_net, orig_vat in groups:
        cn_net, cn_vat = credited.get((cat, rate), (ZERO, ZERO))
        rem_net = max(ZERO, orig_net - cn_net)
        rem_vat = max(ZERO, orig_vat - cn_vat)
        if rem_net + rem_vat > ZERO:
            remaining.append((tax_code, cat, rate, rem_net, rem_vat))
    return remaining


async def write_off_invoice(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    written_off_on: date | None = None,
    reclaim_vat: bool = True,
    reason: str | None = None,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> WriteOffResult:
    """Write off the remaining open receivable on an issued invoice (tap på fordring).

    Posts an immutable balanced voucher in ``SALG`` (``voucher_type = 'tap_pa_fordring'``):
    - Credits ``1500 Kundefordringer`` for the full open receivable (with ``party`` and
      ``settles_document_pk`` so the invoice moves to ``tapsfort`` and drops out of open
      kundespesifikasjon items).
    - Debits ``7830 Tap på fordringer`` for the net loss.
    - When ``reclaim_vat=True`` and the company is VAT-registered on ``written_off_on``,
      reclaims proportional output VAT on ``2710 Inngående mva`` and marks each
      standard-rated ``7830`` basis line with ``vat_specification = 'tapPåKrav'`` and
      deduction code 1/11/12/13 (mval § 4-7) so the MVA-melding picks it up directly
      without a separate adjustment on ``/mva-justeringer/``.
    - Reminder fees and default interest never carried VAT and are always booked
      in full to ``7830`` without a tax code.
    """
    now_date = today or today_in_norway()
    effective_date = written_off_on or now_date
    cleaned_reason = reason.strip() if reason else None
    if cleaned_reason and len(cleaned_reason) > _MAX_REASON_LENGTH:
        raise InvalidWriteOffError(
            f"begrunnelsen kan ikke være lengre enn {_MAX_REASON_LENGTH} tegn"
        )

    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    if document.is_credit_note:
        raise InvoiceNotWritableOffError("en kreditnota kan ikke tapsføres")
    if not document.is_issued:
        raise InvoiceNotWritableOffError(
            "fakturaen er et utkast og har ingen bokført kundefordring å tapsføre"
        )
    if effective_date > now_date:
        raise InvalidWriteOffError(
            f"datoen {effective_date:%d.%m.%Y} er fram i tid. Velg dagens dato eller tidligere"
        )
    if document.issue_date is not None and effective_date < document.issue_date:
        raise InvalidWriteOffError(
            f"tapsføringsdatoen ({effective_date:%d.%m.%Y}) kan ikke være før "
            f"fakturadatoen ({document.issue_date:%d.%m.%Y})"
        )

    if document.currency_code != "NOK":
        raise InvoiceNotWritableOffError(
            f"automatisk tapsføring støttes foreløpig bare for fakturaer i NOK "
            f"(faktura {document.document_number} er i {document.currency_code})"
        )
    settlement = await payment_service.settlement_of(db, company=company, document=document)
    assert settlement is not None  # noqa: S101 - issued faktura always has a settlement
    if settlement.state is PaymentState.KREDITERT:
        raise InvoiceNotWritableOffError(
            f"faktura {document.document_number} er kreditert og kan ikke tapsføres"
        )
    if settlement.state is PaymentState.TAPSFORT:
        raise InvoiceNotWritableOffError(f"faktura {document.document_number} er allerede tapsført")
    if settlement.state is PaymentState.BETALT or settlement.outstanding <= ZERO:
        raise InvoiceNotWritableOffError(
            f"faktura {document.document_number} er allerede betalt og har intet utestående beløp"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, effective_date.year, on=effective_date
    )
    await kontoplan.ensure_seeded_account(db, company=company, number=BAD_DEBT_ACCOUNT)

    invoice_total = totals(document).payable
    outstanding = settlement.outstanding
    principal_loss = _remaining_principal(invoice_total, settlement)
    charges_loss = outstanding - principal_loss

    should_reclaim_vat = reclaim_vat and registered_on(company, effective_date)

    # Allocate principal_loss across the invoice's uncredited VAT groups. When
    # the entire uncredited principal is unpaid, use exact remaining net and VAT
    # to avoid rounding drift; when partially paid, allocate proportionally.
    from sqlalchemy.orm import selectinload

    from myntos.domain.faktura.models import DocumentType, InvoiceStatus

    issued_credit_notes = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.credits_document_pk == document.id,
                SalesDocument.document_type == DocumentType.KREDITNOTA,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
            )
        )
    )
    groups = _subtract_credit_note_groups(_group_invoice_gross(document), issued_credit_notes)
    uncredited_total = sum((net + vat for _, _, _, net, vat in groups), start=ZERO)
    vat_entries: list[WriteOffVatLine] = []
    non_vat_loss = charges_loss

    if principal_loss > ZERO and groups and uncredited_total > ZERO:
        exact_full_invoice = principal_loss == uncredited_total
        allocated_gross_total = ZERO
        group_allocations: list[tuple[str, VatCategory, Decimal, Decimal, Decimal, Decimal]] = []
        for idx, (tax_code, category, rate, orig_net, orig_vat) in enumerate(groups):
            orig_gross = orig_net + orig_vat
            if exact_full_invoice:
                share_gross = orig_gross
            elif idx == len(groups) - 1:
                share_gross = max(ZERO, principal_loss - allocated_gross_total)
            else:
                remaining_to_allocate = max(ZERO, principal_loss - allocated_gross_total)
                share_gross = min(
                    remaining_to_allocate,
                    quantize_money(principal_loss * orig_gross / uncredited_total),
                )
            allocated_gross_total += share_gross
            group_allocations.append((tax_code, category, rate, orig_net, orig_vat, share_gross))

        for tax_code, category, rate, orig_net, orig_vat, share_gross in group_allocations:
            if share_gross <= ZERO:
                continue
            input_code = _OUTPUT_TO_INPUT_VAT_CODE.get(tax_code)
            if (
                should_reclaim_vat
                and category is VatCategory.STANDARD
                and input_code is not None
                and rate > ZERO
            ):
                if exact_full_invoice:
                    net_part, vat_part = orig_net, orig_vat
                else:
                    net_part, vat_part = posting.split_gross(share_gross, rate)
                if vat_part > ZERO:
                    vat_entries.append(
                        WriteOffVatLine(
                            input_tax_code=input_code,
                            rate=rate,
                            net_amount=net_part,
                            vat_amount=vat_part,
                        )
                    )
                else:
                    non_vat_loss += share_gross
            else:
                non_vat_loss += share_gross
    elif principal_loss > ZERO:
        non_vat_loss += principal_loss

    total_vat_reclaimed = sum((entry.vat_amount for entry in vat_entries), start=ZERO)
    total_net_loss = sum((entry.net_amount for entry in vat_entries), start=ZERO) + non_vat_loss

    needed_accounts = {RECEIVABLES_ACCOUNT, BAD_DEBT_ACCOUNT}
    if total_vat_reclaimed > ZERO:
        needed_accounts.add(INPUT_VAT_ACCOUNT)
    accounts = await _require_active_accounts(db, company, needed_accounts)

    doc_no = document.document_number or str(document.id)
    base_desc = f"Tap på fordring, faktura {doc_no}, {document.buyer_name}"
    if cleaned_reason:
        description = f"{base_desc} ({cleaned_reason})"[:_DESCRIPTION_LENGTH]
    else:
        description = base_desc[:_DESCRIPTION_LENGTH]

    lines: list[TransactionLine] = []
    record_idx = 1

    for entry in vat_entries:
        input_tax = await ledger_service._resolve_tax_code(db, company, entry.input_tax_code)
        loss_line = TransactionLine(
            record_id=str(record_idx),
            account=accounts[BAD_DEBT_ACCOUNT],
            description=description,
            debit=entry.net_amount,
            credit=ZERO,
        )
        posting.set_tax_information(
            loss_line,
            tax_code=input_tax,
            rate=entry.rate,
            basis=entry.net_amount,
            amount=entry.vat_amount,
        )
        loss_line.vat_specification = Spesifikasjon.TAP_PAA_KRAV.value
        lines.append(loss_line)
        record_idx += 1

    if non_vat_loss > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(record_idx),
                account=accounts[BAD_DEBT_ACCOUNT],
                description=description,
                debit=non_vat_loss,
                credit=ZERO,
            )
        )
        record_idx += 1

    if total_vat_reclaimed > ZERO:
        lines.append(
            TransactionLine(
                record_id=str(record_idx),
                account=accounts[INPUT_VAT_ACCOUNT],
                description=f"Tilbakeføring mva tap på krav, faktura {doc_no}",
                debit=total_vat_reclaimed,
                credit=ZERO,
            )
        )
        record_idx += 1

    lines.append(
        TransactionLine(
            record_id=str(record_idx),
            account=accounts[RECEIVABLES_ACCOUNT],
            party=document.party,
            settles_document_pk=document.id,
            description=description,
            debit=ZERO,
            credit=outstanding,
        )
    )

    journal = await _sales_journal(db, company)
    voucher_no = await _voucher_number(db, journal, financial_year.year)
    transaction = Transaction(
        journal_id=journal.id,
        transaction_id=voucher_no,
        financial_year=financial_year.year,
        period=effective_date.month,
        transaction_date=effective_date,
        gl_posting_date=effective_date,
        description=description,
        source_document_id=document.document_number,
        voucher_type=BAD_DEBT_VOUCHER_TYPE,
        created_by_user_id=created_by_user_id,
        lines=lines,
    )
    posting.post(transaction)
    db.add(transaction)
    await db.flush()

    if cleaned_reason:
        db.add(
            VoucherExplanation(
                company_id=company.id,
                transaction_pk=transaction.id,
                text=cleaned_reason,
            )
        )
        await db.flush()

    return WriteOffResult(
        document=document,
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        written_off_on=effective_date,
        gross_written_off=outstanding,
        net_loss=total_net_loss,
        vat_reclaimed=total_vat_reclaimed,
        vat_lines=tuple(vat_entries),
        payment_state=PaymentState.TAPSFORT,
    )

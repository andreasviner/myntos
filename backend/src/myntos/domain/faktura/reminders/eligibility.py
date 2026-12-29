"""Reminder history loading, statutory eligibility checks, and preview evaluation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.i18n import is_english
from myntos.domain.faktura.errors import InvalidReminderError, ReminderNotAllowedError
from myntos.domain.faktura.models import InvoiceReminder, ReminderKind, SalesDocument
from myntos.domain.faktura.payments import PaymentState, Settlement
from myntos.domain.faktura.reminders_pdf import (
    INKASSOVARSEL_STATUTORY_TEXT,
    INKASSOVARSEL_STATUTORY_TEXT_EN,
)
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT, _RATE_EXPONENT
from myntos.domain.faktura.totals import totals
from myntos.domain.ledger.errors import ChartIncompleteError, InactiveAccountError
from myntos.domain.ledger.models import Account, Company, Journal, Transaction
from myntos.domain.ledger.posting import ZERO

from .rates import (
    DEFAULT_INFORMAL_PAYMENT_DEADLINE_DAYS,
    MAX_FEE_BEARING_NOTICES,
    MIN_DAYS_BEFORE_FEE,
    MIN_DAYS_BEFORE_INKASSOVARSEL,
    MIN_STATUTORY_PAYMENT_DEADLINE_DAYS,
    ReminderEligibility,
    ReminderPreview,
    ReminderRecord,
    calculate_default_interest,
    inkassosats_on,
    inkassosats_status_on,
    max_purregebyr_on,
    statutory_interest_rate_on,
)


def _check_money_precision(value: Decimal, *, field_name: str) -> Decimal:
    if not value.is_finite():
        raise InvalidReminderError(f"{field_name} kan ikke ha brøkdeler av et øre")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidReminderError(f"{field_name} kan ikke ha brøkdeler av et øre")
    if value < ZERO:
        raise InvalidReminderError(f"{field_name} kan ikke være negativt")
    if value > _MAX_MONEY_AMOUNT:
        raise InvalidReminderError(f"{field_name} er for høyt")
    return value.quantize(Decimal("0.01"))


def _remaining_principal(invoice_total: Decimal, settlement: Settlement) -> Decimal:
    """Unpaid portion of the original invoice principal (never includes fees/interest)."""
    unpaid_invoice = max(ZERO, invoice_total - settlement.credited - settlement.paid)
    return max(ZERO, min(settlement.outstanding, unpaid_invoice))


async def _load_reminders_batch(
    db: AsyncSession, *, company: Company, document_pks: Sequence[int]
) -> dict[int, list[ReminderRecord]]:
    """Batch-load reminders and voucher reversal info for many invoices in O(1) queries."""
    ids = list(dict.fromkeys(document_pks))
    grouped: dict[int, list[ReminderRecord]] = {doc_pk: [] for doc_pk in ids}
    if not ids:
        return grouped

    rows = list(
        await db.scalars(
            select(InvoiceReminder)
            .where(
                InvoiceReminder.company_id == company.id,
                InvoiceReminder.sales_document_id.in_(ids),
            )
            .order_by(
                InvoiceReminder.sales_document_id,
                InvoiceReminder.sequence_no,
                InvoiceReminder.id,
            )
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

    for item in rows:
        grouped.setdefault(item.sales_document_id, []).append(
            ReminderRecord(
                reminder=item,
                voucher_no=(
                    voucher_nos.get(item.transaction_pk)
                    if item.transaction_pk is not None
                    else None
                ),
                voucher_reversed=(
                    item.transaction_pk in reversed_pks
                    if item.transaction_pk is not None
                    else False
                ),
            )
        )
    return grouped


async def _load_reminders(
    db: AsyncSession, *, company: Company, document_pk: int
) -> list[ReminderRecord]:
    """All reminders issued on one invoice, oldest first, with reversal info."""
    return (await _load_reminders_batch(db, company=company, document_pks=[document_pk])).get(
        document_pk, []
    )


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
    sats, sats_provisional = inkassosats_status_on(as_of)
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
            inkassosats_is_provisional=sats_provisional,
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
            inkassosats_is_provisional=sats_provisional,
        )

    is_nok = (document.currency_code or "NOK").upper() == "NOK"
    principal = _remaining_principal(invoice_total, settlement)
    open_invoice = settlement.state in {PaymentState.UBETALT, PaymentState.DELVIS_BETALT}
    can_write_off = (
        open_invoice and settlement.outstanding > ZERO and settlement.written_off <= ZERO and is_nok
    )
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
            inkassosats_is_provisional=sats_provisional,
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
            inkassosats_is_provisional=sats_provisional,
        )

    if is_nok:
        max_fee, fee_reason = _fee_eligibility(
            kind=ReminderKind.PURRING,
            sent_date=as_of,
            days_overdue=days_overdue,
            fee_count=fee_count,
            had_fee_inkassovarsel=had_fee_inkasso,
            last_fee_date=last_fee_date,
        )
    else:
        max_fee = ZERO
        fee_reason = (
            "Reminder fees and late payment interest with bookkeeping are currently only "
            "supported for NOK invoices."
            if en
            else (
                "Purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for "
                "fakturaer i NOK."
            )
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

    if is_nok:
        interest_base_date = max(due_date, last_interest_date) if last_interest_date else due_date
        interest_from = interest_base_date + timedelta(days=1)
        suggested_interest, interest_days, eff_rate, _ = calculate_default_interest(
            principal, interest_from=interest_from, through=as_of
        )
    else:
        suggested_interest = ZERO
        interest_days = 0
        eff_rate = stat_rate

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
        inkassosats_is_provisional=sats_provisional,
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
    if settlement.state is PaymentState.TAPSFORT or settlement.written_off > ZERO:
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

    if interest_rate_override is not None:
        if (
            not interest_rate_override.is_finite()
            or interest_rate_override < ZERO
            or interest_rate_override > Decimal("1")
        ):
            raise InvalidReminderError("forsinkelsesrenten må være mellom 0 % og 100 %")
        rate_exp = interest_rate_override.as_tuple().exponent
        if not isinstance(rate_exp, int) or rate_exp < _RATE_EXPONENT:
            raise InvalidReminderError("forsinkelsesrenten kan ha maksimalt 6 desimaler")

    default_term = (
        DEFAULT_INFORMAL_PAYMENT_DEADLINE_DAYS
        if kind is ReminderKind.BETALINGSPAMINNELSE
        else MIN_STATUTORY_PAYMENT_DEADLINE_DAYS
    )
    chosen_due = new_due_date or (sent_date + timedelta(days=default_term))

    invoice_total = totals(document).payable
    principal = _remaining_principal(invoice_total, settlement)
    prior_charges = settlement.reminder_charges
    is_nok = (document.currency_code or "NOK").upper() == "NOK"
    en = is_english()

    if is_nok:
        max_legal_fee, fee_reason = _fee_eligibility(
            kind=kind,
            sent_date=sent_date,
            days_overdue=days_overdue,
            fee_count=fee_count,
            had_fee_inkassovarsel=had_fee_inkasso,
            last_fee_date=last_fee_date,
        )
    else:
        max_legal_fee = ZERO
        fee_reason = (
            "Reminder fees and late payment interest with bookkeeping are currently only "
            "supported for NOK invoices."
            if en
            else (
                "Purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for "
                "fakturaer i NOK."
            )
        )

    if fee_amount is None:
        chosen_fee = ZERO if kind is ReminderKind.BETALINGSPAMINNELSE else max_legal_fee
    else:
        chosen_fee = _check_money_precision(fee_amount, field_name="purregebyr")

    warnings: list[str] = []
    blocking_reason: str | None = None
    sats_on_sent, sats_provisional = inkassosats_status_on(sent_date)
    if (
        is_nok
        and sats_provisional
        and (kind in {ReminderKind.PURRING, ReminderKind.INKASSOVARSEL} or chosen_fee > ZERO)
    ):
        provisional_cap = max_purregebyr_on(sent_date)
        warnings.append(
            (
                f"The statutory debt-collection rate (inkassosats) for {sent_date.year} has not "
                f"yet been enacted; the 2026 rate ({sats_on_sent:.0f} NOK, max reminder fee "
                f"{provisional_cap:.2f} NOK) is used provisionally. Verify the current statutory "
                "rate before charging a fee."
            )
            if en
            else (
                f"Inkassosatsen for {sent_date.year} er foreløpig ikke fastsatt; satsen for 2026 "
                f"({sats_on_sent:.0f} kr, maks purregebyr {provisional_cap:.2f} kr) brukes "
                "midlertidig. Kontroller gjeldende sats før du sender purring med gebyr."
            )
        )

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
        elif not is_nok:
            msg = (
                (
                    "Reminder fees and late payment interest with bookkeeping are currently only "
                    f"supported for NOK invoices (invoice {document.document_number} is in "
                    f"{document.currency_code})."
                )
                if (en and not strict)
                else (
                    "purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for "
                    f"fakturaer i NOK (faktura {document.document_number} er i "
                    f"{document.currency_code})"
                )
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

    if not is_nok and interest_amount > ZERO:
        msg = (
            (
                "Reminder fees and late payment interest with bookkeeping are currently only "
                f"supported for NOK invoices (invoice {document.document_number} is in "
                f"{document.currency_code})."
            )
            if (en and not strict)
            else (
                "purregebyr og forsinkelsesrente med bokføring støttes foreløpig bare for "
                f"fakturaer i NOK (faktura {document.document_number} er i "
                f"{document.currency_code})"
            )
        )
        if strict:
            raise InvalidReminderError(msg)
        blocking_reason = blocking_reason or msg

    total_amount = settlement.outstanding + chosen_fee + interest_amount
    statutory_notice = (
        (INKASSOVARSEL_STATUTORY_TEXT_EN if en else INKASSOVARSEL_STATUTORY_TEXT)
        if kind is ReminderKind.INKASSOVARSEL
        else None
    )

    return ReminderPreview(
        kind=kind,
        sequence_no=max((r.reminder.sequence_no for r in records), default=0) + 1,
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
        inkassosats_is_provisional=sats_provisional,
        previously_credited=settlement.credited,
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

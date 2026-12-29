"""Guided forskuddsskatt and skatteoppgjør booking (Tier 3 #41).

Two VAT-free, øre-exact, immutable voucher builders posting into the ``BILAG``
journal after checking financial year and monthly period locks via
:func:`myntos.domain.ledger.service.ensure_financial_year`:

1. **Forskuddsskatt** (:func:`preview_forskuddsskatt`, :func:`book_forskuddsskatt`):
   - **AS** (and other corporate entities): ``Dr 2540 Forskuddsskatt / Cr 1920 Bankinnskudd``
     (``voucher_type = "forskuddsskatt"``).
   - **ENK**: ``Dr 2060 Privatkonto / Cr 1920 Bankinnskudd`` with an explicit
     Norwegian explanation that personal advance tax is private for a sole
     proprietor, never a business expense.

2. **Skatteoppgjør** (:func:`preview_skatteoppgjor`, :func:`book_skatteoppgjor`):
   - Computes exact :class:`~decimal.Decimal` adjustments across ``2500`` (prior
     provision), ``2540`` (advance tax), ``8300`` (prior-year tax expense
     correction), ``8050``/``8150`` (rentegodtgjørelse / rentetillegg, flagged as
     non-taxable / non-deductible permanent differences), and ``2500``/``1920``
     (net restskatt payable or refund), guaranteeing ``sum(debit) == sum(credit)``
     down to 1 øre.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.arsoppgjor.closing import normalised_form as _normalised_form
from myntos.domain.avstemming._skatt_booking_db import (
    _duplicate_forskuddsskatt_message,
    _duplicate_skatteoppgjor_message,
    _ensure_active_accounts,
    _find_standing_tax_voucher,
    _forskuddsskatt_source_document_id,
    _lock_and_prepare_tax_posting,
    _post_tax_voucher,
    _skatteoppgjor_source_document_id,
    _tax_journal,
)
from myntos.domain.avstemming.errors import InvalidTaxBookingError
from myntos.domain.ledger import period_locks
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_ACCOUNT,
    ADVANCE_TAX_VOUCHER_TYPE,
    BANK_ACCOUNT,
    INTEREST_EXPENSE_ACCOUNT,
    INTEREST_INCOME_ACCOUNT,
    KNOWN_ACCOUNTS,
    PRIVATE_ACCOUNT,
    TAX_EXPENSE_ACCOUNT,
    TAX_JOURNAL_ID,
    TAX_PAYABLE_ACCOUNT,
    TAX_SETTLEMENT_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO

__all__ = [
    "ForskuddsskattBooking",
    "ForskuddsskattPlan",
    "PlannedTaxLine",
    "SettlementDirection",
    "SkatteoppgjorBooking",
    "SkatteoppgjorPlan",
    "TaxBalancesSnapshot",
    "_ensure_active_accounts",
    "_find_standing_tax_voucher",
    "_normalised_form",
    "_tax_journal",
    "book_forskuddsskatt",
    "book_skatteoppgjor",
    "format_nok",
    "preview_forskuddsskatt",
    "preview_skatteoppgjor",
    "read_tax_balances",
]

SettlementDirection = Literal["restskatt", "tilgode", "oppgjort"]


@dataclass(frozen=True)
class PlannedTaxLine:
    """One balanced debit or credit line in a guided tax voucher."""

    account_number: str
    account_description: str
    description: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO


@dataclass(frozen=True)
class TaxBalancesSnapshot:
    """Current ledger balances on 2500 and 2540 up to a given date."""

    as_of: date
    #: Credit minus debit on 2500 Betalbar skatt, ikke fastsatt (positive = payable).
    account_2500_provision: Decimal
    #: Debit minus credit on 2540 Forskuddsskatt (positive = advance tax paid).
    account_2540_advance_tax: Decimal

    @property
    def net_payable(self) -> Decimal:
        return self.account_2500_provision - self.account_2540_advance_tax


@dataclass(frozen=True)
class ForskuddsskattPlan:
    """Preview (or booked state) of a forskuddsskatt payment voucher."""

    income_year: int
    payment_date: date
    amount: Decimal
    term: int | None
    organisation_form: str | None
    is_enk: bool
    description: str
    explanation: str
    lines: tuple[PlannedTaxLine, ...]
    total_debit: Decimal
    total_credit: Decimal
    postable: bool
    blocking_reason: str | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ForskuddsskattBooking:
    """Result of previewing or booking forskuddsskatt."""

    plan: ForskuddsskattPlan
    preview_only: bool
    voucher_id: int | None = None
    voucher_no: str | None = None
    journal_id: str = TAX_JOURNAL_ID
    voucher_type: str = ADVANCE_TAX_VOUCHER_TYPE


@dataclass(frozen=True)
class SkatteoppgjorPlan:
    """Preview (or booked state) of a skatteoppgjør voucher."""

    income_year: int
    settlement_date: date
    organisation_form: str | None
    is_enk: bool
    assessed_tax: Decimal
    advance_tax_paid: Decimal
    provision_booked: Decimal
    tax_correction: Decimal
    interest_amount: Decimal
    net_payable: Decimal
    settlement_direction: SettlementDirection
    book_bank_settlement: bool
    description: str
    lines: tuple[PlannedTaxLine, ...]
    total_debit: Decimal
    total_credit: Decimal
    postable: bool
    blocking_reason: str | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SkatteoppgjorBooking:
    """Result of previewing or booking skatteoppgjør."""

    plan: SkatteoppgjorPlan
    preview_only: bool
    voucher_id: int | None = None
    voucher_no: str | None = None
    journal_id: str = TAX_JOURNAL_ID
    voucher_type: str = TAX_SETTLEMENT_VOUCHER_TYPE


_MAX_TAX_BOOKING_AMOUNT = Decimal("999999999999.99")
_CTRL_SINGLE_RE = re.compile(r"[\x00-\x1f\x7f]")


def _reject_control_chars(value: str | None) -> None:
    if value is not None and _CTRL_SINGLE_RE.search(value):
        raise InvalidTaxBookingError("feltet inneholder ugyldige tegn")


def _check_ore(value: Decimal, field_label: str, *, allow_negative: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidTaxBookingError(f"{field_label} må være et gyldig beløp")
    if abs(value) > _MAX_TAX_BOOKING_AMOUNT:
        raise InvalidTaxBookingError(f"{field_label} er for stort")
    try:
        quantized = value.quantize(ORE)
    except InvalidOperation:
        raise InvalidTaxBookingError(f"{field_label} er for stort") from None
    if value != quantized:
        raise InvalidTaxBookingError(f"{field_label} kan ikke ha brøkdeler av et øre")
    if not allow_negative and quantized < ZERO:
        raise InvalidTaxBookingError(f"{field_label} kan ikke være negativt")
    return quantized


def format_nok(amount: Decimal) -> str:
    sign = "-" if amount < ZERO else ""
    whole, _, cents = f"{abs(amount):,.2f}".partition(".")
    return f"{sign}{whole.replace(',', ' ')},{cents} kr"


async def read_tax_balances(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date,
) -> TaxBalancesSnapshot:
    """Read cumulative posted balances on 2500 and 2540 up to ``as_of``."""
    rows = (
        await db.execute(
            select(
                Account.account_number,
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= as_of,
                Account.account_number.in_((TAX_PAYABLE_ACCOUNT, ADVANCE_TAX_ACCOUNT)),
            )
            .group_by(Account.account_number)
        )
    ).all()

    by_acc: dict[str, tuple[Decimal, Decimal]] = {
        str(num): (Decimal(str(dr)).quantize(ORE), Decimal(str(cr)).quantize(ORE))
        for num, dr, cr in rows
    }
    dr_2500, cr_2500 = by_acc.get(TAX_PAYABLE_ACCOUNT, (ZERO, ZERO))
    dr_2540, cr_2540 = by_acc.get(ADVANCE_TAX_ACCOUNT, (ZERO, ZERO))
    return TaxBalancesSnapshot(
        as_of=as_of,
        account_2500_provision=(cr_2500 - dr_2500).quantize(ORE),
        account_2540_advance_tax=(dr_2540 - cr_2540).quantize(ORE),
    )


async def _account_labels(db: AsyncSession, company: Company) -> dict[str, str]:
    """Known account descriptions from this company's chart, falling back to seeds."""
    labels = {num: seed.description for num, seed in KNOWN_ACCOUNTS.items()}
    for account in await db.scalars(select(Account).where(Account.company_id == company.id)):
        labels[account.account_number] = account.description
    return labels


async def _date_blocking_reason(db: AsyncSession, company: Company, on: date) -> str | None:
    """Check closed year, period lock, earliest year, and wound-up date without mutating DB."""
    if company.wound_up_on is not None and (
        on.year > company.wound_up_on.year or on > company.wound_up_on
    ):
        return (
            f"Selskapet er oppløst og regnskapet sluttet {company.wound_up_on:%d.%m.%Y}; "
            "det går ikke an å føre etter det."
        )
    years = {
        row.year: row
        for row in await db.scalars(
            select(FinancialYear).where(FinancialYear.company_id == company.id)
        )
    }
    found = years.get(on.year)
    if found is not None and found.closed_at is not None:
        return f"Regnskapsåret {on.year} er avsluttet og tar ikke imot nye bilag."
    if years and on.year < min(years):
        return (
            f"Selskapets første regnskapsår i Myntos er {min(years)}; "
            f"det går ikke an å føre på {on.year}."
        )
    if await period_locks.is_period_locked(db, company=company, year=on.year, month=on.month):
        return (
            f"Perioden {on.year:04d}-{on.month:02d} er låst under Periodelås. "
            "Lås opp måneden eller velg en åpen dato."
        )
    return None


def _validate_forskuddsskatt_inputs(
    *, income_year: int, amount: Decimal, term: int | None
) -> Decimal:
    if not 2000 <= income_year <= 2100:
        raise InvalidTaxBookingError("inntektsåret må være mellom 2000 og 2100")
    checked_amount = _check_ore(amount, "Beløpet")
    if checked_amount <= ZERO:
        raise InvalidTaxBookingError("beløpet for forskuddsskatt må være større enn 0")
    if term is not None and not 1 <= term <= 4:
        raise InvalidTaxBookingError("termin for forskuddsskatt må være mellom 1 og 4")
    return checked_amount


# --- 1. Forskuddsskatt ------------------------------------------------------------


async def preview_forskuddsskatt(
    db: AsyncSession,
    *,
    company: Company,
    income_year: int,
    payment_date: date,
    amount: Decimal,
    term: int | None = None,
    description: str | None = None,
) -> ForskuddsskattPlan:
    """Plan a forskuddsskatt voucher without writing anything to the ledger."""
    checked_amount = _validate_forskuddsskatt_inputs(
        income_year=income_year, amount=amount, term=term
    )
    _reject_control_chars(description)

    form = _normalised_form(company)
    is_enk = form == "ENK"
    labels = await _account_labels(db, company)

    term_suffix = f" ({term}. termin)" if term is not None else ""
    default_desc = (
        f"Privat forskuddsskatt {income_year}{term_suffix}"
        if is_enk
        else f"Forskuddsskatt {income_year}{term_suffix}"
    )
    voucher_desc = (description or "").strip()[:255] or default_desc

    notes: list[str] = []
    if is_enk:
        debit_account = PRIVATE_ACCOUNT
        explanation = (
            "For enkeltpersonforetak (ENK) er forskuddsskatt innehaverens personlige skatt, "
            "aldri en fradragsberettiget kostnad i virksomheten. Når den betales fra "
            "bedriftens bankkonto, føres den som privatuttak (Debet 2060 Privatkonto / "
            "Kredit 1920 Bankinnskudd)."
        )
        notes.append("ENK betaler ikke selskapsskatt; føringen påvirker ikke resultatet.")
    else:
        debit_account = ADVANCE_TAX_ACCOUNT
        explanation = (
            "Forskuddsskatt for aksjeselskap føres i balansen mot konto 2540 Forskuddsskatt "
            "(Debet 2540 / Kredit 1920 Bankinnskudd) uten mva, og avregnes mot fastsatt skatt "
            "når skatteoppgjøret kommer."
        )
        if form is None:
            notes.append(
                "Selskapet har ingen registrert organisasjonsform i Myntos og føres som "
                "aksjeselskap (konto 2540). Oppdater organisasjonsform under Selskapet hvis "
                "dette er et ENK."
            )

    lines = (
        PlannedTaxLine(
            account_number=debit_account,
            account_description=labels.get(debit_account, debit_account),
            description=voucher_desc,
            debit=checked_amount,
            credit=ZERO,
        ),
        PlannedTaxLine(
            account_number=BANK_ACCOUNT,
            account_description=labels.get(BANK_ACCOUNT, "Bankinnskudd"),
            description=voucher_desc,
            debit=ZERO,
            credit=checked_amount,
        ),
    )

    blocking_reason = await _date_blocking_reason(db, company, payment_date)
    if blocking_reason is None:
        source_doc_id = _forskuddsskatt_source_document_id(
            income_year=income_year,
            payment_date=payment_date,
            amount=checked_amount,
            term=term,
        )
        existing = await _find_standing_tax_voucher(
            db,
            company=company,
            voucher_type=ADVANCE_TAX_VOUCHER_TYPE,
            source_document_id=source_doc_id,
        )
        if existing is not None:
            blocking_reason = _duplicate_forskuddsskatt_message(
                income_year=income_year, term=term, voucher_no=existing.transaction_id
            )
    return ForskuddsskattPlan(
        income_year=income_year,
        payment_date=payment_date,
        amount=checked_amount,
        term=term,
        organisation_form=form,
        is_enk=is_enk,
        description=voucher_desc,
        explanation=explanation,
        lines=lines,
        total_debit=checked_amount,
        total_credit=checked_amount,
        postable=blocking_reason is None,
        blocking_reason=blocking_reason,
        notes=tuple(notes),
    )


async def book_forskuddsskatt(
    db: AsyncSession,
    *,
    company: Company,
    income_year: int,
    payment_date: date,
    amount: Decimal,
    term: int | None = None,
    description: str | None = None,
    preview_only: bool = False,
    created_by_user_id: int | None = None,
) -> ForskuddsskattBooking:
    """Preview or post an immutable VAT-free forskuddsskatt voucher in ``BILAG``."""
    if preview_only:
        plan = await preview_forskuddsskatt(
            db,
            company=company,
            income_year=income_year,
            payment_date=payment_date,
            amount=amount,
            term=term,
            description=description,
        )
        return ForskuddsskattBooking(plan=plan, preview_only=True)

    checked_amount = _validate_forskuddsskatt_inputs(
        income_year=income_year, amount=amount, term=term
    )
    _reject_control_chars(description)
    company, year, journal = await _lock_and_prepare_tax_posting(
        db, company=company, posting_date=payment_date
    )
    source_doc_id = _forskuddsskatt_source_document_id(
        income_year=income_year,
        payment_date=payment_date,
        amount=checked_amount,
        term=term,
    )
    existing = await _find_standing_tax_voucher(
        db,
        company=company,
        voucher_type=ADVANCE_TAX_VOUCHER_TYPE,
        source_document_id=source_doc_id,
    )
    if existing is not None:
        raise InvalidTaxBookingError(
            _duplicate_forskuddsskatt_message(
                income_year=income_year, term=term, voucher_no=existing.transaction_id
            )
        )

    plan = await preview_forskuddsskatt(
        db,
        company=company,
        income_year=income_year,
        payment_date=payment_date,
        amount=checked_amount,
        term=term,
        description=description,
    )
    if not plan.postable:
        raise InvalidTaxBookingError(
            plan.blocking_reason or "forskuddsskatten kan ikke bokføres med oppgitte beløp"
        )
    transaction = await _post_tax_voucher(
        db,
        company=company,
        journal=journal,
        year=year,
        posting_date=payment_date,
        description=plan.description,
        voucher_type=ADVANCE_TAX_VOUCHER_TYPE,
        source_document_id=source_doc_id,
        lines=plan.lines,
        created_by_user_id=created_by_user_id,
    )
    return ForskuddsskattBooking(
        plan=plan,
        preview_only=False,
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        journal_id=journal.journal_id,
        voucher_type=ADVANCE_TAX_VOUCHER_TYPE,
    )


# --- 2. Skatteoppgjør -------------------------------------------------------------


def _direction_for(net_payable: Decimal) -> SettlementDirection:
    if net_payable > ZERO:
        return "restskatt"
    if net_payable < ZERO:
        return "tilgode"
    return "oppgjort"


async def preview_skatteoppgjor(
    db: AsyncSession,
    *,
    company: Company,
    income_year: int,
    settlement_date: date,
    assessed_tax: Decimal,
    advance_tax_paid: Decimal | None = None,
    provision_booked: Decimal | None = None,
    interest_amount: Decimal = ZERO,
    settlement_direction: SettlementDirection | None = None,
    book_bank_settlement: bool = False,
    description: str | None = None,
) -> SkatteoppgjorPlan:
    """Compute exact Debit/Credit lines for a skatteoppgjør without mutating DB."""
    if not 2000 <= income_year <= 2100:
        raise InvalidTaxBookingError("inntektsåret må være mellom 2000 og 2100")
    _reject_control_chars(description)

    assessed = _check_ore(assessed_tax, "Fastsatt skatt")
    interest = _check_ore(interest_amount, "Renter", allow_negative=True)

    balances = await read_tax_balances(db, company=company, as_of=settlement_date)
    if advance_tax_paid is None:
        advance = max(ZERO, balances.account_2540_advance_tax)
    else:
        advance = _check_ore(advance_tax_paid, "Betalt forskuddsskatt")

    if provision_booked is None:
        provision = max(ZERO, balances.account_2500_provision)
    else:
        provision = _check_ore(provision_booked, "Tidligere avsatt skatt (2500)")

    form = _normalised_form(company)
    is_enk = form == "ENK"
    labels = await _account_labels(db, company)

    net_payable = (assessed - advance - interest).quantize(ORE)
    if abs(net_payable) > _MAX_TAX_BOOKING_AMOUNT:
        raise InvalidTaxBookingError("beløpet er for stort")
    computed_direction = _direction_for(net_payable)
    tax_correction = (assessed - provision).quantize(ORE) if not is_enk else ZERO
    if abs(tax_correction) > _MAX_TAX_BOOKING_AMOUNT:
        raise InvalidTaxBookingError("beløpet er for stort")

    voucher_desc = (description or "").strip()[:255] or f"Skatteoppgjør {income_year}"
    notes: list[str] = []
    blocking_reason: str | None = None

    if interest > ZERO:
        notes.append(
            "Rentegodtgjørelse fra Skatteetaten (8050) er skattefri inntekt "
            "(skatteloven § 5-15) og skal føres som permanent forskjell i skattemeldingen."
        )
    elif interest < ZERO:
        notes.append(
            "Rentetillegg på restskatt (8150) er ikke fradragsberettiget kostnad "
            "(skatteloven § 6-15) og skal føres som permanent forskjell i skattemeldingen."
        )

    if settlement_direction is not None and settlement_direction != computed_direction:
        direction_names: dict[SettlementDirection, str] = {
            "restskatt": f"restskatt ({format_nok(abs(net_payable))} å betale)",
            "tilgode": f"skatt til gode ({format_nok(abs(net_payable))} å få tilbake)",
            "oppgjort": "oppgjort (0,00 kr netto)",
        }
        blocking_reason = (
            f"Valgt oppgjørsretning («{settlement_direction}») stemmer ikke med beregnet "
            f"resultat: {direction_names[computed_direction]}. Kontroller fastsatt skatt, "
            "forskuddsskatt og renter."
        )

    planned: list[PlannedTaxLine] = []

    def _add(acc_no: str, line_desc: str, *, debit: Decimal = ZERO, credit: Decimal = ZERO) -> None:
        if debit == ZERO and credit == ZERO:
            return
        if abs(debit) > _MAX_TAX_BOOKING_AMOUNT or abs(credit) > _MAX_TAX_BOOKING_AMOUNT:
            raise InvalidTaxBookingError("beløpet er for stort")
        planned.append(
            PlannedTaxLine(
                account_number=acc_no,
                account_description=labels.get(acc_no, acc_no),
                description=line_desc,
                debit=debit,
                credit=credit,
            )
        )

    if is_enk:
        notes.append(
            "For enkeltpersonforetak (ENK) er skatteoppgjøret innehaverens personlige skatt. "
            "Det føres ingen skattekostnad på 8300 eller skattegjeld på 2500 i foretaket; "
            "kun betaling eller utbetaling over bedriftens bankkonto føres mot 2060 Privatkonto."
        )
        if not book_bank_settlement:
            blocking_reason = blocking_reason or (
                "Et enkeltpersonforetak fører ikke skatteavsetning på 2500/8300. Huk av for "
                "«Før bankoppgjør (1920)» dersom restskatt eller tilgodebeløp ble betalt eller "
                "mottatt på bedriftskontoen."
            )
        elif net_payable == ZERO:
            blocking_reason = blocking_reason or (
                "Netto oppgjørsbeløp er 0,00 kr. Det er ingen bankbevegelse å føre for ENK."
            )
        elif net_payable > ZERO:
            _add(
                PRIVATE_ACCOUNT,
                f"Privat restskatt {income_year} betalt fra bedriftskonto",
                debit=net_payable,
            )
            _add(BANK_ACCOUNT, f"Betaling restskatt {income_year}", credit=net_payable)
        else:
            refund = -net_payable
            _add(BANK_ACCOUNT, f"Utbetaling skatt til gode {income_year}", debit=refund)
            _add(
                PRIVATE_ACCOUNT,
                f"Privat skatt til gode {income_year} satt inn på bedriftskonto",
                credit=refund,
            )
    else:
        if book_bank_settlement:
            # Clears both 2500 (prior provision) and 2540 (advance tax) to zero,
            # posts prior-year tax correction to 8300, interest to 8050/8150,
            # and settles net restskatt or refund against 1920 Bankinnskudd.
            if provision > ZERO:
                _add(
                    TAX_PAYABLE_ACCOUNT,
                    f"Oppgjør avsatt skatt {income_year}",
                    debit=provision,
                )
            if tax_correction > ZERO:
                _add(
                    TAX_EXPENSE_ACCOUNT,
                    f"For lite avsatt skatt tidligere år ({income_year})",
                    debit=tax_correction,
                )
            elif tax_correction < ZERO:
                _add(
                    TAX_EXPENSE_ACCOUNT,
                    f"For mye avsatt skatt tidligere år ({income_year})",
                    credit=-tax_correction,
                )
            if advance > ZERO:
                _add(
                    ADVANCE_TAX_ACCOUNT,
                    f"Avregning forskuddsskatt {income_year}",
                    credit=advance,
                )
            if interest > ZERO:
                _add(
                    INTEREST_INCOME_ACCOUNT,
                    f"Rentegodtgjørelse skatteoppgjør {income_year} (skattefri)",
                    credit=interest,
                )
            elif interest < ZERO:
                _add(
                    INTEREST_EXPENSE_ACCOUNT,
                    f"Rentetillegg restskatt {income_year} (ikke fradragsberettiget)",
                    debit=-interest,
                )
            if net_payable > ZERO:
                _add(BANK_ACCOUNT, f"Betaling av restskatt {income_year}", credit=net_payable)
            elif net_payable < ZERO:
                _add(
                    BANK_ACCOUNT, f"Utbetaling av skatt til gode {income_year}", debit=-net_payable
                )
        else:
            # Books the skatteoppgjør notice itself: adjusts 2500 so its closing
            # credit balance equals exact net_payable (or debit balance if tilgode),
            # clears 2540, posts 8300 correction and 8050/8150 interest.
            delta_2500 = (net_payable - provision).quantize(ORE)
            if delta_2500 < ZERO:
                _add(
                    TAX_PAYABLE_ACCOUNT,
                    f"Avregning betalbar skatt {income_year}",
                    debit=-delta_2500,
                )
            elif delta_2500 > ZERO:
                _add(
                    TAX_PAYABLE_ACCOUNT,
                    f"Justering betalbar skatt {income_year}",
                    credit=delta_2500,
                )
            if tax_correction > ZERO:
                _add(
                    TAX_EXPENSE_ACCOUNT,
                    f"For lite avsatt skatt tidligere år ({income_year})",
                    debit=tax_correction,
                )
            elif tax_correction < ZERO:
                _add(
                    TAX_EXPENSE_ACCOUNT,
                    f"For mye avsatt skatt tidligere år ({income_year})",
                    credit=-tax_correction,
                )
            if advance > ZERO:
                _add(
                    ADVANCE_TAX_ACCOUNT,
                    f"Avregning forskuddsskatt {income_year}",
                    credit=advance,
                )
            if interest > ZERO:
                _add(
                    INTEREST_INCOME_ACCOUNT,
                    f"Rentegodtgjørelse skatteoppgjør {income_year} (skattefri)",
                    credit=interest,
                )
            elif interest < ZERO:
                _add(
                    INTEREST_EXPENSE_ACCOUNT,
                    f"Rentetillegg restskatt {income_year} (ikke fradragsberettiget)",
                    debit=-interest,
                )

            if net_payable > ZERO:
                notes.append(
                    f"Etter bokføring står {format_nok(net_payable)} igjen som skyldig "
                    "restskatt på konto 2500 inntil betalingen føres mot bank (1920)."
                )
            elif net_payable < ZERO:
                notes.append(
                    f"Etter bokføring står {format_nok(-net_payable)} til gode på konto 2500 "
                    "inntil utbetalingen fra Skatteetaten føres mot bank (1920)."
                )
            else:
                notes.append("Skatteoppgjøret går i null mot konto 2500 og 2540.")

        if not planned and blocking_reason is None:
            blocking_reason = (
                "Avsetningen på 2500 stemmer allerede med fastsatt skatt, og det er ingen "
                "forskuddsskatt eller renter å avregne. Huk av for «Før bankoppgjør (1920)» "
                "dersom du skal føre selve betalingen."
            )

    date_issue = await _date_blocking_reason(db, company, settlement_date)
    if blocking_reason is None and date_issue is not None:
        blocking_reason = date_issue
    if blocking_reason is None:
        existing = await _find_standing_tax_voucher(
            db,
            company=company,
            voucher_type=TAX_SETTLEMENT_VOUCHER_TYPE,
            source_document_id=_skatteoppgjor_source_document_id(income_year),
        )
        if existing is not None:
            blocking_reason = _duplicate_skatteoppgjor_message(
                income_year=income_year, voucher_no=existing.transaction_id
            )

    total_debit = sum((ln.debit for ln in planned), start=ZERO).quantize(ORE)
    total_credit = sum((ln.credit for ln in planned), start=ZERO).quantize(ORE)
    if abs(total_debit) > _MAX_TAX_BOOKING_AMOUNT or abs(total_credit) > _MAX_TAX_BOOKING_AMOUNT:
        raise InvalidTaxBookingError("beløpet er for stort")

    return SkatteoppgjorPlan(
        income_year=income_year,
        settlement_date=settlement_date,
        organisation_form=form,
        is_enk=is_enk,
        assessed_tax=assessed,
        advance_tax_paid=advance,
        provision_booked=provision,
        tax_correction=tax_correction,
        interest_amount=interest,
        net_payable=net_payable,
        settlement_direction=computed_direction,
        book_bank_settlement=book_bank_settlement,
        description=voucher_desc,
        lines=tuple(planned),
        total_debit=total_debit,
        total_credit=total_credit,
        postable=blocking_reason is None and len(planned) >= 2 and total_debit == total_credit,
        blocking_reason=blocking_reason,
        notes=tuple(notes),
    )


async def book_skatteoppgjor(
    db: AsyncSession,
    *,
    company: Company,
    income_year: int,
    settlement_date: date,
    assessed_tax: Decimal,
    advance_tax_paid: Decimal | None = None,
    provision_booked: Decimal | None = None,
    interest_amount: Decimal = ZERO,
    settlement_direction: SettlementDirection | None = None,
    book_bank_settlement: bool = False,
    description: str | None = None,
    preview_only: bool = False,
    created_by_user_id: int | None = None,
) -> SkatteoppgjorBooking:
    """Preview or post an immutable VAT-free skatteoppgjør voucher in ``BILAG``."""
    if preview_only:
        plan = await preview_skatteoppgjor(
            db,
            company=company,
            income_year=income_year,
            settlement_date=settlement_date,
            assessed_tax=assessed_tax,
            advance_tax_paid=advance_tax_paid,
            provision_booked=provision_booked,
            interest_amount=interest_amount,
            settlement_direction=settlement_direction,
            book_bank_settlement=book_bank_settlement,
            description=description,
        )
        return SkatteoppgjorBooking(plan=plan, preview_only=True)

    if not 2000 <= income_year <= 2100:
        raise InvalidTaxBookingError("inntektsåret må være mellom 2000 og 2100")
    _reject_control_chars(description)
    _check_ore(assessed_tax, "Fastsatt skatt")
    _check_ore(interest_amount, "Renter", allow_negative=True)
    if advance_tax_paid is not None:
        _check_ore(advance_tax_paid, "Betalt forskuddsskatt")
    if provision_booked is not None:
        _check_ore(provision_booked, "Tidligere avsatt skatt (2500)")

    # Lock BEFORE reading 2500/2540 balances so concurrent bookings never race on
    # stale tax balances or double-post the same skatteoppgjør.
    company, year, journal = await _lock_and_prepare_tax_posting(
        db, company=company, posting_date=settlement_date
    )
    source_doc_id = _skatteoppgjor_source_document_id(income_year)
    existing = await _find_standing_tax_voucher(
        db,
        company=company,
        voucher_type=TAX_SETTLEMENT_VOUCHER_TYPE,
        source_document_id=source_doc_id,
    )
    if existing is not None:
        raise InvalidTaxBookingError(
            _duplicate_skatteoppgjor_message(
                income_year=income_year, voucher_no=existing.transaction_id
            )
        )

    plan = await preview_skatteoppgjor(
        db,
        company=company,
        income_year=income_year,
        settlement_date=settlement_date,
        assessed_tax=assessed_tax,
        advance_tax_paid=advance_tax_paid,
        provision_booked=provision_booked,
        interest_amount=interest_amount,
        settlement_direction=settlement_direction,
        book_bank_settlement=book_bank_settlement,
        description=description,
    )
    if not plan.postable:
        raise InvalidTaxBookingError(
            plan.blocking_reason or "skatteoppgjøret kan ikke bokføres med oppgitte beløp"
        )

    transaction = await _post_tax_voucher(
        db,
        company=company,
        journal=journal,
        year=year,
        posting_date=settlement_date,
        description=plan.description,
        voucher_type=TAX_SETTLEMENT_VOUCHER_TYPE,
        source_document_id=source_doc_id,
        lines=plan.lines,
        created_by_user_id=created_by_user_id,
    )
    return SkatteoppgjorBooking(
        plan=plan,
        preview_only=False,
        voucher_id=transaction.id,
        voucher_no=transaction.transaction_id,
        journal_id=journal.journal_id,
        voucher_type=TAX_SETTLEMENT_VOUCHER_TYPE,
    )

"""Reading an ISO 20022 camt.053 bank statement.

camt.053 ("BankToCustomerStatement") is the end-of-day statement every
Norwegian bank exports from its nettbank: DNB, SpareBank 1, Nordea and
Handelsbanken all offer it, mostly as ``camt.053.001.02`` and increasingly as
``.001.08``. It is the format this module reads, and the only one: camt.052 is
an intraday report whose entries may still change, and camt.054 is a
notification of single movements with no balances to check them against. Both
are refused by name rather than read as though they were a statement.

Pure functions over bytes. Nothing here touches the database, so everything the
import refuses is refused before a row exists, and the tests can feed it
hand-built files without standing anything up.

Three decisions, each the answer to a way a statement import goes wrong:

**The XML is parsed with no DTD at all.** The file comes from a user's
download folder, not from the bank over a channel we authenticate, so it is
untrusted input to an XML parser, which is the classic place for an entity
expansion bomb or an external entity that reads a local file. A bank statement
never carries a DTD, so the parser refuses the document the moment it meets a
``<!DOCTYPE``, before any entity can be declared, let alone expanded. That is
stricter than ``defusedxml`` (which tolerates a DTD and refuses its entities)
and needs no dependency: the stdlib's expat is driven directly with every
declaration handler set to refuse.

**The statement has to add up, or nothing is imported.** Opening balance plus
the booked credits minus the booked debits must equal the closing balance, to
the øre, and the bank's own totals (``TxsSummry``) must agree with the entries
when they are present. A file that does not add up has been truncated, edited,
or exported with a filter on, and reconciling the register against it would
mark entries as matched against an account that never looked like that.

**Single supported currency per statement, converted to NOK on import.** Every
statement must use one ISO 4217 currency from :data:`SUPPORTED_STATEMENT_CURRENCIES`
(NOK plus major Norges Bank FX currencies), and every balance and entry in a
statement must agree on that currency so the arithmetic holds to the øre.
Unsupported or mixed currencies are refused whole rather than skipped; foreign-
currency statements are then converted to NOK via :func:`convert_statement_to_nok`
using Norges Bank daily rates or a caller-supplied exchange rate while preserving
``original_currency``, ``original_amount``, and ``exchange_rate`` on each entry.
"""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.parsers import expat

from myntos.core.xml_safe import DeclarationRefusedError, parse_xml_bytes
from myntos.core.xml_safe import local_name as _local
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    UnbalancedBankStatementError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.ledger.bankkonto import format_bank_account, validate_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidBankAccountError

NOK = "NOK"
ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
MAX_CAMT_STATEMENTS = 500
MAX_CAMT_ENTRIES = 25_000

# Supported ISO 4217 currencies for camt.053 statements (NOK plus Norges Bank / major FX).
SUPPORTED_STATEMENT_CURRENCIES: frozenset[str] = frozenset(
    {
        "NOK",
        "EUR",
        "USD",
        "GBP",
        "SEK",
        "DKK",
        "CHF",
        "CAD",
        "AUD",
        "JPY",
        "PLN",
        "ISK",
        "CZK",
        "HUF",
        "NZD",
        "SGD",
        "HKD",
        "CNY",
    }
)

# The message family is "camt.053.001.NN". Versions 02 and 08 are the ones
# Norwegian banks export and the ones the tests carry fixtures for. The fields
# read here exist in every version between and after; the one structural
# change that touches them (a related party wrapped in ``Pty`` from the 2019
# versions on) is read in both shapes, so the versions in between are accepted
# rather than refused for a difference that does not reach this code.
_CAMT_NAMESPACE = re.compile(r"^urn:iso:std:iso:20022:tech:xsd:(camt\.\d{3})\.001\.(\d{2})$")
_STATEMENT_MESSAGE = "camt.053"
# What the other camt messages are, so a refusal can say what the file *is*
# rather than only what it is not. A user who exported the wrong report from
# the nettbank needs to know which button to press instead.
_OTHER_MESSAGES = {
    "camt.052": "camt.052 er en kontorapport for dagen, der posteringene ennå kan endre seg",
    "camt.054": "camt.054 er en avisering av enkeltbetalinger, uten saldo å kontrollere mot",
}

# Balance type codes. OPBD is "opening booked"; PRCD, "previously closed
# booked", is what several banks send instead of it, and it is the same figure
# seen from the day before. CLBD is "closing booked". The available-balance
# codes (OPAV, CLAV, ITAV …) include reservations and are not booked figures,
# so they are never what the arithmetic is checked against.
_OPENING_CODES = ("OPBD", "PRCD")
_CLOSING_CODE = "CLBD"
_BOOKED = "BOOK"


@dataclass(frozen=True)
class ParsedEntry:
    """One booked movement on the account (``Ntry``).

    ``amount`` is always positive and ``direction`` says which way the money
    went, the same shape the register uses: the ledger keeps debit and credit
    apart rather than signing amounts, and a bank line that arrived signed
    would be the one place in the system where a minus decided which side of
    the books something landed on.
    """

    booking_date: date
    value_date: date | None
    amount: Decimal
    direction: CashFlowDirection
    currency: str
    counterparty_name: str | None
    # Ustrd, every one of them, joined. What the payer typed in the message
    # field, or what the bank wrote for a card purchase.
    remittance: str | None
    # Strd/CdtrRefInf/Ref. In Norway that is the KID, and it is what ties an
    # incoming payment to the invoice it settles.
    kid: str | None
    end_to_end_id: str | None
    # AcctSvcrRef: the bank's own reference for the booking. Unique per account
    # at the bank that issued it, which is what makes it the dedup key.
    bank_reference: str | None
    # AddtlNtryInf: the bank's free-text line ("Varekjøp", "Overføring"), shown
    # when neither the counterparty nor the message says anything.
    additional_info: str | None
    reversal: bool = False
    # Preserved original currency, amount, and applied NOK exchange rate when
    # a foreign-currency camt.053 statement is parsed or converted to NOK.
    original_currency: str | None = None
    original_amount: Decimal | None = None
    exchange_rate: Decimal | None = None


@dataclass(frozen=True)
class ParsedStatement:
    """One ``Stmt``: one account, one period, its balances and its entries."""

    statement_id: str
    # Eleven digits, the form CompanyBankAccount stores, whatever the file used
    # (a Norwegian IBAN or the bare BBAN in Othr/Id).
    account_number: str
    from_date: date
    to_date: date
    opening_balance: Decimal
    closing_balance: Decimal
    entries: tuple[ParsedEntry, ...]
    # Entries the file carries that are not booked (PDNG, INFO). Not imported:
    # a pending entry can still change or vanish, and the balances the file is
    # checked against are booked balances. Counted so the import can say so.
    skipped_unbooked: int = 0
    # ISO 4217 currency of this statement (NOK or a supported foreign currency).
    currency: str = NOK


@dataclass(frozen=True)
class ParsedFile:
    """A whole camt.053 document, which may hold several statements."""

    message_id: str | None
    version: str
    statements: tuple[ParsedStatement, ...] = field(default_factory=tuple)


# --- XML, with every declaration refused ---------------------------------------------


def _parse_xml(content: bytes) -> ET.Element:
    """Parse ``content`` into an element tree, refusing any DTD."""
    try:
        return parse_xml_bytes(content)
    except DeclarationRefusedError as error:
        raise InvalidBankStatementError(
            "filen inneholder en DTD-deklarasjon. Det gjør aldri en kontoutskrift fra banken, "
            "så den blir ikke lest"
        ) from error
    except expat.ExpatError as error:
        raise InvalidBankStatementError(
            "filen er ikke gyldig XML. Last ned kontoutskriften på nytt fra nettbanken"
        ) from error


def _namespace(tag: str) -> str:
    return tag.rsplit("}", 1)[0] if "}" in tag else ""


def _children(element: ET.Element, name: str) -> Iterator[ET.Element]:
    return (child for child in element if _local(child.tag) == name)


def _child(element: ET.Element | None, *path: str) -> ET.Element | None:
    """The first element down ``path``, by local name, or ``None``."""
    current = element
    for name in path:
        if current is None:
            return None
        current = next(_children(current, name), None)
    return current


def _text(element: ET.Element | None, *path: str) -> str | None:
    found = _child(element, *path)
    if found is None or found.text is None:
        return None
    stripped = " ".join(found.text.split())
    return stripped or None


# --- Values ------------------------------------------------------------------------


def _amount(element: ET.Element | None, *, where: str) -> tuple[Decimal, str]:
    """An ``Amt`` element as (amount, currency), checked for shape.

    ISO 20022 amounts are non-negative with the sign carried separately in
    ``CdtDbtInd``, and a krone amount has at most two decimals. Anything else
    is a file we would be guessing about.
    """
    if element is None or element.text is None:
        raise InvalidBankStatementError(f"{where} mangler beløp")
    try:
        value = Decimal(element.text.strip())
    except InvalidOperation as error:
        raise InvalidBankStatementError(f"{where} har et beløp som ikke er et tall") from error
    exponent = value.as_tuple().exponent
    if (
        not value.is_finite()
        or not isinstance(exponent, int)
        or exponent < -2
        or value < 0
        or abs(value.adjusted()) > 15
    ):
        raise InvalidBankStatementError(f"{where} har et ugyldig beløp: {element.text.strip()}")
    currency = (element.get("Ccy") or "").strip().upper()
    if not currency:
        raise InvalidBankStatementError(f"{where} mangler valuta")
    try:
        return value.quantize(Decimal("0.01")), currency
    except InvalidOperation as error:
        raise InvalidBankStatementError(
            f"{where} har et ugyldig beløp: {element.text.strip()}"
        ) from error


def _sign(element: ET.Element, *, where: str) -> CashFlowDirection:
    indicator = _text(element, "CdtDbtInd")
    if indicator == "CRDT":
        return CashFlowDirection.INN
    if indicator == "DBIT":
        return CashFlowDirection.UT
    raise InvalidBankStatementError(f"{where} sier ikke om beløpet er inn eller ut (CdtDbtInd)")


def _date(element: ET.Element | None) -> date | None:
    """``Dt`` or ``DtTm`` under ``element``, as a calendar date.

    A ``DtTm`` is cut to its date as written, not converted to Norwegian time:
    the bank wrote the booking day it meant, and moving a 00:30+01:00 booking to
    the day before would put it in the wrong period.
    """
    raw = _text(element, "Dt") or _text(element, "DtTm")
    if raw is None and element is not None and element.text and element.text.strip():
        raw = element.text.strip()
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as error:
        raise InvalidBankStatementError(f"ugyldig dato i kontoutskriften: {raw}") from error


def _account_number(statement: ET.Element) -> str:
    account = _child(statement, "Acct")
    raw = _text(account, "Id", "IBAN") or _text(account, "Id", "Othr", "Id")
    if raw is None:
        raise InvalidBankStatementError("kontoutskriften sier ikke hvilken konto den gjelder")
    try:
        return validate_bank_account(raw)
    except InvalidBankAccountError as error:
        raise InvalidBankStatementError(
            f"kontoutskriften gjelder konto {raw}, som ikke er et norsk kontonummer. "
            "Bare norske kontoer kan importeres ennå"
        ) from error


def _require_supported_currency(currency: str, *, where: str) -> None:
    if currency not in SUPPORTED_STATEMENT_CURRENCIES:
        raise UnsupportedStatementCurrencyError(
            f"{where} er i {currency}, som ikke er en støttet kontoutskriftsvaluta"
        )


def _require_matching_currency(currency: str, *, expected: str, where: str) -> None:
    if currency != expected:
        raise UnsupportedStatementCurrencyError(
            f"{where} er i {currency}, men kontoutskriften er i {expected}. "
            "En kontoutskrift kan ikke blande valutaer fordi saldoen da ikke går opp"
        )


def _balance(
    statement: ET.Element, codes: Iterable[str]
) -> tuple[Decimal, str, date | None] | None:
    """The first balance of the first type in ``codes`` the statement carries."""
    balances = list(_children(statement, "Bal"))
    for code in codes:
        for balance in balances:
            type_code = _text(balance, "Tp", "CdOrPrtry", "Cd")
            if type_code != code:
                continue
            value, currency = _amount(_child(balance, "Amt"), where=f"Saldoen {code}")
            _require_supported_currency(currency, where=f"Saldoen {code}")
            signed = (
                value
                if _sign(balance, where=f"Saldoen {code}") is CashFlowDirection.INN
                else -value
            )
            return signed, currency, _date(_child(balance, "Dt"))
    return None


def _party_name(details: ET.Element, role: str) -> str | None:
    """A related party's name, in both the pre-2019 and the 2019 shape.

    camt.053.001.02 puts the name straight under the party (``Dbtr/Nm``); from
    the 2019 versions on the party is a choice between a person and an agent,
    and the name moved one level down (``Dbtr/Pty/Nm``). Reading both is what
    lets one parser take both versions.
    """
    parties = _child(details, "RltdPties")
    for candidate in (role, f"Ultmt{role}"):
        name = _text(parties, candidate, "Nm") or _text(parties, candidate, "Pty", "Nm")
        if name is not None:
            return name
    return None


def _entry(element: ET.Element, *, index: int, statement_currency: str) -> ParsedEntry | None:
    """One ``Ntry``, or ``None`` when it is not booked."""
    where = f"Postering {index}"
    status = _text(element, "Sts") or _text(element, "Sts", "Cd")
    if status is not None and status != _BOOKED:
        return None

    amount, currency = _amount(_child(element, "Amt"), where=where)
    if amount <= ZERO:
        raise InvalidBankStatementError(f"{where} har et ugyldig beløp: {amount}")
    _require_supported_currency(currency, where=where)
    _require_matching_currency(currency, expected=statement_currency, where=where)
    direction = _sign(element, where=where)

    booking_date = _date(_child(element, "BookgDt"))
    if booking_date is None:
        raise InvalidBankStatementError(f"{where} mangler bokføringsdato")
    value_date = _date(_child(element, "ValDt"))

    details = [tx for batch in _children(element, "NtryDtls") for tx in _children(batch, "TxDtls")]
    # Money in was paid by the debtor; money out went to the creditor. The other
    # party on the line is always the account holder, which says nothing.
    role = "Dbtr" if direction is CashFlowDirection.INN else "Cdtr"
    names = {name for name in (_party_name(tx, role) for tx in details) if name}
    # A batch booking (one entry, many transactions) has one counterparty only
    # when every transaction in it names the same one. Picking the first of
    # several would put one payer's name on everybody's money.
    counterparty = names.pop() if len(names) == 1 else None

    messages = [
        " ".join(text.split())
        for tx in details
        for info in _children(tx, "RmtInf")
        for unstructured in _children(info, "Ustrd")
        if (text := unstructured.text) and text.strip()
    ]
    kid = next(
        (
            ref
            for tx in details
            for info in _children(tx, "RmtInf")
            for structured in _children(info, "Strd")
            if (ref := _text(structured, "CdtrRefInf", "Ref")) is not None
        ),
        None,
    )
    end_to_end = next(
        (
            ref
            for tx in details
            if (ref := _text(tx, "Refs", "EndToEndId")) not in (None, "NOTPROVIDED")
        ),
        None,
    )
    # The entry's own reference first. Only when the entry has none and there
    # is exactly one transaction under it is that transaction's reference the
    # entry's: with several, any one of them names a part, not the booking.
    reference = _text(element, "AcctSvcrRef")
    if reference is None and len(details) == 1:
        reference = _text(details[0], "Refs", "AcctSvcrRef")

    return ParsedEntry(
        booking_date=booking_date,
        value_date=value_date,
        amount=amount,
        direction=direction,
        currency=currency,
        counterparty_name=counterparty,
        remittance=" ".join(messages) or None,
        kid=kid,
        end_to_end_id=end_to_end,
        bank_reference=reference,
        additional_info=_text(element, "AddtlNtryInf"),
        reversal=(_text(element, "RvslInd") or "").lower() == "true",
        original_currency=currency if currency != NOK else None,
        original_amount=amount if currency != NOK else None,
    )


def _check_summary(
    statement: ET.Element, entries: list[ParsedEntry], *, where: str, currency: str
) -> None:
    """The bank's own totals, when it sent them, must agree with its entries.

    Optional in the format, so only checked when present. When it is, it is the
    cheapest way to catch a file cut short at a line boundary, which still
    parses and whose last balance may have been cut off along with it.
    """
    summary = _child(statement, "TxsSummry")
    if summary is None:
        return
    unit = "kroner" if currency == NOK else currency
    for element_name, direction in (
        ("TtlCdtNtries", CashFlowDirection.INN),
        ("TtlDbtNtries", CashFlowDirection.UT),
    ):
        stated = _text(summary, element_name, "Sum")
        if stated is None:
            continue
        try:
            expected = Decimal(stated)
        except InvalidOperation as error:
            raise InvalidBankStatementError(f"{where}: ugyldig sum i TxsSummry") from error
        if not expected.is_finite() or abs(expected.adjusted()) > 15:
            raise InvalidBankStatementError(f"{where}: ugyldig sum i TxsSummry")
        actual = sum((e.amount for e in entries if e.direction is direction), ZERO)
        if actual != expected:
            side = "innbetalinger" if direction is CashFlowDirection.INN else "utbetalinger"
            raise UnbalancedBankStatementError(
                f"{where}: banken oppgir {expected} {unit} i {side}, men posteringene i filen "
                f"summerer til {actual}. Filen er trolig ufullstendig"
            )


def _statement(element: ET.Element, *, number: int) -> ParsedStatement:
    where = f"Kontoutskrift {number}"
    statement_id = _text(element, "Id") or f"utskrift-{number}"
    account_number = _account_number(element)
    account_currency_raw = _text(element, "Acct", "Ccy")
    account_currency = account_currency_raw.upper() if account_currency_raw else None
    if account_currency is not None:
        _require_supported_currency(
            account_currency, where=f"Konto {format_bank_account(account_number)}"
        )

    opening = _balance(element, _OPENING_CODES)
    closing = _balance(element, (_CLOSING_CODE,))
    if opening is None:
        raise InvalidBankStatementError(f"{where} mangler inngående saldo (OPBD eller PRCD)")
    if closing is None:
        raise InvalidBankStatementError(f"{where} mangler utgående saldo (CLBD)")

    opening_balance, opening_currency, opening_date = opening
    closing_balance, closing_currency, closing_date = closing
    statement_currency = account_currency or opening_currency
    _require_matching_currency(
        opening_currency, expected=statement_currency, where="Inngående saldo"
    )
    _require_matching_currency(
        closing_currency, expected=statement_currency, where="Utgående saldo"
    )

    entries: list[ParsedEntry] = []
    skipped = 0
    for index, raw in enumerate(_children(element, "Ntry"), start=1):
        if index > MAX_CAMT_ENTRIES:
            raise InvalidBankStatementError(
                f"kontoutskriften har flere enn {MAX_CAMT_ENTRIES} posteringer. "
                "Eksporter en kortere periode"
            )
        entry = _entry(raw, index=index, statement_currency=statement_currency)
        if entry is None:
            skipped += 1
            continue
        entries.append(entry)

    # The bank's summary counts every entry in the report, booked or not, so it
    # is only comparable when every entry was booked.
    if skipped == 0:
        _check_summary(element, entries, where=where, currency=statement_currency)

    movement = sum(
        (e.amount if e.direction is CashFlowDirection.INN else -e.amount for e in entries), ZERO
    )
    if opening_balance + movement != closing_balance:
        raise UnbalancedBankStatementError(
            f"{where} går ikke opp: inngående saldo {opening_balance} pluss posteringene "
            f"({movement}) blir {opening_balance + movement}, men utgående saldo er "
            f"{closing_balance}. Filen er ikke importert"
        )

    period = _child(element, "FrToDt")
    from_date = _date(_child(period, "FrDtTm")) if period is not None else None
    to_date = _date(_child(period, "ToDtTm")) if period is not None else None
    if from_date is None and opening_date is not None:
        # PRCD is dated the day it closed, which is the day before this period.
        uses_previous_close = _balance(element, ("OPBD",)) is None
        if uses_previous_close:
            try:
                from_date = opening_date + timedelta(days=1)
            except OverflowError as error:
                raise InvalidBankStatementError(
                    f"ugyldig dato i kontoutskriften: {opening_date.isoformat()}"
                ) from error
        else:
            from_date = opening_date
    if to_date is None:
        to_date = closing_date
    booked = [e.booking_date for e in entries]
    from_date = from_date or (min(booked) if booked else None)
    to_date = to_date or (max(booked) if booked else None)
    if from_date is None or to_date is None:
        raise InvalidBankStatementError(f"{where} sier ikke hvilken periode den gjelder")
    if to_date < from_date:
        raise InvalidBankStatementError(f"{where} slutter før den begynner")

    return ParsedStatement(
        statement_id=statement_id[:128],
        account_number=account_number,
        from_date=from_date,
        to_date=to_date,
        opening_balance=opening_balance,
        closing_balance=closing_balance,
        entries=tuple(entries),
        skipped_unbooked=skipped,
        currency=statement_currency,
    )


def convert_entry_to_nok(entry: ParsedEntry, *, exchange_rate: Decimal) -> ParsedEntry:
    """Return a copy of ``entry`` converted to NOK while preserving original FX fields."""
    if not exchange_rate.is_finite() or exchange_rate <= ZERO or abs(exchange_rate.adjusted()) > 15:
        raise InvalidBankStatementError("valutakurs må være større enn null")
    orig_currency = entry.original_currency or entry.currency
    orig_amount = entry.original_amount if entry.original_amount is not None else entry.amount
    if orig_currency == NOK:
        return entry
    try:
        nok_amount = (orig_amount * exchange_rate).quantize(_ORE, rounding=ROUND_HALF_UP)
    except InvalidOperation as error:
        raise InvalidBankStatementError("ugyldig omregnet beløp i NOK") from error
    if not nok_amount.is_finite() or abs(nok_amount.adjusted()) > 15:
        raise InvalidBankStatementError("ugyldig omregnet beløp i NOK")
    if nok_amount <= ZERO:
        raise InvalidBankStatementError("omregnet beløp i NOK ble null eller negativt")
    fx_note = f"({orig_currency} {orig_amount:.2f} @ {exchange_rate})"
    combined_info = (
        f"{entry.additional_info} {fx_note}".strip() if entry.additional_info else fx_note
    )
    return replace(
        entry,
        amount=nok_amount,
        currency=NOK,
        original_currency=orig_currency,
        original_amount=orig_amount,
        exchange_rate=exchange_rate,
        additional_info=combined_info[:500],
    )


def convert_statement_to_nok(
    statement: ParsedStatement,
    *,
    rates_by_date: Mapping[date, Decimal] | None = None,
    default_rate: Decimal | None = None,
) -> ParsedStatement:
    """Convert a foreign-currency :class:`ParsedStatement` to NOK using supplied rates.

    Balances are converted with ``rates_by_date[from_date/to_date]`` or ``default_rate``,
    while every entry preserves ``original_currency``, ``original_amount``, and
    ``exchange_rate`` alongside its NOK ``amount``.
    """
    if statement.currency == NOK:
        return statement
    rate_map = rates_by_date or {}

    def _rate_for(day: date) -> Decimal:
        rate = rate_map.get(day, default_rate)
        if rate is None or not rate.is_finite() or rate <= ZERO or abs(rate.adjusted()) > 15:
            raise UnsupportedStatementCurrencyError(
                f"Mangler valutakurs for {statement.currency} per {day.isoformat()}"
            )
        return rate

    opening_rate = _rate_for(statement.from_date)
    closing_rate = _rate_for(statement.to_date)
    converted_entries = tuple(
        convert_entry_to_nok(entry, exchange_rate=_rate_for(entry.booking_date))
        for entry in statement.entries
    )
    try:
        opening_nok = (statement.opening_balance * opening_rate).quantize(
            _ORE, rounding=ROUND_HALF_UP
        )
        closing_nok = (statement.closing_balance * closing_rate).quantize(
            _ORE, rounding=ROUND_HALF_UP
        )
    except InvalidOperation as error:
        raise InvalidBankStatementError("ugyldig omregnet saldo i NOK") from error
    if (
        not opening_nok.is_finite()
        or abs(opening_nok.adjusted()) > 15
        or not closing_nok.is_finite()
        or abs(closing_nok.adjusted()) > 15
    ):
        raise InvalidBankStatementError("ugyldig omregnet saldo i NOK")
    return replace(
        statement,
        opening_balance=opening_nok,
        closing_balance=closing_nok,
        entries=converted_entries,
        currency=statement.currency,
    )


def parse_xml_strict(content: bytes) -> ET.Element:
    """Public alias for DTD-refusing XML parsing shared with camt.054 and pain.002."""
    return _parse_xml(content)


def parse(content: bytes) -> ParsedFile:
    """Read a camt.053 document, or raise saying what is wrong with it.

    All or nothing: one statement in the file that does not add up refuses the
    whole file, because the import is one request and a file half-imported is
    a file nobody can tell apart from one fully imported.
    """
    if not content.strip():
        raise InvalidBankStatementError("filen er tom")
    root = _parse_xml(content)
    match = _CAMT_NAMESPACE.match(_namespace(root.tag))
    if _local(root.tag) != "Document" or match is None:
        raise InvalidBankStatementError(
            "filen er ikke en ISO 20022-kontoutskrift (camt.053). Velg «camt.053» eller "
            "«ISO 20022 XML» når du laster ned fra nettbanken"
        )
    message, version = match.group(1), match.group(2)
    if message != _STATEMENT_MESSAGE:
        explained = _OTHER_MESSAGES.get(message, f"{message} er ikke en kontoutskrift")
        raise InvalidBankStatementError(
            f"filen er {message}, ikke camt.053: {explained}. Last ned kontoutskriften "
            "(camt.053) i stedet"
        )
    body = _child(root, "BkToCstmrStmt")
    statements = list(_children(body, "Stmt")) if body is not None else []
    if not statements:
        raise InvalidBankStatementError("filen inneholder ingen kontoutskrift")
    if len(statements) > MAX_CAMT_STATEMENTS:
        raise InvalidBankStatementError(
            f"filen inneholder flere enn {MAX_CAMT_STATEMENTS} kontoutskrifter. "
            "Eksporter en kortere periode"
        )
    parsed_statements: list[ParsedStatement] = []
    total_entries = 0
    for number, element in enumerate(statements, 1):
        parsed_stmt = _statement(element, number=number)
        total_entries += len(parsed_stmt.entries) + parsed_stmt.skipped_unbooked
        if total_entries > MAX_CAMT_ENTRIES:
            raise InvalidBankStatementError(
                f"kontoutskriften har flere enn {MAX_CAMT_ENTRIES} posteringer. "
                "Eksporter en kortere periode"
            )
        parsed_statements.append(parsed_stmt)
    return ParsedFile(
        message_id=_text(body, "GrpHdr", "MsgId"),
        version=f"001.{version}",
        statements=tuple(parsed_statements),
    )


# --- The dedup key -------------------------------------------------------------------


def dedup_keys(entries: Iterable[ParsedEntry]) -> list[str]:
    """The key each entry is stored under, in order.

    **The bank's reference when it gave one** (``ref:`` + ``AcctSvcrRef``). It
    is the bank's own identifier for the booking, unique per account, and it is
    the same in every file the booking appears in, whichever period the export
    covered. That makes it the one key under which a re-import and an
    overlapping import are both recognised for what they are.

    **A fingerprint when it did not** (``fp:`` + a digest + an ordinal). The
    fields the bank wrote about the movement itself, which an overlapping export
    repeats unchanged, hashed together. The ordinal is what keeps two genuinely
    identical bookings apart, two 49-krone card fees on the same day being the
    ordinary case: within one statement they are the first and the second of
    that fingerprint, and an overlapping statement covering the same day sees
    the same two and numbers them the same way, because a statement always
    covers whole booking days.

    What the fingerprint cannot do is tell a booking the bank silently changed
    from a new one; that is the price of a bank that sends no reference, and the
    reason the reference wins whenever it is there.
    """
    seen: dict[str, int] = {}
    keys: list[str] = []
    for entry in entries:
        if entry.bank_reference:
            # Keep the 160-char slice stable so already-imported rows match
            # their existing unique dedup_key on overlapping re-imports even
            # though bank_statement_line.bank_reference stores the full ID.
            keys.append(f"ref:{entry.bank_reference}"[:160])
            continue
        raw_amount = entry.original_amount if entry.original_amount is not None else entry.amount
        raw_currency = entry.original_currency or entry.currency
        material = "|".join(
            (
                entry.booking_date.isoformat(),
                entry.value_date.isoformat() if entry.value_date else "",
                entry.direction.value,
                str(raw_amount),
                raw_currency,
                entry.counterparty_name or "",
                entry.remittance or "",
                entry.kid or "",
                entry.end_to_end_id or "",
                entry.additional_info or "",
            )
        )
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
        seen[digest] = seen.get(digest, 0) + 1
        keys.append(f"fp:{digest}:{seen[digest]}")
    return keys

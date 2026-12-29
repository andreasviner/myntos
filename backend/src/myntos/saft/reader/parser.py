"""Streaming Expat XML parser for SAF-T Financial headers, master files, and vouchers."""

from __future__ import annotations

import io
import logging
import zipfile
import zlib
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import BinaryIO, NoReturn
from xml.etree import ElementTree as ET
from xml.parsers import expat

from myntos.core.xml_safe import (
    DEFAULT_MAX_XML_DEPTH,
    DeclarationRefusedError,
    XmlDepthExceededError,
    make_safe_parser,
)
from myntos.core.xml_safe import local_name as _local
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.reader.archives import _xml_stream
from myntos.saft.reader.types import (
    _CHUNK,
    _DIGITS,
    MAX_DOCUMENT_BYTES,
    MAX_HEAD_BYTES,
    MAX_LINES,
    MAX_TRANSACTIONS,
    ZERO,
    AnalysisRecord,
    PartyKind,
    PartyRecord,
    Readable,
    SaftBalances,
    SaftEntries,
    SourceAccount,
    SourceAnalysis,
    SourceBankAccount,
    SourceLine,
    SourceParty,
    SourceTax,
    SourceTransaction,
)

logger = logging.getLogger(__name__)


def _fail_auditfile(
    reason: str,
    message: str,
    *,
    field: str = "none",
    cause: BaseException | None = None,
) -> NoReturn:
    """Log a zero-PII ERROR when a real ``<AuditFile>`` fails structural parsing, then refuse."""
    logger.error("SAF-T AuditFile parsing failed (reason=%s, field=%s)", reason, field)
    if cause is not None:
        raise InvalidSaftFileError(message) from cause
    raise InvalidSaftFileError(message)


class _HeadReadError(Exception):
    """Everything wanted has been read: the entries started, or ended."""


#: The totals ``GeneralLedgerEntries`` states about itself, checked after reading.
_ENTRY_TOTALS = frozenset({"NumberOfEntries", "TotalDebit", "TotalCredit"})
# Per-voucher ceilings inside `<GeneralLedgerEntries>` so a single adversarial
# `<Transaction>` with zero `<Line>` tags cannot accumulate 1 GB of XML elements
# or text in RAM and OOM the server.
_MAX_VOUCHER_ELEMENTS = 10_000
_MAX_VOUCHER_TEXT_CHARS = 16 * 1024 * 1024
_MAX_CAPTURED_TEXT_CHARS = 256
# Ceiling on elements materialized into ``head`` (Header + MasterFiles) so a
# 64 MB file packed with 16 million empty tags cannot exhaust worker RAM.
_MAX_HEAD_ELEMENTS = 1_500_000


class _Reader:
    """Expat's three callbacks: the head as one tree, each voucher as its own.

    ``on_voucher`` is None when only the head is wanted, and reading then
    stops where the entries start.
    """

    def __init__(self, on_voucher: Callable[[ET.Element, str | None], None] | None) -> None:
        self.on_voucher = on_voucher
        self.head = ET.TreeBuilder()
        self.root: ET.Element | None = None
        self.in_entries = False
        self.voucher: ET.TreeBuilder | None = None
        self.head_depth = 0
        self.head_elements = 0
        self.entries_depth = 0
        self.depth = 0
        self.voucher_elements = 0
        self.voucher_text_chars = 0
        self.line_count = 0
        self.transaction_count = 0
        self.totals: dict[str, str] = {}
        self.current_journal_id: str | None = None
        self._capture: str | None = None
        self._text: list[str] = []
        self._capture_chars = 0

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        name = _local(tag)
        if self.voucher is not None:
            self.voucher_elements += 1
            if self.voucher_elements > _MAX_VOUCHER_ELEMENTS:
                logger.error(
                    "SAF-T import rejected: single Transaction exceeded element cap (limit=%d)",
                    _MAX_VOUCHER_ELEMENTS,
                )
                raise InvalidSaftFileError(
                    "et enkelt bilag i SAF-T-filen er for stort til å leses av sikkerhetshensyn"
                )
            if attributes:
                self.voucher_text_chars += sum(len(k) + len(v) for k, v in attributes.items())
                if self.voucher_text_chars > _MAX_VOUCHER_TEXT_CHARS:
                    logger.error(
                        "SAF-T import rejected: single Transaction exceeded text cap (limit=%d)",
                        _MAX_VOUCHER_TEXT_CHARS,
                    )
                    raise InvalidSaftFileError(
                        "et enkelt bilag i SAF-T-filen er for stort til å leses av sikkerhetshensyn"
                    )
            if name == "Line":
                self.line_count += 1
                if self.line_count > MAX_LINES:
                    logger.error(
                        "SAF-T import rejected: single file exceeded MAX_LINES (limit=%d)",
                        MAX_LINES,
                    )
                    raise InvalidSaftFileError(
                        f"filen har mer enn {MAX_LINES:,} bilagslinjer".replace(",", "\u00a0")
                        + ", som er flere enn Myntos henter på en gang. Ta ut SAF-T-filen for en "
                        "kortere periode"
                    )
            self.depth += 1
            if self.depth > DEFAULT_MAX_XML_DEPTH:
                raise XmlDepthExceededError(f"XML nesting depth exceeds {DEFAULT_MAX_XML_DEPTH}")
            self.voucher.start(tag, attributes)
        elif self.in_entries:
            self.entries_depth += 1
            if self.entries_depth > DEFAULT_MAX_XML_DEPTH:
                raise XmlDepthExceededError(f"XML nesting depth exceeds {DEFAULT_MAX_XML_DEPTH}")
            if name == "Transaction":
                self.transaction_count += 1
                if self.transaction_count > MAX_TRANSACTIONS:
                    logger.error(
                        "SAF-T import rejected: single file exceeded MAX_TRANSACTIONS (limit=%d)",
                        MAX_TRANSACTIONS,
                    )
                    raise InvalidSaftFileError(
                        f"filen har mer enn {MAX_TRANSACTIONS:,} bilag".replace(",", "\u00a0")
                        + ", som er flere enn Myntos henter på en gang. Ta ut SAF-T-filen for "
                        "en kortere periode"
                    )
                self.voucher = ET.TreeBuilder()
                self.voucher.start(tag, attributes)
                self.depth = 1
                self.voucher_elements = 1
                self.voucher_text_chars = (
                    sum(len(k) + len(v) for k, v in attributes.items()) if attributes else 0
                )
                if self.voucher_text_chars > _MAX_VOUCHER_TEXT_CHARS:
                    raise InvalidSaftFileError(
                        "et enkelt bilag i SAF-T-filen er for stort til å leses av sikkerhetshensyn"
                    )
            elif name == "Journal":
                self.current_journal_id = None
            elif name == "JournalID" or name in _ENTRY_TOTALS:
                self._capture = name
                self._text = []
                self._capture_chars = 0
        elif name == "GeneralLedgerEntries":
            if self.on_voucher is None:
                raise _HeadReadError
            self.in_entries = True
            self.entries_depth = 1
        else:
            self.head_depth += 1
            if self.head_depth > DEFAULT_MAX_XML_DEPTH:
                raise XmlDepthExceededError(f"XML nesting depth exceeds {DEFAULT_MAX_XML_DEPTH}")
            self.head_elements += 1
            if self.head_elements > _MAX_HEAD_ELEMENTS:
                logger.error(
                    "SAF-T import rejected: head exceeded element cap (limit=%d)",
                    _MAX_HEAD_ELEMENTS,
                )
                raise InvalidSaftFileError(
                    "kontoplanen og kunde- og leverandørlistene i filen er for store til å "
                    "leses her"
                )
            element = self.head.start(tag, attributes)
            if self.root is None:
                self.root = element

    def end(self, tag: str) -> None:
        if self.voucher is not None:
            self.voucher.end(tag)
            self.depth -= 1
            if self.depth == 0:
                element = self.voucher.close()
                self.voucher = None
                self.entries_depth -= 1
                assert self.on_voucher is not None  # noqa: S101 - guarded on GeneralLedgerEntries start
                self.on_voucher(element, self.current_journal_id)
        elif self.in_entries:
            self.entries_depth -= 1
            name = _local(tag)
            if name == "GeneralLedgerEntries":
                # SourceDocuments may follow, the invoices again in another
                # shape. Nothing in them is wanted.
                raise _HeadReadError
            if name == "Journal":
                self.current_journal_id = None
            elif name == self._capture:
                captured = "".join(self._text).strip()
                if name == "JournalID":
                    self.current_journal_id = captured or None
                else:
                    self.totals[name] = captured
                self._capture = None
        else:
            self.head_depth -= 1
            self.head.end(tag)

    def data(self, text: str) -> None:
        if self.voucher is not None:
            self.voucher_text_chars += len(text)
            if self.voucher_text_chars > _MAX_VOUCHER_TEXT_CHARS:
                logger.error(
                    "SAF-T import rejected: single Transaction exceeded text cap (limit=%d)",
                    _MAX_VOUCHER_TEXT_CHARS,
                )
                raise InvalidSaftFileError(
                    "et enkelt bilag i SAF-T-filen er for stort til å leses av sikkerhetshensyn"
                )
            self.voucher.data(text)
        elif self.in_entries:
            if self._capture is not None:
                self._capture_chars += len(text)
                if self._capture_chars > _MAX_CAPTURED_TEXT_CHARS:
                    raise InvalidSaftFileError(
                        "SAF-T-filen inneholder et uventet langt hodefelt og kan ikke leses"
                    )
                self._text.append(text)
        else:
            self.head.data(text)


def _parse(stream: Readable, reader: _Reader) -> ET.Element:
    """Run ``reader`` over ``stream`` and return the document's root."""
    parser = make_safe_parser()
    parser.StartElementHandler = reader.start
    parser.EndElementHandler = reader.end
    parser.CharacterDataHandler = reader.data

    read = 0
    try:
        while True:
            chunk = stream.read(_CHUNK)
            read += len(chunk)
            if not reader.in_entries and read > MAX_HEAD_BYTES:
                logger.error(
                    "SAF-T import rejected: head exceeded MAX_HEAD_BYTES (bytes=%d, limit=%d)",
                    read,
                    MAX_HEAD_BYTES,
                )
                raise InvalidSaftFileError(
                    "kontoplanen og kunde- og leverandørlistene i filen er for store til å "
                    "leses her"
                )
            if read > MAX_DOCUMENT_BYTES:
                logger.error(
                    "SAF-T import rejected: XML exceeded MAX_DOCUMENT_BYTES (bytes=%d, limit=%d)",
                    read,
                    MAX_DOCUMENT_BYTES,
                )
                raise InvalidSaftFileError(
                    "filen er for stor til at bilagene kan leses her. Ta ut SAF-T-filen for en "
                    "kortere periode"
                )
            parser.Parse(chunk, not chunk)
            if not chunk:
                break
    except _HeadReadError:
        pass
    except XmlDepthExceededError as error:
        raise InvalidSaftFileError(
            "XML-strukturen i filen er for dypt nøstet og kan ikke leses av sikkerhetshensyn"
        ) from error
    except DeclarationRefusedError as error:
        raise InvalidSaftFileError(
            "filen inneholder en DTD-deklarasjon. Det gjør aldri en SAF-T-fil, så den blir "
            "ikke lest"
        ) from error
    except (
        expat.ExpatError,
        zipfile.BadZipFile,
        EOFError,
        zlib.error,
        RuntimeError,
        NotImplementedError,
    ) as error:
        if reader.root is not None and _local(reader.root.tag) == "AuditFile":
            logger.error(
                "SAF-T AuditFile XML parsing failed (exc=%s, in_entries=%s)",
                type(error).__name__,
                reader.in_entries,
            )
        raise InvalidSaftFileError(
            "filen er ikke gyldig XML. Last ned SAF-T-filen på nytt fra det gamle systemet"
        ) from error
    if reader.root is None or _local(reader.root.tag) != "AuditFile":
        raise InvalidSaftFileError("filen er ikke en SAF-T Financial-fil (AuditFile)")
    return reader.root


def _read_head(stream: Readable) -> ET.Element:
    """The document's root with ``Header`` and ``MasterFiles`` under it, and nothing after."""
    return _parse(stream, _Reader(None))


# --- Reading elements ----------------------------------------------------------------


def _child(element: ET.Element | None, *path: str) -> ET.Element | None:
    for name in path:
        if element is None:
            return None
        element = next((child for child in element if _local(child.tag) == name), None)
    return element


def _children(element: ET.Element | None, name: str) -> Iterator[ET.Element]:
    if element is None:
        return iter(())
    return (child for child in element if _local(child.tag) == name)


def _text(element: ET.Element | None, *path: str) -> str | None:
    found = _child(element, *path)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


def _amount(element: ET.Element | None, name: str) -> Decimal:
    raw = _text(element, name)
    if raw is None:
        return ZERO
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        _fail_auditfile(
            "invalid_amount",
            f"beløpet {raw!r} i {name} kan ikke leses",
            field=name,
            cause=error,
        )
    if not value.is_finite() or abs(value.adjusted()) > 15:
        _fail_auditfile(
            "invalid_amount",
            f"beløpet {raw!r} i {name} kan ikke leses",
            field=name,
        )
    try:
        quantized = value.quantize(Decimal("0.01"))
    except InvalidOperation as error:
        _fail_auditfile(
            "invalid_amount",
            f"beløpet {raw!r} i {name} kan ikke leses",
            field=name,
            cause=error,
        )
    if value != quantized:
        _fail_auditfile(
            "fractional_ore",
            f"beløpet {raw} i {name} har brøkdeler av et øre",
            field=name,
        )
    return ZERO if quantized == ZERO else quantized


def _balance(element: ET.Element | None, when: str) -> Decimal:
    return _amount(element, f"{when}DebitBalance") - _amount(element, f"{when}CreditBalance")


def _date(raw: str | None, what: str, *, field: str) -> date:
    if raw is None:
        _fail_auditfile("missing_date", f"filen sier ikke {what}", field=field)
    try:
        return date.fromisoformat(raw)
    except ValueError as error:
        _fail_auditfile(
            "invalid_date",
            f"{what} i filen, {raw!r}, er ikke en dato",
            field=field,
            cause=error,
        )


def _ascii_period_int(raw: str | None) -> int:
    if raw is None or not raw or len(raw) > 4 or not (raw.isascii() and raw.isdigit()):
        raise ValueError("invalid period integer")
    return int(raw)


def _period(header: ET.Element | None) -> tuple[date, date]:
    """The span the file covers, by date or by period number."""
    criteria = _child(header, "SelectionCriteria")
    start = _text(criteria, "SelectionStartDate")
    end = _text(criteria, "SelectionEndDate")
    if start is not None or end is not None:
        begins = _date(start, "når utvalget starter", field="SelectionStartDate")
        ends = _date(end, "når utvalget slutter", field="SelectionEndDate")
        if begins > ends:
            _fail_auditfile(
                "invalid_period",
                "filen sier ikke hvilken periode den gjelder",
                field="SelectionCriteria",
            )
        return begins, ends
    try:
        first_month = _ascii_period_int(_text(criteria, "PeriodStart"))
        first_year = _ascii_period_int(_text(criteria, "PeriodStartYear"))
        last_month = _ascii_period_int(_text(criteria, "PeriodEnd"))
        last_year = _ascii_period_int(_text(criteria, "PeriodEndYear"))
        if not 1 <= first_month <= 12 or not 1 <= last_month <= 13:
            raise ValueError("period month out of range")
        begins = date(first_year, first_month, 1)
        following = (
            date(last_year + 1, 1, 1) if last_month >= 12 else date(last_year, last_month + 1, 1)
        )
        ends = date.fromordinal(following.toordinal() - 1)
    except ValueError as error:
        _fail_auditfile(
            "invalid_period",
            "filen sier ikke hvilken periode den gjelder",
            field="SelectionCriteria",
            cause=error,
        )
    if begins > ends:
        _fail_auditfile(
            "invalid_period",
            "filen sier ikke hvilken periode den gjelder",
            field="SelectionCriteria",
        )
    return begins, ends


def _orgnr(raw: str | None) -> str | None:
    """Nine digits, or nothing: "NO 990 943 567 MVA" and "990943567" alike."""
    if raw is None:
        return None
    digits = _DIGITS.sub("", raw)
    return digits if len(digits) == 9 else None


def _accounts(master: ET.Element | None) -> tuple[SourceAccount, ...]:
    found: list[SourceAccount] = []
    for account in _children(_child(master, "GeneralLedgerAccounts"), "Account"):
        account_id = _text(account, "AccountID")
        if account_id is None:
            _fail_auditfile(
                "missing_account_id",
                "en konto i filen har ikke AccountID",
                field="AccountID",
            )
        found.append(
            SourceAccount(
                account_id=account_id,
                description=_text(account, "AccountDescription") or "",
                grouping_category=_text(account, "GroupingCategory"),
                grouping_code=_text(account, "GroupingCode"),
                opening=_balance(account, "Opening"),
                closing=_balance(account, "Closing"),
            )
        )
    return tuple(found)


_PARTY_TAGS: tuple[tuple[PartyKind, str, str, str], ...] = (
    ("kunde", "Customers", "Customer", "CustomerID"),
    ("leverandor", "Suppliers", "Supplier", "SupplierID"),
)


def _record(kind: PartyKind, party: ET.Element, id_tag: str) -> PartyRecord:
    party_id = _text(party, id_tag) or ""
    address = _child(party, "Address")
    street = " ".join(
        part for part in (_text(address, "StreetName"), _text(address, "Number")) if part
    )
    return PartyRecord(
        kind=kind,
        party_id=party_id,
        name=_text(party, "Name") or party_id,
        orgnr=_orgnr(_text(party, "RegistrationNumber")),
        address_line=street or None,
        postal_code=_text(address, "PostalCode"),
        city=_text(address, "City"),
    )


def _register(master: ET.Element | None) -> tuple[PartyRecord, ...]:
    return tuple(
        _record(kind, party, id_tag)
        for kind, plural, singular, id_tag in _PARTY_TAGS
        for party in _children(_child(master, plural), singular)
    )


def _parties(master: ET.Element | None) -> tuple[SourceParty, ...]:
    found: list[SourceParty] = []
    for kind, plural, singular, id_tag in _PARTY_TAGS:
        for party in _children(_child(master, plural), singular):
            record = _record(kind, party, id_tag)
            # 1.20 to 1.40 put the balance in BalanceAccount (and 1.10 in
            # BalanceAccountStructure), one per account the party settles
            # against; a party on two accounts is two balances.
            balances = list(_children(party, "BalanceAccount")) + list(
                _children(party, "BalanceAccountStructure")
            )
            for balance in balances:
                account_id = _text(balance, "AccountID")
                if account_id is None:
                    continue
                found.append(
                    SourceParty(
                        kind=kind,
                        party_id=record.party_id,
                        name=record.name,
                        orgnr=record.orgnr,
                        account_id=account_id,
                        opening=_balance(balance, "Opening"),
                        closing=_balance(balance, "Closing"),
                        address_line=record.address_line,
                        postal_code=record.postal_code,
                        city=record.city,
                    )
                )
    return tuple(found)


_PLACEHOLDER_STANDARD_TAX_CODES = frozenset(
    {"", "NA", "N/A", "NOTAPPLICABLE", "NOTAVAILABLE", "NONE"}
)


def _tax_codes(master: ET.Element | None) -> dict[str, str]:
    """``{file's code: standard code}`` from ``TaxTable``."""
    found: dict[str, str] = {}
    for entry in _children(_child(master, "TaxTable"), "TaxTableEntry"):
        for details in _children(entry, "TaxCodeDetails"):
            code = _text(details, "TaxCode")
            standard = _text(details, "StandardTaxCode")
            if code is None or standard is None:
                continue
            # Never overwrite a real StandardTaxCode with an XSD placeholder ("NA")
            # when multiple validity periods share the same internal TaxCode.
            existing = found.get(code)
            if existing is None or (
                existing.strip().upper() in _PLACEHOLDER_STANDARD_TAX_CODES
                and standard.strip().upper() not in _PLACEHOLDER_STANDARD_TAX_CODES
            ):
                found[code] = standard
    return found


def _analysis_table(master: ET.Element | None) -> tuple[AnalysisRecord, ...]:
    found: list[AnalysisRecord] = []
    for entry in _children(_child(master, "AnalysisTypeTable"), "AnalysisTypeTableEntry"):
        analysis_type = _text(entry, "AnalysisType")
        analysis_id = _text(entry, "AnalysisID")
        if analysis_type is None or analysis_id is None:
            continue
        found.append(
            AnalysisRecord(
                analysis_type=analysis_type,
                type_description=_text(entry, "AnalysisTypeDescription") or analysis_type,
                analysis_id=analysis_id,
                description=_text(entry, "AnalysisIDDescription") or analysis_id,
            )
        )
    return tuple(found)


def _line_analysis(element: ET.Element) -> tuple[SourceAnalysis, ...]:
    found: list[SourceAnalysis] = []
    for analysis in _children(element, "Analysis"):
        analysis_type = _text(analysis, "AnalysisType")
        analysis_id = _text(analysis, "AnalysisID")
        if analysis_type is None or analysis_id is None:
            continue
        # An element's truth is whether it has children, so no ``or`` here.
        # 1.10 had one AnalysisAmount with no side.
        side = next(
            (
                amount
                for name in ("DebitAnalysisAmount", "CreditAnalysisAmount", "AnalysisAmount")
                if (amount := _child(analysis, name)) is not None
            ),
            None,
        )
        found.append(
            SourceAnalysis(
                analysis_type=analysis_type,
                analysis_id=analysis_id,
                amount=abs(_amount(side, "Amount")) if side is not None else None,
            )
        )
    return tuple(found)


def _decimal(raw: str | None, what: str, *, field: str) -> Decimal | None:
    if raw is None:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        _fail_auditfile(
            "invalid_decimal",
            f"{what} i filen, {raw!r}, er ikke et tall",
            field=field,
            cause=error,
        )
    if not value.is_finite() or abs(value.adjusted()) > 15:
        _fail_auditfile(
            "invalid_decimal",
            f"{what} i filen, {raw!r}, er ikke et tall",
            field=field,
        )
    return value


def _tax(element: ET.Element, side_is_debit: bool) -> SourceTax:
    debit_tax = _amount(_child(element, "DebitTaxAmount"), "Amount")
    credit_tax = _amount(_child(element, "CreditTaxAmount"), "Amount")
    if _child(element, "DebitTaxAmount") is None and _child(element, "CreditTaxAmount") is None:
        # 1.10 had one TaxAmount and no side; it is on the line's.
        amount = _amount(_child(element, "TaxAmount"), "Amount")
        debit_tax, credit_tax = (amount, ZERO) if side_is_debit else (ZERO, amount)
    # Real Norwegian SAF-T exports (Tripletex, Fiken, Visma, PowerOffice)
    # regularly write negative tax amounts on reversals/corrections. Normalize
    # negative debit tax to positive credit tax (and vice versa) and keep
    # TaxBase unsigned so downstream ledger posting and MVA reporting stay valid.
    net_tax = debit_tax - credit_tax
    if net_tax >= ZERO:
        debit_tax, credit_tax = net_tax, ZERO
    else:
        debit_tax, credit_tax = ZERO, -net_tax
    percentage = (
        _decimal(_text(element, "TaxPercentage"), "mva-satsen", field="TaxPercentage") or ZERO
    )
    if (
        percentage < ZERO
        or percentage >= Decimal("100000")
        or (percentage / Decimal("100")).quantize(Decimal("0.000001")) >= Decimal("1000")
    ):
        _fail_auditfile(
            "invalid_tax_percentage",
            f"mva-satsen i filen, {percentage}, er ugyldig",
            field="TaxPercentage",
        )
    if percentage == ZERO:
        percentage = ZERO
    return SourceTax(
        code=_text(element, "TaxCode") or "",
        percentage=percentage,
        base=abs(_amount(element, "TaxBase")),
        debit_tax=debit_tax,
        credit_tax=credit_tax,
    )


def _line(element: ET.Element, voucher: str, on: date) -> tuple[SourceLine, Decimal]:
    account_id = _text(element, "AccountID")
    if account_id is None:
        _fail_auditfile(
            "missing_line_account_id",
            f"en linje på bilag {voucher} har ikke AccountID",
            field="AccountID",
        )
    debit_side = _child(element, "DebitAmount")
    credit_side = _child(element, "CreditAmount")
    raw_debit = _amount(debit_side, "Amount")
    raw_credit = _amount(credit_side, "Amount")
    # Negative DebitAmount becomes negative (credit) and negative CreditAmount
    # becomes positive (debit) via debit - credit, matching SourceLine's signed
    # debit-positive convention while returning raw_debit for TotalDebit checks.
    amount = raw_debit - raw_credit
    side_is_debit = debit_side is not None and (raw_debit != ZERO or credit_side is None)
    side: ET.Element | None = debit_side if side_is_debit else credit_side
    customer = _text(element, "CustomerID")
    supplier = _text(element, "SupplierID")
    party_kind: PartyKind | None = (
        "kunde" if customer is not None else "leverandor" if supplier is not None else None
    )
    value_date = _text(element, "ValueDate")
    currency = _text(side, "CurrencyCode")
    if currency is not None:
        currency_upper = currency.upper()
        if len(currency_upper) != 3 or not (currency_upper.isascii() and currency_upper.isalpha()):
            _fail_auditfile(
                "invalid_currency_code",
                f"valutakoden {currency[:20]!r} på bilag {voucher} er ugyldig",
                field="CurrencyCode",
            )
    else:
        currency_upper = None
    foreign = currency_upper is not None and currency_upper != "NOK"
    return (
        SourceLine(
            record_id=_text(element, "RecordID") or "",
            account_id=account_id,
            description=_text(element, "Description") or "",
            amount=amount,
            on=(
                _date(value_date, f"datoen på en linje på bilag {voucher}", field="ValueDate")
                if value_date
                else on
            ),
            party_kind=party_kind,
            party_id=customer if customer is not None else supplier,
            taxes=tuple(_tax(tax, side_is_debit) for tax in _children(element, "TaxInformation")),
            currency_code=currency_upper if foreign else None,
            currency_amount=_amount(side, "CurrencyAmount") if foreign else None,
            exchange_rate=(
                _decimal(_text(side, "ExchangeRate"), "valutakursen", field="ExchangeRate")
                if foreign
                else None
            ),
            analysis=_line_analysis(element),
        ),
        raw_debit,
    )


def _voucher(
    element: ET.Element, *, journal_id: str | None = None
) -> tuple[SourceTransaction, Decimal]:
    transaction_id = _text(element, "TransactionID")
    if transaction_id is None:
        _fail_auditfile(
            "missing_transaction_id",
            "et bilag i filen har ikke TransactionID",
            field="TransactionID",
        )
    on = _date(
        _text(element, "TransactionDate"),
        f"datoen på bilag {transaction_id}",
        field="TransactionDate",
    )
    posted = _text(element, "GLPostingDate")
    year = _text(element, "PeriodYear")
    parsed_lines = [_line(line, transaction_id, on) for line in _children(element, "Line")]
    raw_debit_total = sum((raw_debit for _, raw_debit in parsed_lines), ZERO)
    return (
        SourceTransaction(
            transaction_id=transaction_id,
            period_year=(
                int(year)
                if year is not None and len(year) <= 4 and year.isascii() and year.isdigit()
                else None
            ),
            on=on,
            posted_on=(
                _date(posted, f"føringsdatoen på bilag {transaction_id}", field="GLPostingDate")
                if posted
                else None
            ),
            description=_text(element, "Description") or "",
            voucher_type=_text(element, "VoucherType") or _text(element, "TransactionType"),
            lines=tuple(src_line for src_line, _ in parsed_lines),
            journal_id=journal_id,
        ),
        raw_debit_total,
    )


def _balances(root: ET.Element) -> SaftBalances:
    header = _child(root, "Header")
    company = _child(header, "Company")
    orgnr = _orgnr(_text(company, "RegistrationNumber"))
    if orgnr is None:
        _fail_auditfile(
            "missing_orgnr",
            "filen sier ikke hvilket organisasjonsnummer den gjelder (Header/Company/"
            "RegistrationNumber), så Myntos kan ikke se at det er dette selskapets regnskap",
            field="RegistrationNumber",
        )
    start, end = _period(header)
    master = _child(root, "MasterFiles")
    bank_account_details_list: list[SourceBankAccount] = []
    for bank in _children(company, "BankAccount"):
        digits = _DIGITS.sub(
            "", _text(bank, "BankAccountNumber") or _text(bank, "IBANNumber") or ""
        )
        gl_id = _text(bank, "GeneralLedgerAccountID")
        name = _text(bank, "BankAccountName")
        if digits or gl_id:
            bank_account_details_list.append(
                SourceBankAccount(account_number=digits, name=name, gl_account_id=gl_id)
            )
    bank_account_details = tuple(bank_account_details_list)
    bank_accounts = tuple(
        item.account_number for item in bank_account_details if item.account_number
    )
    return SaftBalances(
        audit_file_version=_text(header, "AuditFileVersion") or "",
        software=_text(header, "SoftwareCompanyName"),
        orgnr=orgnr,
        company_name=_text(company, "Name") or "",
        start=start,
        end=end,
        bank_accounts=bank_accounts,
        accounts=_accounts(master),
        parties=_parties(master),
        register=_register(master),
        tax_codes=_tax_codes(master),
        analysis=_analysis_table(master),
        software_id=_text(header, "SoftwareID"),
        bank_account_details=bank_account_details,
    )


def read(upload: BinaryIO) -> SaftBalances:
    """The header and the balances of a SAF-T Financial file, XML or zipped.

    ``upload`` must be seekable (an upload spooled to disk is), because a ZIP is
    read from its directory at the end.
    """
    with _xml_stream(upload) as stream:
        return _balances(_read_head(stream))


def read_balances_xml(stream: Readable) -> SaftBalances:
    """Header and MasterFiles from an XML stream, stopping before GeneralLedgerEntries.

    Never seeks and loads no vouchers, so :mod:`myntos.saft.jobs` can inspect
    every year's balances upfront and stream each year's vouchers on demand.
    """
    return _balances(_read_head(stream))


def read_bytes(content: bytes) -> SaftBalances:
    """:func:`read` for content already in memory, as the tests have it."""
    return read(io.BytesIO(content))


def read_entries(upload: BinaryIO) -> SaftEntries:
    """The head and every voucher of a SAF-T Financial file, XML or zipped."""
    with _xml_stream(upload, whole=True) as stream:
        return read_entries_xml(stream)


def read_entries_xml(stream: Readable) -> SaftEntries:
    """:func:`read_entries` for a stream that is the XML itself, read from the start.

    Never seeks, so it parses a download from the store as it arrives
    (:mod:`myntos.saft.jobs`) instead of after it has all been fetched.
    """
    transactions: list[SourceTransaction] = []
    lines = 0
    raw_debit = ZERO

    def take(element: ET.Element, journal_id: str | None) -> None:
        nonlocal lines, raw_debit
        if len(transactions) >= MAX_TRANSACTIONS:
            logger.error(
                "SAF-T import rejected: single file exceeded MAX_TRANSACTIONS (limit=%d)",
                MAX_TRANSACTIONS,
            )
            raise InvalidSaftFileError(
                f"filen har mer enn {MAX_TRANSACTIONS:,} bilag".replace(",", "\u00a0")
                + ", som er flere enn Myntos henter på en gang. Ta ut SAF-T-filen for en "
                "kortere periode"
            )
        voucher, voucher_raw_debit = _voucher(element, journal_id=journal_id)
        lines += len(voucher.lines)
        raw_debit += voucher_raw_debit
        if lines > MAX_LINES:
            logger.error(
                "SAF-T import rejected: single file exceeded MAX_LINES (limit=%d)",
                MAX_LINES,
            )
            raise InvalidSaftFileError(
                f"filen har mer enn {MAX_LINES:,} bilagslinjer".replace(",", "\u00a0")
                + ", som er flere enn Myntos henter på en gang. Ta ut SAF-T-filen for en "
                "kortere periode"
            )
        transactions.append(voucher)

    reader = _Reader(take)
    root = _parse(stream, reader)
    balances = _balances(root)
    stated = reader.totals.get("NumberOfEntries")
    if (
        stated is not None
        and stated.isascii()
        and stated.isdigit()
        and (len(stated) > 10 or int(stated) != len(transactions))
    ):
        stated_display = stated if len(stated) <= 20 else f"{stated[:20]}..."
        _fail_auditfile(
            "entry_count_mismatch",
            f"filen sier at den har {stated_display} bilag, men Myntos fant {len(transactions)}. "
            "Den kan være avkortet: last den ned på nytt",
            field="NumberOfEntries",
        )
    stated_debit = _decimal(reader.totals.get("TotalDebit"), "TotalDebit", field="TotalDebit")
    debit = sum(
        (line.amount for voucher in transactions for line in voucher.lines if line.amount > 0),
        ZERO,
    )
    # When SAF-T lines carry negative DebitAmount/CreditAmount (common on
    # reversals from Tripletex, Fiken, Visma, and PowerOffice), exporters write
    # TotalDebit either as the raw sum of DebitAmount elements or as the
    # normalized positive-debit sum. Accept either while still refusing truncated files.
    if stated_debit is not None and stated_debit not in {debit, raw_debit}:
        _fail_auditfile(
            "total_debit_mismatch",
            f"filen sier at bilagene har {stated_debit} i debet, men linjene summerer til {debit}. "
            "Den kan være avkortet: last den ned på nytt",
            field="TotalDebit",
        )
    return SaftEntries(balances=balances, transactions=tuple(transactions))


def read_entries_bytes(content: bytes) -> SaftEntries:
    """:func:`read_entries` for content already in memory."""
    return read_entries(io.BytesIO(content))

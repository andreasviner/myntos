"""Constants, dataclasses, and core voucher helpers for SAF-T voucher import."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from myntos.domain.arsoppgjor.findings import Finding, blocking
from myntos.domain.ledger.chart import IMPORT_VOUCHER_TYPE
from myntos.domain.mva.codes import Spesifikasjon
from myntos.saft.opening_import import AccountToAdd, PartyToAdd
from myntos.saft.reader import SourceLine, SourceTransaction

ZERO = Decimal("0.00")
VAT_SETTLEMENT_ACCOUNT = "2740"
_RATE = Decimal("0.000001")

#: How far each code's base may be rounded, when a line's codes share it out.
_BASE_ROUNDING = Decimal("0.01")

#: SAF-T's RecordID is 18 characters at most.
_RECORD_ID_LENGTH = 18

#: Tripletex's own codes for a standard code used with a spesifikasjon.
_SPESIFIKASJON_PREFIXES: tuple[tuple[str, Spesifikasjon], ...] = (
    ("UTTAK-", Spesifikasjon.UTTAK),
    ("UTTAK_", Spesifikasjon.UTTAK),
    ("TAP-", Spesifikasjon.TAP_PAA_KRAV),
    ("TAP_", Spesifikasjon.TAP_PAA_KRAV),
    ("JUST-", Spesifikasjon.JUSTERING),
    ("JUST_", Spesifikasjon.JUSTERING),
    ("TILB-", Spesifikasjon.TILBAKEFOERING),
    ("TILB_", Spesifikasjon.TILBAKEFOERING),
)

#: Standard codes that never reach a melding. On a line with no VAT they are
#: left off, since Myntos does not keep a code for each of them.
_SILENT_CODES = frozenset({"0", "7", "20", "21", "22"})

#: The most vouchers named in one finding; the rest are counted.
_NAMED = 5

#: A farm account id with NIBIO's department after the four digits, and
#: perhaps Tripletex's product code after that: ``291610``, ``145120512``.
_FARM_ACCOUNT = re.compile(r"^\d{4}(\d{2})(\d{3})?$")

#: What a product is called, from the account it sits on: «Lagerbeh.: Korn
#: (Hvete)» is «Hvete».
_PARENTHETICAL = re.compile(r"\(([^()]+)\)\s*$")


@dataclass(frozen=True)
class PlannedLine:
    record_id: str
    account_number: str
    description: str
    debit: Decimal
    credit: Decimal
    party_pk: int | None
    tax_code: str | None = None
    tax_rate: Decimal | None = None
    tax_base: Decimal | None = None
    debit_tax: Decimal | None = None
    credit_tax: Decimal | None = None
    spesifikasjon: str | None = None
    currency_code: str | None = None
    currency_amount: Decimal | None = None
    exchange_rate: Decimal | None = None
    #: ``(kind, value)``: ``("AVDELING", "20")``, ``("PRODUKT", "512")``.
    dimensions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class DimensionToAdd:
    """A value the vouchers carry that the company's dimensions do not have yet."""

    #: The dimension's code in Myntos: the company's own when it has a
    #: dimension of this kind, else the one to make it with (``AVDELING``).
    code: str
    #: Its name: the company's, or the one to make it with («Avdeling»).
    dimension_description: str
    #: The company's dimension the value goes in, or None when it has to be
    #: made first.
    dimension_id: int | None
    value: str
    description: str


@dataclass(frozen=True)
class PlannedVoucher:
    #: The number in Myntos's ``IMPORT`` journal.
    voucher_no: str
    #: The old program's own number for it.
    source_id: str
    on: date
    description: str
    document: str
    lines: tuple[PlannedLine, ...]
    #: ``importert``, or the settlement's type for a term the old program
    #: settled, so the year's VAT figures leave it out as they do Myntos's own.
    voucher_type: str = IMPORT_VOUCHER_TYPE

    @property
    def total(self) -> Decimal:
        return sum((line.debit for line in self.lines), ZERO)


@dataclass(frozen=True)
class MonthCount:
    month: int
    vouchers: int
    total: Decimal


@dataclass(frozen=True)
class ImportSource:
    software: str | None
    audit_file_version: str
    orgnr: str
    company_name: str
    start: date
    end: date


@dataclass(frozen=True)
class VoucherImport:
    """What posting the file would do, and what stops it."""

    source: ImportSource
    year: int
    #: The last day brought over: the request's ``til``, or the file's last.
    through: date
    vouchers: list[PlannedVoucher]
    #: Vouchers in the period that an earlier import already brought over.
    already_imported: int
    #: Vouchers dated after ``through``, left for a later import.
    later: int
    months: list[MonthCount]
    accounts_to_add: list[AccountToAdd]
    parties_to_add: list[PartyToAdd]
    findings: list[Finding]
    dimensions_to_add: list[DimensionToAdd] = field(default_factory=list)
    #: Number of voucher lines referencing each raw source ``AccountID`` in this file.
    source_line_counts: dict[str, int] = field(default_factory=dict)

    @property
    def postable(self) -> bool:
        return bool(self.vouchers) and not blocking(self.findings)

    @property
    def first_date(self) -> date | None:
        return min((v.on for v in self.vouchers), default=None)

    @property
    def last_date(self) -> date | None:
        return max((v.on for v in self.vouchers), default=None)

    @property
    def line_count(self) -> int:
        return sum(len(v.lines) for v in self.vouchers)


@dataclass(frozen=True)
class ImportedVouchers:
    posted: int
    first_voucher_no: str
    last_voucher_no: str
    first_date: date
    last_date: date


def voucher_number(
    transaction: SourceTransaction, on: date, *, include_journal: bool = False
) -> str:
    """``2026-240``, ``2026-K-240`` when journals collide, or ``2026-1-0109`` for a split part."""
    year = transaction.period_year or transaction.on.year
    if include_journal and transaction.journal_id:
        journal_tag = re.sub(r"[^A-Za-z0-9._-]", "", transaction.journal_id)[:12]
        number = (
            f"{year}-{journal_tag}-{transaction.transaction_id}"
            if journal_tag
            else f"{year}-{transaction.transaction_id}"
        )
    else:
        number = f"{year}-{transaction.transaction_id}"
    if on != transaction.on:
        number += f"-{on:%m%d}"
    return number[:64]


def _document(software: str | None, transaction: SourceTransaction) -> str:
    """Where the documentation is: «Tripletex bilag 240-2026». SAF-T allows 35 characters."""
    year = transaction.period_year or transaction.on.year
    reference = f"{(software or 'SAF-T')[:12]} bilag {transaction.transaction_id}-{year}"
    return reference if len(reference) <= 35 else reference[-35:]


def parts_by_date(transaction: SourceTransaction) -> dict[date, list[SourceLine]]:
    """The voucher's lines per date, or all of them on one date when the dates do not balance."""
    parts: dict[date, list[SourceLine]] = defaultdict(list)
    for line in transaction.lines:
        parts[line.on].append(line)
    if len(parts) > 1 and any(
        sum((line.amount for line in lines), ZERO) != ZERO for lines in parts.values()
    ):
        return {transaction.posted_on or transaction.on: list(transaction.lines)}
    return dict(parts)


def _settles_vat(lines: Sequence[PlannedLine], vat_accounts: set[str]) -> bool:
    """A filed term's settlement: the VAT accounts moved onto 2740, and nothing else but øre.

    Tripletex's «Mva-melding, Januar - Februar» is 2700 and 2710 against 2740,
    with the return's rounding to whole kroner on 7740. The payment that
    follows is the bank against 2740, which is not one.

    The rounding may be up to a krone for each line it settles, not a krone in
    all: the old melding took each post in whole kroner, and Fiken's settlement
    of a term with two input VAT lines (223.50 and 70.93, taken as 223 and 70)
    put 1.43 on 7740. Dated on the term's last day, it then counted as the
    term's VAT and the VAT page put the whole payable amount down as a
    difference against the accounts.
    """
    if any(line.tax_code is not None for line in lines):
        return False
    on_vat = [line.account_number for line in lines if line.account_number in vat_accounts]
    others = [line for line in lines if line.account_number not in vat_accounts]
    settled = [number for number in on_vat if number != VAT_SETTLEMENT_ACCOUNT]
    return (
        VAT_SETTLEMENT_ACCOUNT in on_vat
        and bool(settled)
        and sum((line.debit + line.credit for line in others), ZERO) < len(settled)
    )


def _record_id(line: SourceLine, index: int, part: int, taken: set[str]) -> str:
    """The file's RecordID, with ``-2`` for the line's second code; else the line's place."""
    suffix = f"-{part + 1}" if part else ""
    candidate = f"{index}{suffix}"
    if line.record_id:
        own = f"{line.record_id}{suffix}"
        if len(own) <= _RECORD_ID_LENGTH and own not in taken:
            candidate = own
    taken.add(candidate)
    return candidate


def _shared(total: Decimal, parts: Sequence[Decimal]) -> list[Decimal]:
    """``total`` split as ``parts`` split their sum, to the øre, the rounding on the largest."""
    if not parts:
        return []
    whole = sum((abs(part) for part in parts), ZERO)
    if whole == ZERO or not total.is_finite() or not whole.is_finite():
        return [ZERO] * len(parts)
    try:
        shares = [(total * abs(part) / whole).quantize(ZERO) for part in parts]
    except InvalidOperation:
        return [ZERO] * len(parts)
    largest = max(range(len(parts)), key=lambda index: abs(parts[index]))
    shares[largest] += total - sum(shares, ZERO)
    return shares

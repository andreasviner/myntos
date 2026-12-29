"""Data structures, limits, and stream protocols for reading SAF-T Financial files."""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal, Protocol

ZERO = Decimal("0.00")

#: The most of the file read before ``GeneralLedgerEntries``. Master data is
#: accounts, customers and suppliers: a farm's is a few megabytes with every
#: one of Tripletex's 2 437 accounts in it. Sixty-four megabytes is a company
#: with tens of thousands of customers, and past that a browser upload is not
#: how the move should be made.
MAX_HEAD_BYTES = 64 * 1024 * 1024

#: The largest upload the route accepts, compressed or not. Altinn takes 200 MB
#: per attachment of a SAF-T delivery, so no conforming file is larger.
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

#: The most XML read in all when the vouchers are read too, decompressed. A ZIP
#: within the upload limit can unpack to far more than this; the ceiling is
#: what stops one from being unpacked without end.
MAX_DOCUMENT_BYTES = 1024 * 1024 * 1024

#: The most voucher lines one file may carry into an import. A farm writes
#: about two thousand a year and a busy shop a few hundred thousand, which is
#: past what one request should post; such a move is made a period at a time.
MAX_LINES = 300_000

#: The most ``<Transaction>`` blocks one file may carry (guards against
#: adversarial ZIPs packed with millions of line-less ``<Transaction>`` tags).
MAX_TRANSACTIONS = 150_000

#: The highest split-part total treated as a Skatteetaten multi-part suffix.
#: Altinn's RF-1363 allows at most 10 attachments, so 50 gives generous headroom
#: for unusually large exports while rejecting 4-digit years (``2024``),
#: 8-digit dates (``20261216``), 9-digit orgnrs, and 14-digit timestamps
#: (``20261216112507``; Conta exports ``…_<orgnr>_<yyyymmddhhmmss>.xml``).
MAX_SPLIT_PARTS = 50

_CHUNK = 1024 * 1024
_ZIP_MAGIC = b"PK\x03\x04"
#: How much of an XML file in a ZIP is read to see whether it is a SAF-T file.
#: The document element comes after at most a declaration and a comment.
_SNIFF_BYTES = 64 * 1024
_DIGITS = re.compile(r"\D")

PartyKind = Literal["kunde", "leverandor"]


class Readable(Protocol):
    """What the parser needs of a stream: bytes, read forward. A gzip stream is one."""

    def read(self, size: int = -1, /) -> bytes: ...


class ZipMemberTooLargeError(ValueError):
    """Raised when a ZIP member decompresses past its actual byte budget."""


@dataclass(frozen=True)
class NestedSaftMember:
    """A SAF-T XML stored inside a nested ``.zip`` member of an outer export archive.

    Visma eAccounting's complete export («Eksport av firma og regnskapsdata»)
    and some agency backup ZIPs place one SAF-T ``.zip`` per financial year
    inside an outer archive alongside voucher PDFs.
    """

    outer: zipfile.ZipInfo
    inner_name: str
    display_name: str
    uncompressed_size: int


@dataclass(frozen=True)
class SourceBankAccount:
    """One company bank account declared in SAF-T ``Header/Company/BankAccount``."""

    #: Digits-only BBAN or IBAN digits from ``BankAccountNumber`` / ``IBANNumber``.
    account_number: str
    name: str | None = None
    #: Optional ``GeneralLedgerAccountID`` tying this physical bank account to a GL account.
    gl_account_id: str | None = None


@dataclass(frozen=True)
class SourceAccount:
    """One account in the file, with its balances signed debit-positive."""

    account_id: str
    description: str
    grouping_category: str | None
    grouping_code: str | None
    opening: Decimal
    closing: Decimal


@dataclass(frozen=True)
class SourceParty:
    """One customer or supplier's balance on one balance account."""

    kind: PartyKind
    party_id: str
    name: str
    orgnr: str | None
    account_id: str
    opening: Decimal
    closing: Decimal
    address_line: str | None
    postal_code: str | None
    city: str | None


@dataclass(frozen=True)
class PartyRecord:
    """A customer or supplier as the master data names it, with or without a balance."""

    kind: PartyKind
    party_id: str
    name: str
    orgnr: str | None
    address_line: str | None
    postal_code: str | None
    city: str | None


@dataclass(frozen=True)
class AnalysisRecord:
    """One value in the file's ``AnalysisTypeTable``: avdeling 20, «Jordbruk»."""

    #: The file's own code for the dimension (Tripletex writes ``A``).
    analysis_type: str
    #: What the file calls the dimension («Avdeling»), which is how Myntos
    #: recognises it: the one-letter codes are each program's own.
    type_description: str
    analysis_id: str
    description: str


@dataclass(frozen=True)
class SaftBalances:
    """What the head of a SAF-T file says about one company's year."""

    audit_file_version: str
    software: str | None
    orgnr: str
    company_name: str
    start: date
    end: date
    #: The company's own bank account numbers, digits only, from the header.
    bank_accounts: tuple[str, ...]
    accounts: tuple[SourceAccount, ...]
    parties: tuple[SourceParty, ...]
    #: Every customer and supplier in the master data. ``parties`` holds only
    #: the balances; a supplier first used this year has none and is here.
    register: tuple[PartyRecord, ...] = ()
    #: The file's own VAT codes and the standard code each stands for
    #: (``TaxTable``): Tripletex writes ``UTTAK-3`` for code 3 on a withdrawal.
    tax_codes: dict[str, str] | None = None
    #: The dimensions and their values (``AnalysisTypeTable``). Tripletex
    #: writes its avdelinger here, and beside them its voucher types and its
    #: employees by name, which is why the import picks among them.
    analysis: tuple[AnalysisRecord, ...] = ()
    #: ``Header/SoftwareID``, e.g. ``Visma eAccounting`` or ``PowerOffice Go``,
    #: used alongside ``software`` (``SoftwareCompanyName``) to identify the
    #: source accounting program when a vendor ships several products.
    software_id: str | None = None
    #: Structured ``Header/Company/BankAccount`` entries carrying optional
    #: ``BankAccountName`` and ``GeneralLedgerAccountID`` beside the digits in
    #: :attr:`bank_accounts`.
    bank_account_details: tuple[SourceBankAccount, ...] = ()


@dataclass(frozen=True)
class SourceAnalysis:
    """A line's ``Analysis``: which value of which dimension it belongs to."""

    analysis_type: str
    analysis_id: str
    #: ``DebitAnalysisAmount`` or ``CreditAnalysisAmount``, unsigned, or None
    #: when the file gives none. Not trusted for the side: Tripletex writes a
    #: debit analysis amount on a credit line.
    amount: Decimal | None


@dataclass(frozen=True)
class SourceTax:
    """A line's ``TaxInformation``, amounts as the file has them."""

    code: str
    percentage: Decimal
    base: Decimal
    debit_tax: Decimal
    credit_tax: Decimal


@dataclass(frozen=True)
class SourceLine:
    """One voucher line, signed debit-positive."""

    record_id: str
    account_id: str
    description: str
    amount: Decimal
    #: The line's own date (``ValueDate``), which is not always the voucher's:
    #: Tripletex adds an invoice's payment to the invoice's voucher, dated the
    #: day it was paid.
    on: date
    party_kind: PartyKind | None
    party_id: str | None
    taxes: tuple[SourceTax, ...]
    currency_code: str | None = None
    currency_amount: Decimal | None = None
    exchange_rate: Decimal | None = None
    analysis: tuple[SourceAnalysis, ...] = ()


@dataclass(frozen=True)
class SourceTransaction:
    """One voucher as the old program numbered and dated it."""

    transaction_id: str
    #: ``PeriodYear``: the year the old program numbers the voucher in. A 2025
    #: invoice paid in January is in the 2026 file with only its payment lines,
    #: under its 2025 number.
    period_year: int | None
    on: date
    posted_on: date | None
    description: str
    voucher_type: str | None
    lines: tuple[SourceLine, ...]
    #: ``Journal/JournalID`` the transaction sat in (e.g. ``K`` or ``L`` in
    #: Visma eAccounting), needed when different journals reuse ``TransactionID``.
    journal_id: str | None = None


@dataclass(frozen=True)
class SaftEntries:
    """The head of the file and every voucher in it."""

    balances: SaftBalances
    transactions: tuple[SourceTransaction, ...]

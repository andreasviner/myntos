"""Constants, result dataclasses, and VAT/currency validators for customs declarations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from myntos.domain.ledger import posting
from myntos.domain.skatt_ekstra._common import check_money
from myntos.domain.skatt_ekstra.errors import InvalidCustomsDeclarationError
from myntos.domain.skatt_ekstra.models import CUSTOMS_MVA_CODES

CUSTOMS_RATES: dict[str, Decimal] = {
    "81": Decimal("0.25"),
    "82": Decimal("0.25"),
    "83": Decimal("0.15"),
    "84": Decimal("0.15"),
    "85": Decimal("0.00"),
}

DEDUCTIBLE_CUSTOMS_CODES: frozenset[str] = frozenset({"81", "83"})

CUSTOMS_VOUCHER_TYPE = "tolldeklarasjon"

# No voucher stands for these, so the basis can be corrected and the declaration booked. A
# reversed declaration keeps its row, because its number can only be registered once.
UNBOOKED_CUSTOMS_STATUSES: frozenset[str] = frozenset({"registrert", "reversert"})

MAX_CUSTOMS_ZIP_ENTRIES = 20
MAX_CUSTOMS_ZIP_RAW_ENTRIES = 2_000  # Central-directory cap blocking junk/directory entry floods
MAX_CUSTOMS_ZIP_ENTRY_BYTES = 10 * 1024 * 1024  # 10 MB per extracted file
MAX_CUSTOMS_ZIP_TOTAL_BYTES = 20 * 1024 * 1024  # 20 MB total uncompressed
MAX_ALTINN_CORRESPONDENCES_PER_PULL = 24
MAX_ALTINN_PULL_SPAN_DAYS = 366

_ZIP_MAGIC_PREFIXES = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_ZIP_JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
_CUSTOMS_DATA_EXTENSIONS = frozenset({".xml", ".csv"})
_ZIP_CHUNK_SIZE = 64 * 1024

_ITEM_TAGS = frozenset({"varelinje", "varepost", "goodsitem"})
_PARTY_SKIP_ORGNR_TAGS = frozenset(
    {
        "avsender",
        "leverandor",
        "leverandoer",
        "supplier",
        "sender",
        "eksportor",
        "eksporter",
        "speditoer",
        "speditor",
        "deklarant",
        "declarant",
    }
)
_EXPORT_PROCEDURE_PREFIXES = ("10", "11", "21", "22", "23", "31")
_EXPORT_KEYWORDS = ("utforsel", "utfoersel", "eksport", "export")
_ISO_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_PUBLISHED_ATTACHMENT_STATUSES = frozenset({"", "published", "downloaded", "read", "confirmed"})

_ORE = Decimal("0.01")
_MISSING = object()

AltinnCustomsStatusCode = Literal[
    "klar",
    "mangler_orgnr",
    "ikke_konfigurert",
    "mangler_systembruker",
    "mangler_ressurs",
]


@dataclass(frozen=True)
class ParsedCustomsRow:
    """One import declaration parsed from a Tolletaten XML or CSV file."""

    row_number: int
    declaration_number: str
    declaration_date: date
    supplier_name: str
    currency: str
    customs_value_nok: Decimal
    mva_code: str
    vat_amount_nok: Decimal
    freight_duty_nok: Decimal
    # The share of ``freight_duty_nok`` that is duty and charges; ``None`` when the file mixes them.
    import_charges_nok: Decimal | None
    # ``None`` until that share is known, unless the file gave the whole basis.
    vat_basis_nok: Decimal | None
    vat_basis_given: bool
    note: str = ""
    # Tolletaten's overview counts the import VAT paid at the border among the charges of a
    # company that was not VAT-registered on the date.
    charges_include_vat_if_unregistered: bool = False


@dataclass(frozen=True)
class _SkippedCustomsRow:
    """A parsed row intentionally skipped (export, a correction, goods in a customs warehouse)."""

    row_number: int
    declaration_number: str
    status: str
    message: str


@dataclass(frozen=True)
class CustomsImportRowResult:
    """Validation or import outcome for one parsed row."""

    row_number: int
    declaration_number: str
    # "imported" | "preview" | "skipped_duplicate" | "skipped_export" | "skipped_correction"
    # | "skipped_other" | "error"
    status: str
    message: str
    declaration_id: int | None = None
    mva_code: str | None = None
    customs_value_nok: Decimal | None = None
    vat_amount_nok: Decimal | None = None
    freight_duty_nok: Decimal | None = None
    import_charges_nok: Decimal | None = None
    vat_basis_nok: Decimal | None = None


@dataclass(frozen=True)
class CustomsImportResult:
    """Summary of a Tolletaten XML, CSV, or ZIP import or dry-run preview."""

    source_format: str  # "xml" | "csv" | "zip"
    dry_run: bool
    total_rows: int
    imported_count: int
    skipped_count: int
    error_count: int
    rows: tuple[CustomsImportRowResult, ...]


@dataclass(frozen=True)
class AltinnCustomsStatus:
    """Read-only availability status for live Tolletaten TVINN pull via Altinn."""

    available: bool
    status: AltinnCustomsStatusCode
    status_message: str
    resource_id: str
    altinn_inbox_url: str


@dataclass(frozen=True)
class AltinnCorrespondencePullSummary:
    """Per-correspondence outcome during a Tolletaten Altinn pull."""

    correspondence_id: str
    published_at: datetime | None
    title: str
    attachment_names: tuple[str, ...]
    imported_count: int
    skipped_count: int
    error_count: int
    note: str | None = None


@dataclass(frozen=True)
class AltinnCustomsPullResult:
    """Structured result of pulling Tolletaten Deklarasjonsoversikt from Altinn."""

    available: bool
    status: str
    status_message: str
    dry_run: bool
    from_date: date
    to_date: date
    correspondences_found: int
    correspondences_checked: int
    correspondences: tuple[AltinnCorrespondencePullSummary, ...]
    total_rows: int
    imported_count: int
    skipped_count: int
    error_count: int
    rows: tuple[CustomsImportRowResult, ...]
    altinn_inbox_url: str


def validate_customs_code(code: str) -> str:
    """Validate SAF-T import VAT code (81-85)."""
    cleaned = code.strip()
    if cleaned not in CUSTOMS_RATES:
        allowed = ", ".join(CUSTOMS_MVA_CODES)
        raise InvalidCustomsDeclarationError(
            f"ugyldig mva-kode for tolldeklarasjon: {code!r}. Gyldige koder er {allowed}"
        )
    return cleaned


def compute_customs_vat(vat_basis_nok: Decimal, mva_code: str) -> Decimal:
    """Compute import VAT in NOK rounded to whole øre from the VAT basis and code 81-85."""
    checked_code = validate_customs_code(mva_code)
    try:
        checked_basis = check_money(vat_basis_nok, field_name="mva-grunnlaget", allow_zero=False)
    except ValueError as error:
        raise InvalidCustomsDeclarationError(str(error)) from error
    rate = CUSTOMS_RATES[checked_code]
    return posting.compute_tax(checked_basis, rate)


def _validate_currency(currency: str) -> str:
    cleaned = currency.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise InvalidCustomsDeclarationError(
            f"valutakode må være tre bokstaver (f.eks. NOK, EUR, USD), ikke {currency!r}"
        )
    return cleaned

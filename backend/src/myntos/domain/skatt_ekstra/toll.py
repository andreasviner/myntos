"""Customs declarations (tolldeklarasjoner) and reverse-charge import VAT (codes 81-85).

Norwegian VAT-registered businesses self-assess import VAT on their MVA-melding
(merverdiavgiftsloven § 11-1 annet ledd) based on Tolletaten's customs
declarations rather than paying VAT at the border:

- ``81``: 25 % import of goods with right to deduct (nets to 0, reported twice)
- ``82``: 25 % import of goods without right to deduct (owed, booked as cost)
- ``83``: 15 % import of goods (food) with right to deduct
- ``84``: 15 % import of goods (food) without right to deduct
- ``85``: 0 % import of VAT-exempt goods (reported with basis, 0 VAT)

Declarations can be entered manually, uploaded as Tolletaten XML/CSV/ZIP files,
or pulled live from Altinn 3 Correspondence API (``deklarasjonsoversikt-altinn3``)
using the company's approved Altinn 3 systembruker. Pulled and imported rows
always start in status ``registrert`` and are never auto-booked into the ledger.

Booking posts a balanced ``BILAG`` voucher using a memo cost-account basis pair
(so the foreign supplier invoice is not double-counted in cost of goods) with
SAF-T ``TaxInformation`` on the debit basis line and reverse-charge postings to
``2711`` (deductible input import VAT) and ``2700`` (output import VAT), ensuring
exact agreement between the ledger, ``MVA-melding``, and VAT reconciliation.
"""

from __future__ import annotations

import io
import logging
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Literal

from sqlalchemy import extract, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.auth.maskinporten.client import MaskinportenError
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.bank import camt
from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.ledger import period_locks, posting, vatstatus
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import OUTPUT_VAT_ACCOUNT
from myntos.domain.ledger.errors import InactiveAccountError
from myntos.domain.ledger.models import Account, Company, Transaction, TransactionLine
from myntos.domain.mva.errors import NotVatRegisteredError
from myntos.domain.skatt_ekstra._common import (
    ZERO,
    check_money,
    ensure_bilag_journal,
    ensure_import_vat_account,
    parse_csv_rows,
    parse_decimal_text,
)
from myntos.domain.skatt_ekstra.errors import (
    CustomsAltinnRemoteError,
    CustomsDeclarationNotFoundError,
    CustomsDeclarationStateError,
    DuplicateCustomsDeclarationError,
    InvalidCustomsDeclarationError,
)
from myntos.domain.skatt_ekstra.models import (
    CUSTOMS_MVA_CODES,
    CUSTOMS_STATUSES,
    CustomsDeclaration,
)
from myntos.integrations.altinn import correspondence
from myntos.integrations.altinn import tokens as altinn_tokens

logger = logging.getLogger(__name__)

CUSTOMS_RATES: dict[str, Decimal] = {
    "81": Decimal("0.25"),
    "82": Decimal("0.25"),
    "83": Decimal("0.15"),
    "84": Decimal("0.15"),
    "85": Decimal("0.00"),
}

DEDUCTIBLE_CUSTOMS_CODES: frozenset[str] = frozenset({"81", "83"})

CUSTOMS_VOUCHER_TYPE = "tolldeklarasjon"

MAX_CUSTOMS_ZIP_ENTRIES = 20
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


@dataclass(frozen=True)
class _SkippedCustomsRow:
    """A parsed row intentionally skipped (for example export / utførsel)."""

    row_number: int
    declaration_number: str
    status: str
    message: str


@dataclass(frozen=True)
class CustomsImportRowResult:
    """Validation or import outcome for one parsed row."""

    row_number: int
    declaration_number: str
    status: str  # "imported" | "preview" | "skipped_duplicate" | "skipped_export" | "error"
    message: str
    declaration_id: int | None = None
    mva_code: str | None = None
    customs_value_nok: Decimal | None = None
    vat_amount_nok: Decimal | None = None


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


def compute_customs_vat(customs_value_nok: Decimal, mva_code: str) -> Decimal:
    """Compute import VAT in NOK rounded to whole øre from customs value and code 81-85."""
    checked_code = validate_customs_code(mva_code)
    try:
        checked_value = check_money(customs_value_nok, field_name="tollverdi", allow_zero=False)
    except ValueError as error:
        raise InvalidCustomsDeclarationError(str(error)) from error
    rate = CUSTOMS_RATES[checked_code]
    return posting.compute_tax(checked_value, rate)


def _validate_currency(currency: str) -> str:
    cleaned = currency.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise InvalidCustomsDeclarationError(
            f"valutakode må være tre bokstaver (f.eks. NOK, EUR, USD), ikke {currency!r}"
        )
    return cleaned


async def list_declarations(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
    status: str | None = None,
) -> list[CustomsDeclaration]:
    """List customs declarations strictly scoped to ``company``."""
    query = select(CustomsDeclaration).where(CustomsDeclaration.company_id == company.id)
    if year is not None:
        query = query.where(extract("year", CustomsDeclaration.declaration_date) == year)
    if status is not None and status.strip():
        cleaned_status = status.strip()
        if cleaned_status not in CUSTOMS_STATUSES:
            raise InvalidCustomsDeclarationError(f"ugyldig statusfilter: {status!r}")
        query = query.where(CustomsDeclaration.status == cleaned_status)
    rows = await db.scalars(
        query.order_by(CustomsDeclaration.declaration_date.desc(), CustomsDeclaration.id.desc())
    )
    return list(rows)


async def get_declaration(
    db: AsyncSession, *, company: Company, declaration_id: int
) -> CustomsDeclaration:
    """Fetch one customs declaration belonging to ``company``, or 404."""
    row = await db.scalar(
        select(CustomsDeclaration).where(
            CustomsDeclaration.id == declaration_id,
            CustomsDeclaration.company_id == company.id,
        )
    )
    if row is None:
        raise CustomsDeclarationNotFoundError("finner ikke tolldeklarasjonen")
    return row


async def create_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_number: str,
    declaration_date: date,
    supplier_name: str,
    currency: str = "NOK",
    customs_value_nok: Decimal,
    mva_code: str,
    freight_duty_nok: Decimal = ZERO,
    created_by_user_id: int | None = None,
) -> CustomsDeclaration:
    """Register a manual customs declaration before booking its import VAT voucher."""
    cleaned_number = declaration_number.strip()
    if not cleaned_number:
        raise InvalidCustomsDeclarationError("deklarasjonsnummer kan ikke være tomt")
    cleaned_supplier = supplier_name.strip()
    if not cleaned_supplier:
        raise InvalidCustomsDeclarationError("leverandørnavn kan ikke være tomt")
    checked_currency = _validate_currency(currency)
    checked_code = validate_customs_code(mva_code)
    try:
        checked_value = check_money(customs_value_nok, field_name="tollverdi", allow_zero=False)
        checked_freight = check_money(freight_duty_nok, field_name="frakt og toll", allow_zero=True)
    except ValueError as error:
        raise InvalidCustomsDeclarationError(str(error)) from error

    vat_amount = compute_customs_vat(checked_value, checked_code)
    row = CustomsDeclaration(
        company_id=company.id,
        declaration_number=cleaned_number[:64],
        declaration_date=declaration_date,
        supplier_name=cleaned_supplier[:255],
        currency=checked_currency,
        customs_value_nok=checked_value,
        mva_code=checked_code,
        vat_amount_nok=vat_amount,
        freight_duty_nok=checked_freight,
        status="registrert",
        transaction_pk=None,
        created_by_user_id=created_by_user_id,
        created_at=utc_now(),
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DuplicateCustomsDeclarationError(
            f"tolldeklarasjon {cleaned_number!r} er allerede registrert for dette selskapet"
        ) from error
    return row


# --- Tolletaten XML / CSV / ZIP parsing helpers ---------------------------------


def _normalize_norwegian(text: str) -> str:
    return text.strip().lower().replace("æ", "ae").replace("ø", "o").replace("å", "a")


def _parse_date_text(raw: str) -> date | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if len(cleaned) > 10 and _ISO_TIMESTAMP_RE.match(cleaned):
        iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        try:
            return datetime.fromisoformat(iso_candidate).date()
        except ValueError:
            try:
                return date.fromisoformat(cleaned[:10])
            except ValueError:
                return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y%m%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _local_tag(tag: str) -> str:
    name = tag.split("}", 1)[1] if "}" in tag else tag
    return _normalize_norwegian(name)


def _iter_header_nodes(element: ET.Element, *, skip_tags: frozenset[str]) -> Iterable[ET.Element]:
    """Depth-first walk of ``element`` descendants, pruning subtrees in ``skip_tags``."""
    stack: list[ET.Element] = list(reversed(list(element)))
    while stack:
        node = stack.pop()
        if _local_tag(node.tag) in skip_tags:
            continue
        yield node
        children = list(node)
        if children:
            stack.extend(reversed(children))


def _child_text(element: ET.Element, *candidates: str) -> str:
    """Return text of the highest-priority matching descendant tag in ``element``."""
    by_tag: dict[str, str] = {}
    wanted = {_normalize_norwegian(c) for c in candidates}
    for child in element.iter():
        if child is element:
            continue
        tag = _local_tag(child.tag)
        if tag in wanted and tag not in by_tag and child.text and child.text.strip():
            by_tag[tag] = child.text.strip()
    for candidate in candidates:
        val = by_tag.get(_normalize_norwegian(candidate))
        if val:
            return val
    return ""


def _header_text(
    element: ET.Element,
    *candidates: str,
    skip_tags: frozenset[str] = _ITEM_TAGS,
) -> str:
    """Priority search across header descendants (excluding ``skip_tags`` subtrees)."""
    by_tag: dict[str, str] = {}
    wanted = {_normalize_norwegian(c) for c in candidates}
    for child in _iter_header_nodes(element, skip_tags=skip_tags):
        tag = _local_tag(child.tag)
        if tag in wanted and tag not in by_tag and child.text and child.text.strip():
            by_tag[tag] = child.text.strip()
    for candidate in candidates:
        val = by_tag.get(_normalize_norwegian(candidate))
        if val:
            return val
    return ""


def _header_party_name(element: ET.Element, *candidates: str) -> str:
    """Extract a party/supplier name from either direct text or nested ``<Navn>``/``<Name>``."""
    by_tag: dict[str, str] = {}
    wanted = {_normalize_norwegian(c) for c in candidates}
    for child in _iter_header_nodes(element, skip_tags=_ITEM_TAGS):
        tag = _local_tag(child.tag)
        if tag not in wanted or tag in by_tag:
            continue
        if child.text and child.text.strip():
            by_tag[tag] = child.text.strip()
            continue
        nested = _child_text(child, "navn", "name", "firmanavn")
        if nested:
            by_tag[tag] = nested
    for candidate in candidates:
        val = by_tag.get(_normalize_norwegian(candidate))
        if val:
            return val
    return ""


def _header_all_texts(
    element: ET.Element,
    tag_name: str,
    *,
    skip_tags: frozenset[str] = _ITEM_TAGS,
) -> list[str]:
    target = _normalize_norwegian(tag_name)
    found: list[str] = []
    for child in _iter_header_nodes(element, skip_tags=skip_tags):
        if _local_tag(child.tag) == target and child.text and child.text.strip():
            found.append(child.text.strip())
    return found


def _direct_or_header_type_values(element: ET.Element) -> tuple[list[str], list[str]]:
    """Collect declaration direction/type strings and procedure code strings from ``element``."""
    type_tags = frozenset({"deklarasjonstype", "ekspedisjonstype", "retning", "trafikkretning"})
    proc_tags = frozenset({"prosedyre", "prosedyrekode"})
    header_wrappers = frozenset({"hode", "header", "deklarasjonshode"})

    type_values: list[str] = []
    proc_values: list[str] = []

    for child in element:
        tag = _local_tag(child.tag)
        text = (child.text or "").strip()
        if tag == "type" and text:
            type_values.append(text)
        elif tag in header_wrappers:
            for sub in child:
                if _local_tag(sub.tag) == "type" and sub.text and sub.text.strip():
                    type_values.append(sub.text.strip())

    for child in _iter_header_nodes(element, skip_tags=_ITEM_TAGS):
        tag = _local_tag(child.tag)
        text = (child.text or "").strip()
        if not text:
            continue
        if tag in type_tags:
            type_values.append(text)
        elif tag in proc_tags:
            proc_values.append(text)

    # Procedure codes in some TVINN files sit on the first goods item.
    if not proc_values:
        for item in _item_elements(element):
            proc = _child_text(item, "prosedyrekode", "prosedyre")
            if proc:
                proc_values.append(proc)
                break

    return type_values, proc_values


def _is_export_procedure_code(raw: str) -> bool:
    norm = _normalize_norwegian(raw)
    if not norm:
        return False
    first_token = norm.split()[0].strip("-./")
    if (
        first_token.isdigit()
        and len(first_token) >= 2
        and first_token.startswith(_EXPORT_PROCEDURE_PREFIXES)
    ):
        return True
    compact = re.sub(r"[\s.-]+", "", norm)
    return (
        compact.isdigit()
        and 2 <= len(compact) <= 6
        and compact.startswith(_EXPORT_PROCEDURE_PREFIXES)
    )


def _is_export_declaration(type_values: Iterable[str], procedure_values: Iterable[str]) -> bool:
    """Return True for export (utførsel) declarations that carry no Norwegian import VAT."""
    for raw in type_values:
        norm = _normalize_norwegian(raw)
        if not norm:
            continue
        if norm == "ex" or norm.startswith(("ex ", "ex-", "ex/")):
            return True
        if any(keyword in norm for keyword in _EXPORT_KEYWORDS):
            return True
        if _is_export_procedure_code(norm):
            return True
    for raw in procedure_values:
        norm = _normalize_norwegian(raw)
        if not norm:
            continue
        if any(keyword in norm for keyword in _EXPORT_KEYWORDS):
            return True
        if _is_export_procedure_code(norm):
            return True
    return False


def _normalize_orgnr_value(raw: str) -> str | None:
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    if cleaned.startswith("URN:ALTINN:ORGANIZATION:IDENTIFIER-NO:"):
        cleaned = cleaned[len("URN:ALTINN:ORGANIZATION:IDENTIFIER-NO:") :]
    if cleaned.startswith("0192:"):
        cleaned = cleaned[5:]
    if cleaned.startswith("NO"):
        cleaned = cleaned[2:]
    if cleaned.endswith("MVA"):
        cleaned = cleaned[:-3]
    digits = "".join(cleaned.split())
    if len(digits) == 9 and digits.isdigit():
        return digits
    return None


def _extract_importer_orgnr(element: ET.Element, *, skip_tags: frozenset[str]) -> str | None:
    """Read optional company/importer orgnr while ignoring foreign sender/declarant subtrees."""
    raw = _header_text(
        element,
        "importororgnr",
        "importoerorgnr",
        "mottakerorgnr",
        "organisasjonsnummer",
        "orgnr",
        skip_tags=skip_tags,
    )
    return _normalize_orgnr_value(raw) if raw else None


def _item_elements(node: ET.Element) -> list[ET.Element]:
    """Top-level goods item elements (``<vareLinje>`` / ``<varepost>`` / ``<goodsItem>``)."""
    found: list[ET.Element] = []
    stack: list[ET.Element] = list(reversed(list(node)))
    while stack:
        current = stack.pop()
        if _local_tag(current.tag) in _ITEM_TAGS:
            found.append(current)
            continue
        children = list(current)
        if children:
            stack.extend(reversed(children))
    return found


def _extract_xml_customs_value(node: ET.Element) -> Decimal | None:
    """Read header MVA/customs basis or sum item-level statistical/customs values."""
    header_raw = _header_text(
        node,
        "mvagrunnlag",
        "avgiftsgrunnlag",
        "beregningsgrunnlag",
        "tollverdi",
        "tollverdinok",
        "statistiskverdi",
        "customsvalue",
        "grunnlag",
    )
    if header_raw:
        return parse_decimal_text(header_raw, max_decimals=2)

    items = _item_elements(node)
    if not items:
        return None

    total = ZERO
    matched_any = False
    for item in items:
        item_raw = _child_text(
            item,
            "mvagrunnlag",
            "avgiftsgrunnlag",
            "beregningsgrunnlag",
            "statistiskverdi",
            "tollverdi",
            "tollverdinok",
            "vareverdi",
            "customsvalue",
            "grunnlag",
        )
        if not item_raw:
            continue
        parsed_item = parse_decimal_text(item_raw, max_decimals=2)
        if parsed_item is None or parsed_item < ZERO:
            return None
        total += parsed_item
        matched_any = True
    return total if matched_any else None


def _sum_decimal_texts(raw_values: list[str]) -> Decimal | None:
    total = ZERO
    for raw in raw_values:
        val = parse_decimal_text(raw, max_decimals=2)
        if val is None or val < ZERO:
            return None
        total += val
    return total


def _extract_scope_freight_duty(
    scope: ET.Element, *, skip_tags: frozenset[str]
) -> Decimal | None | object:
    """Extract duty + excise in ``scope`` without double-counting summary vs nested tags.

    Returns ``_MISSING`` when no duty/excise tags exist in ``scope``, ``None``
    when a tag exists with an invalid/negative amount, or the exact ``Decimal``.
    """
    summary_raw = _header_text(
        scope,
        "fraktogtoll",
        "frakt_toll_nok",
        "freightduty",
        "sumavgift",
        skip_tags=skip_tags,
    )
    if summary_raw:
        parsed_summary = parse_decimal_text(summary_raw, max_decimals=2)
        if parsed_summary is None or parsed_summary < ZERO:
            return None
        return parsed_summary

    found_any = False
    total = ZERO

    for duty_tag in ("tollavgift", "tollbelop", "tollbeloep", "toll"):
        duty_texts = _header_all_texts(scope, duty_tag, skip_tags=skip_tags)
        if duty_texts:
            duty_sum = _sum_decimal_texts(duty_texts)
            if duty_sum is None:
                return None
            total += duty_sum
            found_any = True
            break

    excise_plural = _header_all_texts(scope, "saeravgifter", skip_tags=skip_tags)
    if excise_plural:
        excise_sum = _sum_decimal_texts(excise_plural)
        if excise_sum is None:
            return None
        total += excise_sum
        found_any = True
    else:
        for excise_tag in ("saeravgift", "saravgift"):
            excise_texts = _header_all_texts(scope, excise_tag, skip_tags=skip_tags)
            if excise_texts:
                excise_sum = _sum_decimal_texts(excise_texts)
                if excise_sum is None:
                    return None
                total += excise_sum
                found_any = True
                break

    return total if found_any else _MISSING


def _extract_xml_freight_duty(node: ET.Element) -> Decimal | None:
    """Read header duty/excise or sum across goods items without double-counting."""
    header_result = _extract_scope_freight_duty(node, skip_tags=_ITEM_TAGS)
    if header_result is None or isinstance(header_result, Decimal):
        return header_result

    items = _item_elements(node)
    if not items:
        return ZERO

    total = ZERO
    for item in items:
        item_result = _extract_scope_freight_duty(item, skip_tags=frozenset())
        if item_result is None:
            return None
        if isinstance(item_result, Decimal):
            total += item_result
    return total


def _resolve_mva_code_hint(raw_code: str, raw_rate: str, default_code: str) -> str:
    code = raw_code.strip()
    if code in CUSTOMS_RATES:
        return code
    rate_clean = raw_rate.strip().replace("%", "").replace(",", ".")
    if rate_clean in {"25", "25.0", "25.00", "0.25"}:
        return "81"
    if rate_clean in {"15", "15.0", "15.00", "0.15"}:
        return "83"
    if rate_clean in {"0", "0.0", "0.00"}:
        return "85"
    return default_code


def _extract_xml_declaration_number(node: ET.Element) -> str:
    decl_no = _header_text(
        node,
        "deklarasjonsnummer",
        "deklarasjonsid",
        "tolldeklarasjonsid",
        "declarationnumber",
        "mrn",
        "referanse",
        "nummer",
    )
    if decl_no:
        return decl_no
    eksp = _header_text(node, "ekspedisjonsenhet", "ekspedisjonsnummer", "ekspedisjonsnr")
    lope = _header_text(node, "lopenummer", "loepenummer", "lopenr", "loepenr")
    if eksp and lope:
        return f"{eksp}-{lope}"
    return eksp or lope


def _parse_tolletaten_xml(
    raw_bytes: bytes,
    *,
    default_mva_code: str,
    expected_orgnr: str | None = None,
) -> list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]:
    # Parse via Expat with DTD/ENTITY declarations refused regardless of XML
    # encoding (UTF-8, UTF-16LE/BE, etc.), preventing ASCII substring bypasses.
    try:
        root = camt.parse_xml_strict(raw_bytes)
    except InvalidBankStatementError as error:
        raise InvalidCustomsDeclarationError(
            f"kunne ikke lese XML-filen fra Tolletaten: {error}"
        ) from error

    decl_tags = frozenset({"deklarasjon", "tolldeklarasjon", "declaration", "customsdeclaration"})
    if expected_orgnr is not None:
        doc_orgnr = _extract_importer_orgnr(root, skip_tags=decl_tags | _PARTY_SKIP_ORGNR_TAGS)
        if doc_orgnr is not None and doc_orgnr != expected_orgnr:
            raise InvalidCustomsDeclarationError(
                "tolldeklarasjonsfilen gjelder et annet organisasjonsnummer enn dette selskapet"
            )

    nodes = [el for el in root.iter() if _local_tag(el.tag) in decl_tags]
    if not nodes:
        raise InvalidCustomsDeclarationError(
            "fant ingen <Deklarasjon>- eller <Declaration>-elementer i XML-filen"
        )

    parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    for idx, node in enumerate(nodes, start=1):
        decl_no = _extract_xml_declaration_number(node)

        if expected_orgnr is not None:
            row_orgnr = _extract_importer_orgnr(node, skip_tags=_ITEM_TAGS | _PARTY_SKIP_ORGNR_TAGS)
            if row_orgnr is not None and row_orgnr != expected_orgnr:
                parsed.append((idx, "deklarasjonen gjelder et annet organisasjonsnummer"))
                continue

        type_values, proc_values = _direct_or_header_type_values(node)
        if _is_export_declaration(type_values, proc_values):
            parsed.append(
                (
                    idx,
                    _SkippedCustomsRow(
                        row_number=idx,
                        declaration_number=decl_no[:64],
                        status="skipped_export",
                        message="utførsel/eksport, ikke innførselsmva",
                    ),
                )
            )
            continue

        raw_date = _header_text(
            node,
            "deklarasjonsdato",
            "fortollingsdato",
            "ekspedisjonsdato",
            "registreringsdato",
            "regdato",
            "frigivelsesdato",
            "declarationdate",
            "clearingdate",
            "dato",
        ) or _child_text(
            node,
            "deklarasjonsdato",
            "fortollingsdato",
            "ekspedisjonsdato",
            "registreringsdato",
            "regdato",
            "frigivelsesdato",
            "declarationdate",
            "clearingdate",
            "dato",
        )
        supplier = (
            _header_party_name(
                node,
                "avsender",
                "leverandor",
                "leverandoer",
                "suppliername",
                "sender",
                "eksportor",
                "eksporter",
                "speditoer",
                "speditor",
                "deklarant",
                "declarant",
            )
            or "Ukjent utenlandsk leverandør"
        )
        currency = _header_text(node, "valuta", "valutakode", "currency") or (
            _child_text(node, "valuta", "valutakode", "currency") or "NOK"
        )
        raw_code = _header_text(node, "mvakode", "mva_kode", "taxcode", "mvacode") or _child_text(
            node, "mvakode", "mva_kode", "taxcode", "mvacode"
        )
        raw_rate = _header_text(node, "mvasats", "sats", "vatrate") or _child_text(
            node, "mvasats", "sats", "vatrate"
        )

        parsed_date = _parse_date_text(raw_date)
        parsed_value = _extract_xml_customs_value(node)
        parsed_freight = _extract_xml_freight_duty(node)
        mva_code = _resolve_mva_code_hint(raw_code, raw_rate, default_mva_code)

        if not decl_no:
            parsed.append((idx, "mangler deklarasjonsnummer"))
            continue
        if parsed_date is None:
            parsed.append((idx, f"ugyldig eller manglende dato for {decl_no}"))
            continue
        if parsed_value is None or parsed_value <= ZERO:
            parsed.append((idx, f"ugyldig tollverdi for {decl_no}"))
            continue
        if parsed_freight is None or parsed_freight < ZERO:
            parsed.append((idx, f"ugyldig frakt/toll-beløp for {decl_no}"))
            continue
        if mva_code not in CUSTOMS_RATES:
            parsed.append((idx, f"ugyldig mva-kode {mva_code!r} for {decl_no}"))
            continue
        cur = currency.strip().upper()
        if len(cur) != 3 or not cur.isalpha():
            cur = "NOK"
        vat_nok = compute_customs_vat(parsed_value, mva_code)
        parsed.append(
            (
                idx,
                ParsedCustomsRow(
                    row_number=idx,
                    declaration_number=decl_no[:64],
                    declaration_date=parsed_date,
                    supplier_name=supplier[:255],
                    currency=cur,
                    customs_value_nok=parsed_value.quantize(_ORE),
                    mva_code=mva_code,
                    vat_amount_nok=vat_nok,
                    freight_duty_nok=parsed_freight.quantize(_ORE),
                ),
            )
        )
    return parsed


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val:
            return val
    return ""


def _extract_csv_freight_duty(row: dict[str, str]) -> Decimal | None:
    summary_raw = _pick(
        row,
        "frakt_toll_nok",
        "frakt_og_toll",
        "fraktogtoll",
        "freight_duty_nok",
        "sumavgift",
        "sum_avgift",
    )
    if summary_raw:
        parsed_summary = parse_decimal_text(summary_raw, max_decimals=2)
        if parsed_summary is None or parsed_summary < ZERO:
            return None
        return parsed_summary

    duty_raw = _pick(row, "tollavgift", "tollbelop", "tollbeloep", "toll")
    excise_raw = _pick(row, "saeravgifter", "saeravgift", "saravgift", "saer_avgift")
    if not duty_raw and not excise_raw:
        return ZERO

    total = ZERO
    if duty_raw:
        parsed_duty = parse_decimal_text(duty_raw, max_decimals=2)
        if parsed_duty is None or parsed_duty < ZERO:
            return None
        total += parsed_duty
    if excise_raw:
        parsed_excise = parse_decimal_text(excise_raw, max_decimals=2)
        if parsed_excise is None or parsed_excise < ZERO:
            return None
        total += parsed_excise
    return total


def _parse_tolletaten_csv(
    raw_bytes: bytes,
    *,
    default_mva_code: str,
    expected_orgnr: str | None = None,
) -> list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]:
    headers, rows = parse_csv_rows(raw_bytes)
    if not headers or not rows:
        raise InvalidCustomsDeclarationError("CSV-filen er tom eller mangler gyldig overskriftsrad")

    parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    for idx, row in enumerate(rows, start=1):
        decl_no = _pick(
            row,
            "deklarasjonsnummer",
            "deklarasjonsid",
            "deklarasjons_id",
            "tolldeklarasjonsid",
            "tolldeklarasjons_id",
            "declaration_number",
            "declarationnumber",
            "mrn",
            "referanse",
            "nummer",
            "nr",
        )
        if not decl_no:
            eksp = _pick(row, "ekspedisjonsenhet", "ekspedisjonsnummer", "ekspedisjonsnr")
            lope = _pick(row, "lopenummer", "loepenummer", "lopenr", "loepenr")
            decl_no = f"{eksp}-{lope}" if eksp and lope else eksp or lope

        if expected_orgnr is not None:
            raw_row_orgnr = _pick(
                row,
                "importor_orgnr",
                "importororgnr",
                "importoer_orgnr",
                "importoerorgnr",
                "mottaker_orgnr",
                "mottakerorgnr",
                "organisasjonsnummer",
                "orgnr",
            )
            row_orgnr = _normalize_orgnr_value(raw_row_orgnr) if raw_row_orgnr else None
            if row_orgnr is not None and row_orgnr != expected_orgnr:
                parsed.append((idx, "deklarasjonen gjelder et annet organisasjonsnummer"))
                continue

        type_values = [
            val
            for val in (
                row.get("deklarasjonstype"),
                row.get("ekspedisjonstype"),
                row.get("retning"),
                row.get("trafikkretning"),
                row.get("type"),
            )
            if val
        ]
        proc_values = [
            val
            for val in (
                row.get("prosedyrekode"),
                row.get("prosedyre"),
            )
            if val
        ]
        if _is_export_declaration(type_values, proc_values):
            parsed.append(
                (
                    idx,
                    _SkippedCustomsRow(
                        row_number=idx,
                        declaration_number=decl_no[:64],
                        status="skipped_export",
                        message="utførsel/eksport, ikke innførselsmva",
                    ),
                )
            )
            continue

        raw_date = _pick(
            row,
            "deklarasjonsdato",
            "fortollingsdato",
            "ekspedisjonsdato",
            "registreringsdato",
            "regdato",
            "reg_dato",
            "frigivelsesdato",
            "declaration_date",
            "clearing_date",
            "clearingdate",
            "dato",
        )
        supplier = (
            _pick(
                row,
                "leverandor",
                "leverandoer",
                "avsender",
                "supplier_name",
                "supplier",
                "sender",
                "eksportor",
                "eksporter",
                "speditoer",
                "speditor",
                "deklarant",
                "declarant",
                "navn",
            )
            or "Ukjent utenlandsk leverandør"
        )
        currency = _pick(row, "valuta", "valutakode", "currency") or "NOK"
        raw_value = _pick(
            row,
            "mvagrunnlag",
            "mva_grunnlag",
            "avgiftsgrunnlag",
            "beregningsgrunnlag",
            "tollverdi_nok",
            "tollverdi",
            "customs_value_nok",
            "customs_value",
            "statistisk_verdi",
            "statistiskverdi",
            "vareverdi",
            "grunnlag",
        )
        raw_code = _pick(row, "mva_kode", "mvakode", "mva", "mva_code", "tax_code")
        raw_rate = _pick(row, "mva_sats", "sats", "vat_rate")

        parsed_date = _parse_date_text(raw_date)
        parsed_value = parse_decimal_text(raw_value, max_decimals=2)
        parsed_freight = _extract_csv_freight_duty(row)
        mva_code = _resolve_mva_code_hint(raw_code, raw_rate, default_mva_code)

        if not decl_no:
            parsed.append((idx, "mangler deklarasjonsnummer"))
            continue
        if parsed_date is None:
            parsed.append((idx, f"ugyldig eller manglende dato for {decl_no}"))
            continue
        if parsed_value is None or parsed_value <= ZERO:
            parsed.append((idx, f"ugyldig tollverdi for {decl_no}"))
            continue
        if parsed_freight is None or parsed_freight < ZERO:
            parsed.append((idx, f"ugyldig frakt/toll-beløp for {decl_no}"))
            continue
        if mva_code not in CUSTOMS_RATES:
            parsed.append((idx, f"ugyldig mva-kode {mva_code!r} for {decl_no}"))
            continue
        cur = currency.strip().upper()
        if len(cur) != 3 or not cur.isalpha():
            cur = "NOK"
        vat_nok = compute_customs_vat(parsed_value, mva_code)
        parsed.append(
            (
                idx,
                ParsedCustomsRow(
                    row_number=idx,
                    declaration_number=decl_no[:64],
                    declaration_date=parsed_date,
                    supplier_name=supplier[:255],
                    currency=cur,
                    customs_value_nok=parsed_value.quantize(_ORE),
                    mva_code=mva_code,
                    vat_amount_nok=vat_nok,
                    freight_duty_nok=parsed_freight.quantize(_ORE),
                ),
            )
        )
    return parsed


def _is_zip_bytes(raw_bytes: bytes) -> bool:
    return raw_bytes[:4] in _ZIP_MAGIC_PREFIXES


def _validate_zip_member_path(raw_name: str) -> str:
    """Reject zip-slip traversal, absolute paths, drive prefixes, and NUL bytes."""
    if not raw_name or "\x00" in raw_name:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    if raw_name.startswith(("/", "\\")):
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    normalized = raw_name.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if not parts:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    if ":" in parts[0]:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    if any(part in ("..", "") for part in parts):
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ugyldig filsti")
    return "/".join(parts)


def extract_customs_files_from_zip(raw_bytes: bytes) -> list[tuple[str, bytes]]:
    """Safely extract Tolletaten ``.xml`` and ``.csv`` files from a ZIP archive.

    Enforces strict caps (max 20 entries, max 10 MB per entry, max 20 MB total
    uncompressed) and refuses encrypted archives, zip-slip traversal paths, and
    nested ZIP archives.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r")
    except (zipfile.BadZipFile, zlib.error, OSError) as err:
        raise InvalidCustomsDeclarationError("ZIP-filen er skadet eller ugyldig") from err

    extracted: list[tuple[str, bytes]] = []
    entry_count = 0
    total_bytes = 0

    with zf:
        for info in zf.infolist():
            clean_path = _validate_zip_member_path(info.filename)
            if info.is_dir():
                continue
            parts = PurePosixPath(clean_path).parts
            base_lower = parts[-1].lower()
            if (
                parts[0] == "__MACOSX"
                or base_lower.startswith("._")
                or base_lower in _ZIP_JUNK_NAMES
            ):
                continue

            if info.flag_bits & 0x1:
                raise InvalidCustomsDeclarationError("Passordbeskyttede ZIP-filer støttes ikke")

            entry_count += 1
            if entry_count > MAX_CUSTOMS_ZIP_ENTRIES:
                raise InvalidCustomsDeclarationError(
                    f"ZIP-filen inneholder for mange filer (maks {MAX_CUSTOMS_ZIP_ENTRIES})"
                )

            suffix = PurePosixPath(base_lower).suffix
            if suffix == ".zip":
                raise InvalidCustomsDeclarationError("Nøstede ZIP-arkiver støttes ikke")

            if info.file_size > MAX_CUSTOMS_ZIP_ENTRY_BYTES:
                raise InvalidCustomsDeclarationError(
                    "En fil i ZIP-arkivet er for stor (maks 10 MB)"
                )

            buf = bytearray()
            try:
                with zf.open(info, "r") as member:
                    while True:
                        chunk = member.read(_ZIP_CHUNK_SIZE)
                        if not chunk:
                            break
                        if len(buf) + len(chunk) > MAX_CUSTOMS_ZIP_ENTRY_BYTES:
                            raise InvalidCustomsDeclarationError(
                                "En fil i ZIP-arkivet er for stor (maks 10 MB)"
                            )
                        total_bytes += len(chunk)
                        if total_bytes > MAX_CUSTOMS_ZIP_TOTAL_BYTES:
                            raise InvalidCustomsDeclarationError(
                                "ZIP-arkivet er for stort utpakket (maks 20 MB)"
                            )
                        buf.extend(chunk)
            except InvalidCustomsDeclarationError:
                raise
            except RuntimeError as err:
                raise InvalidCustomsDeclarationError(
                    "Passordbeskyttede ZIP-filer støttes ikke"
                ) from err
            except (zipfile.BadZipFile, zlib.error, OSError) as err:
                raise InvalidCustomsDeclarationError("ZIP-filen er skadet eller ugyldig") from err

            content = bytes(buf)
            if _is_zip_bytes(content):
                raise InvalidCustomsDeclarationError("Nøstede ZIP-arkiver støttes ikke")

            if suffix in _CUSTOMS_DATA_EXTENSIONS:
                extracted.append((clean_path, content))

    if not extracted:
        raise InvalidCustomsDeclarationError("ZIP-filen inneholder ingen XML- eller CSV-filer")
    return extracted


def _parse_single_customs_file(
    raw_bytes: bytes,
    *,
    filename: str = "",
    default_mva_code: str,
    expected_orgnr: str | None = None,
) -> tuple[str, list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]]]:
    stripped = raw_bytes.lstrip(b"\xef\xbb\xbf \t\r\n")
    is_xml = stripped.startswith(b"<") or filename.lower().endswith(".xml")
    source_format = "xml" if is_xml else "csv"
    items = (
        _parse_tolletaten_xml(
            raw_bytes, default_mva_code=default_mva_code, expected_orgnr=expected_orgnr
        )
        if is_xml
        else _parse_tolletaten_csv(
            raw_bytes, default_mva_code=default_mva_code, expected_orgnr=expected_orgnr
        )
    )
    return source_format, items


async def _apply_parsed_items(
    db: AsyncSession,
    *,
    company: Company,
    parsed_items: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]],
    existing_numbers: set[str],
    seen_numbers: set[str],
    dry_run: bool,
    created_by_user_id: int | None,
    row_offset: int = 0,
) -> tuple[list[CustomsImportRowResult], int, int, int]:
    """Process parsed rows with dedup, export skipping, preview, or DB insertion."""
    results: list[CustomsImportRowResult] = []
    imported_count = 0
    skipped_count = 0
    error_count = 0

    for idx, (_local_no, item) in enumerate(parsed_items, start=1):
        row_no = row_offset + idx
        if isinstance(item, str):
            error_count += 1
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number="",
                    status="error",
                    message=item,
                )
            )
            continue

        if isinstance(item, _SkippedCustomsRow):
            skipped_count += 1
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number=item.declaration_number,
                    status=item.status,
                    message=item.message,
                )
            )
            continue

        if item.declaration_number in existing_numbers or item.declaration_number in seen_numbers:
            skipped_count += 1
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number=item.declaration_number,
                    status="skipped_duplicate",
                    message="deklarasjonsnummeret finnes allerede",
                    mva_code=item.mva_code,
                    customs_value_nok=item.customs_value_nok,
                    vat_amount_nok=item.vat_amount_nok,
                )
            )
            continue

        seen_numbers.add(item.declaration_number)
        if dry_run:
            results.append(
                CustomsImportRowResult(
                    row_number=row_no,
                    declaration_number=item.declaration_number,
                    status="preview",
                    message="klar for import",
                    mva_code=item.mva_code,
                    customs_value_nok=item.customs_value_nok,
                    vat_amount_nok=item.vat_amount_nok,
                )
            )
            continue

        created = await create_declaration(
            db,
            company=company,
            declaration_number=item.declaration_number,
            declaration_date=item.declaration_date,
            supplier_name=item.supplier_name,
            currency=item.currency,
            customs_value_nok=item.customs_value_nok,
            mva_code=item.mva_code,
            freight_duty_nok=item.freight_duty_nok,
            created_by_user_id=created_by_user_id,
        )
        existing_numbers.add(created.declaration_number)
        imported_count += 1
        results.append(
            CustomsImportRowResult(
                row_number=row_no,
                declaration_number=created.declaration_number,
                status="imported",
                message="registrert",
                declaration_id=created.id,
                mva_code=created.mva_code,
                customs_value_nok=created.customs_value_nok,
                vat_amount_nok=created.vat_amount_nok,
            )
        )

    return results, imported_count, skipped_count, error_count


async def import_declarations(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    default_mva_code: str = "81",
    dry_run: bool = False,
    created_by_user_id: int | None = None,
) -> CustomsImportResult:
    """Import customs declarations from a Tolletaten XML, CSV, or ZIP upload."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidCustomsDeclarationError("filen er tom")
    checked_default = validate_customs_code(default_mva_code)
    expected_orgnr = company.orgnr if company.has_orgnr else None

    all_parsed: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
    if _is_zip_bytes(raw_bytes):
        source_format = "zip"
        for member_name, member_bytes in extract_customs_files_from_zip(raw_bytes):
            _, items = _parse_single_customs_file(
                member_bytes,
                filename=member_name,
                default_mva_code=checked_default,
                expected_orgnr=expected_orgnr,
            )
            all_parsed.extend(items)
    else:
        source_format, all_parsed = _parse_single_customs_file(
            raw_bytes,
            default_mva_code=checked_default,
            expected_orgnr=expected_orgnr,
        )

    existing_numbers = set(
        await db.scalars(
            select(CustomsDeclaration.declaration_number).where(
                CustomsDeclaration.company_id == company.id
            )
        )
    )
    seen_in_file: set[str] = set()
    results, imported_count, skipped_count, error_count = await _apply_parsed_items(
        db,
        company=company,
        parsed_items=all_parsed,
        existing_numbers=existing_numbers,
        seen_numbers=seen_in_file,
        dry_run=dry_run,
        created_by_user_id=created_by_user_id,
    )

    logger.info(
        "Customs import (%s, dry_run=%s) processed %d rows for company %d",
        source_format,
        dry_run,
        len(all_parsed),
        company.id,
    )
    return CustomsImportResult(
        source_format=source_format,
        dry_run=dry_run,
        total_rows=len(all_parsed),
        imported_count=imported_count,
        skipped_count=skipped_count,
        error_count=error_count,
        rows=tuple(results),
    )


# --- Live Tolletaten TVINN pull via Altinn 3 Correspondence API -----------------


def _is_altinn_correspondence_available(settings: Settings) -> bool:
    """Whether Maskinporten and Altinn vendor config allow Correspondence pulls."""
    has_mp_key = (
        settings.maskinporten_key_material is not None or settings.maskinporten_key_file is not None
    )
    return bool(
        (settings.maskinporten_client_id or "").strip()
        and has_mp_key
        and settings.altinn_platform_base_url.strip()
        and settings.altinn_vendor_orgnr.strip()
        and settings.altinn_system_name.strip()
        and settings.altinn_system_redirect_url.strip().startswith("https://")
    )


async def get_altinn_toll_status(
    db: AsyncSession,
    *,
    company: Company,
    settings: Settings | None = None,
) -> AltinnCustomsStatus:
    """Read-only check of whether ``company`` can pull TVINN declarations from Altinn."""
    cfg = settings or get_settings()
    inbox_url = correspondence.altinn_inbox_url(cfg)
    resource_id = correspondence.TOLL_DEKLARASJONSOVERSIKT_RESOURCE

    if not company.has_orgnr or company.orgnr is None:
        return AltinnCustomsStatus(
            available=False,
            status="mangler_orgnr",
            status_message=(
                "Henting fra Altinn og Tolletaten krever et 9-sifret organisasjonsnummer "
                "på selskapet."
            ),
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    if not _is_altinn_correspondence_available(cfg):
        return AltinnCustomsStatus(
            available=False,
            status="ikke_konfigurert",
            status_message=(
                "Altinn-tilkobling for Tolletaten er ikke satt opp i denne installasjonen."
            ),
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    approved_for_toll = await systemuser_service.approved_for_resource(db, company, resource_id)
    if approved_for_toll is not None:
        return AltinnCustomsStatus(
            available=True,
            status="klar",
            status_message="Klar for henting av deklarasjonsoversikt fra Tolletaten via Altinn.",
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    approved_any = await systemuser_service.approved_for_company(db, company)
    if approved_any is not None:
        return AltinnCustomsStatus(
            available=False,
            status="mangler_ressurs",
            status_message=(
                "Selskapets Altinn-systembruker mangler tilgang til Tolletatens "
                "deklarasjonsoversikt (deklarasjonsoversikt-altinn3). Oppdater systembrukeren "
                "under Innstillinger for selskapet."
            ),
            resource_id=resource_id,
            altinn_inbox_url=inbox_url,
        )

    return AltinnCustomsStatus(
        available=False,
        status="mangler_systembruker",
        status_message=(
            "Selskapet må ha en godkjent Altinn-systembruker med tilgang til Tolletaten for å "
            "hente tolldeklarasjoner. Sett opp systembrukeren under Innstillinger for selskapet."
        ),
        resource_id=resource_id,
        altinn_inbox_url=inbox_url,
    )


def _resolve_pull_date_range(
    *,
    year: int | None,
    from_date: date | None,
    to_date: date | None,
) -> tuple[date, date]:
    if from_date is not None and to_date is not None:
        resolved_from, resolved_to = from_date, to_date
    elif from_date is not None:
        end_year = year if year is not None else from_date.year
        resolved_from, resolved_to = from_date, date(end_year, 12, 31)
    elif to_date is not None:
        start_year = year if year is not None else to_date.year
        resolved_from, resolved_to = date(start_year, 1, 1), to_date
    elif year is not None:
        if year < 2000 or year > 2100:
            raise InvalidCustomsDeclarationError("ugyldig år for henting av tolldeklarasjoner")
        resolved_from, resolved_to = date(year, 1, 1), date(year, 12, 31)
    else:
        current_year = oslo_today().year
        resolved_from, resolved_to = date(current_year, 1, 1), date(current_year, 12, 31)

    if resolved_from > resolved_to:
        raise InvalidCustomsDeclarationError("fra-dato kan ikke være etter til-dato")
    if (resolved_to - resolved_from).days > MAX_ALTINN_PULL_SPAN_DAYS:
        raise InvalidCustomsDeclarationError("tidsrommet kan ikke overstige 366 dager per henting")
    return resolved_from, resolved_to


def _is_structured_attachment(att: correspondence.CorrespondenceAttachment) -> bool:
    name_lower = (att.file_name or att.display_name).lower()
    if name_lower.endswith((".xml", ".csv", ".zip")):
        return True
    data_type_lower = att.data_type.lower()
    return any(tok in data_type_lower for tok in ("xml", "csv", "zip"))


def _is_pdf_attachment(att: correspondence.CorrespondenceAttachment) -> bool:
    name_lower = (att.file_name or att.display_name).lower()
    return name_lower.endswith(".pdf") or "pdf" in att.data_type.lower()


def _is_published_attachment(att: correspondence.CorrespondenceAttachment) -> bool:
    return att.status.strip().casefold() in _PUBLISHED_ATTACHMENT_STATUSES


def _map_correspondence_error(err: correspondence.CorrespondenceError) -> CustomsAltinnRemoteError:
    if err.status_code in (401, 403):
        return CustomsAltinnRemoteError(
            "Altinn avviste tilgangen til Tolletatens deklarasjonsoversikt. Kontroller at "
            "systembrukeren har godkjent ressursen deklarasjonsoversikt-altinn3."
        )
    return CustomsAltinnRemoteError(
        "Klarte ikke å hente deklarasjonsoversikt fra Altinn og Tolletaten akkurat nå."
    )


async def pull_declarations_from_altinn(
    db: AsyncSession,
    *,
    company: Company,
    year: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    default_mva_code: str = "81",
    dry_run: bool = True,
    created_by_user_id: int | None = None,
    settings: Settings | None = None,
) -> AltinnCustomsPullResult:
    """Pull Tolletaten TVINN Deklarasjonsoversikt from Altinn 3 Correspondence API.

    Gracefully returns ``available=False`` without calling the network when the
    deployment is unconfigured or the company lacks an approved Altinn 3
    systembruker covering ``deklarasjonsoversikt-altinn3``. When ``dry_run=False``,
    new import declarations are stored with status ``registrert`` and are never
    automatically booked into the general ledger.
    """
    cfg = settings or get_settings()
    checked_default = validate_customs_code(default_mva_code)
    resolved_from, resolved_to = _resolve_pull_date_range(
        year=year, from_date=from_date, to_date=to_date
    )

    altinn_status = await get_altinn_toll_status(db, company=company, settings=cfg)
    if altinn_status.status != "klar":
        return AltinnCustomsPullResult(
            available=False,
            status=altinn_status.status,
            status_message=altinn_status.status_message,
            dry_run=dry_run,
            from_date=resolved_from,
            to_date=resolved_to,
            correspondences_found=0,
            correspondences_checked=0,
            correspondences=(),
            total_rows=0,
            imported_count=0,
            skipped_count=0,
            error_count=0,
            rows=(),
            altinn_inbox_url=altinn_status.altinn_inbox_url,
        )

    orgnr = company.orgnr
    resource_id = correspondence.TOLL_DEKLARASJONSOVERSIKT_RESOURCE
    sysuser = (
        await systemuser_service.approved_for_resource(db, company, resource_id)
        if orgnr is not None
        else None
    )
    if orgnr is None or sysuser is None:
        return AltinnCustomsPullResult(
            available=False,
            status="mangler_orgnr" if orgnr is None else "mangler_ressurs",
            status_message=altinn_status.status_message,
            dry_run=dry_run,
            from_date=resolved_from,
            to_date=resolved_to,
            correspondences_found=0,
            correspondences_checked=0,
            correspondences=(),
            total_rows=0,
            imported_count=0,
            skipped_count=0,
            error_count=0,
            rows=(),
            altinn_inbox_url=altinn_status.altinn_inbox_url,
        )

    try:
        altinn_token = await altinn_tokens.machine_tokens().get_token(
            scopes=(correspondence.SCOPE_READ,),
            systemuser_org=orgnr,
            external_ref=sysuser.external_ref,
        )
    except MaskinportenError as err:
        logger.error(
            "Maskinporten token failed for Tolletaten Altinn pull: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise CustomsAltinnRemoteError(
            "Klarte ikke å hente tilgang fra Maskinporten for Tolletaten. "
            "Kontroller at systembrukeren er aktiv i Altinn."
        ) from err
    except altinn_tokens.AltinnError as err:
        logger.error(
            "Altinn token exchange failed for Tolletaten pull: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise CustomsAltinnRemoteError(
            "Klarte ikke å veksle token hos Altinn for henting fra Tolletaten."
        ) from err

    from_dt = datetime(
        resolved_from.year, resolved_from.month, resolved_from.day, 0, 0, 0, tzinfo=UTC
    )
    to_dt = datetime(resolved_to.year, resolved_to.month, resolved_to.day, 23, 59, 59, tzinfo=UTC)

    try:
        corr_ids = await correspondence.list_correspondences(
            altinn_token,
            orgnr=orgnr,
            resource_id=resource_id,
            from_dt=from_dt,
            to_dt=to_dt,
            settings=cfg,
        )
    except correspondence.CorrespondenceError as err:
        raise _map_correspondence_error(err) from err

    correspondences_found = len(corr_ids)
    to_check = corr_ids[:MAX_ALTINN_CORRESPONDENCES_PER_PULL]

    existing_numbers = set(
        await db.scalars(
            select(CustomsDeclaration.declaration_number).where(
                CustomsDeclaration.company_id == company.id
            )
        )
    )
    seen_in_pull: set[str] = set()

    corr_summaries: list[AltinnCorrespondencePullSummary] = []
    all_rows: list[CustomsImportRowResult] = []
    total_imported = 0
    total_skipped = 0
    total_errors = 0

    for corr_id in to_check:
        try:
            overview = await correspondence.get_correspondence_overview(
                altinn_token,
                correspondence_id=corr_id,
                settings=cfg,
            )
        except correspondence.CorrespondenceError as err:
            raise _map_correspondence_error(err) from err

        if overview is None:
            continue

        attachment_names = tuple(
            (att.file_name or att.display_name or att.id) for att in overview.attachments
        )

        # Defense in depth: verify both resourceId and recipient orgnr before downloading.
        if (
            overview.resource_id.strip().casefold() != resource_id.casefold()
            or not correspondence.recipient_matches_orgnr(overview.recipient, orgnr)
        ):
            corr_summaries.append(
                AltinnCorrespondencePullSummary(
                    correspondence_id=overview.correspondence_id,
                    published_at=overview.published or overview.created,
                    title=overview.message_title,
                    attachment_names=attachment_names,
                    imported_count=0,
                    skipped_count=0,
                    error_count=0,
                    note=(
                        "Meldingen tilhører en annen ressurs eller et annet organisasjonsnummer "
                        "og ble hoppet over."
                    ),
                )
            )
            continue

        downloadable = [
            att
            for att in overview.attachments
            if _is_published_attachment(att)
            and not att.is_encrypted
            and _is_structured_attachment(att)
        ]

        if not downloadable:
            if not overview.attachments:
                note = "Meldingen har ingen vedlegg."
            elif any(att.is_encrypted for att in overview.attachments):
                note = "Vedleggene er kryptert og kan ikke leses automatisk."
            elif any(_is_pdf_attachment(att) for att in overview.attachments):
                note = (
                    "Meldingen inneholder bare PDF-vedlegg uten maskinlesbar XML- eller CSV-fil. "
                    "Last opp filen manuelt eller åpne den i Altinn."
                )
            else:
                note = "Meldingen har ingen maskinlesbare XML-, CSV- eller ZIP-vedlegg."
            corr_summaries.append(
                AltinnCorrespondencePullSummary(
                    correspondence_id=overview.correspondence_id,
                    published_at=overview.published or overview.created,
                    title=overview.message_title,
                    attachment_names=attachment_names,
                    imported_count=0,
                    skipped_count=0,
                    error_count=0,
                    note=note,
                )
            )
            continue

        corr_imported = 0
        corr_skipped = 0
        corr_errors = 0
        corr_notes: list[str] = []

        for att in downloadable:
            try:
                raw_attachment = await correspondence.download_attachment(
                    altinn_token,
                    correspondence_id=overview.correspondence_id,
                    attachment_id=att.id,
                    settings=cfg,
                )
            except correspondence.CorrespondenceError as err:
                if err.code == "attachment_too_large":
                    corr_errors += 1
                    total_errors += 1
                    corr_notes.append(err.message)
                    all_rows.append(
                        CustomsImportRowResult(
                            row_number=len(all_rows) + 1,
                            declaration_number="",
                            status="error",
                            message=err.message,
                        )
                    )
                    continue
                raise _map_correspondence_error(err) from err

            if not raw_attachment or not raw_attachment.strip():
                corr_errors += 1
                total_errors += 1
                msg = "vedlegget fra Altinn er tomt"
                corr_notes.append(msg)
                all_rows.append(
                    CustomsImportRowResult(
                        row_number=len(all_rows) + 1,
                        declaration_number="",
                        status="error",
                        message=msg,
                    )
                )
                continue

            att_name = att.file_name or att.display_name
            try:
                files_to_parse: list[tuple[str, bytes]] = (
                    extract_customs_files_from_zip(raw_attachment)
                    if _is_zip_bytes(raw_attachment) or att_name.lower().endswith(".zip")
                    else [(att_name, raw_attachment)]
                )
                parsed_for_att: list[tuple[int, ParsedCustomsRow | _SkippedCustomsRow | str]] = []
                for inner_name, inner_bytes in files_to_parse:
                    _, items = _parse_single_customs_file(
                        inner_bytes,
                        filename=inner_name,
                        default_mva_code=checked_default,
                        expected_orgnr=orgnr,
                    )
                    parsed_for_att.extend(items)
            except InvalidCustomsDeclarationError as err:
                corr_errors += 1
                total_errors += 1
                corr_notes.append(str(err))
                all_rows.append(
                    CustomsImportRowResult(
                        row_number=len(all_rows) + 1,
                        declaration_number="",
                        status="error",
                        message=str(err),
                    )
                )
                continue

            att_rows, imp_c, skip_c, err_c = await _apply_parsed_items(
                db,
                company=company,
                parsed_items=parsed_for_att,
                existing_numbers=existing_numbers,
                seen_numbers=seen_in_pull,
                dry_run=dry_run,
                created_by_user_id=created_by_user_id,
                row_offset=len(all_rows),
            )
            all_rows.extend(att_rows)
            corr_imported += imp_c
            corr_skipped += skip_c
            corr_errors += err_c
            total_imported += imp_c
            total_skipped += skip_c
            total_errors += err_c

        corr_summaries.append(
            AltinnCorrespondencePullSummary(
                correspondence_id=overview.correspondence_id,
                published_at=overview.published or overview.created,
                title=overview.message_title,
                attachment_names=attachment_names,
                imported_count=corr_imported,
                skipped_count=corr_skipped,
                error_count=corr_errors,
                note="; ".join(corr_notes) if corr_notes else None,
            )
        )

    preview_count = sum(1 for row in all_rows if row.status == "preview")
    if correspondences_found == 0:
        status_message = (
            "Fant ingen deklarasjonsoversikter fra Tolletaten i Altinn for valgt tidsrom."
        )
    elif dry_run:
        if preview_count > 0:
            status_message = (
                f"Fant {preview_count} nye tolldeklarasjoner klare for import fra Altinn."
            )
        elif total_skipped > 0:
            status_message = (
                "Alle tolldeklarasjoner fra Altinn i tidsrommet er allerede registrert eller "
                "hoppet over."
            )
        else:
            status_message = (
                "Fant ingen importdeklarasjoner klare for import i de kontrollerte "
                "Altinn-meldingene."
            )
    elif total_imported > 0:
        status_message = f"Importerte {total_imported} tolldeklarasjoner fra Tolletaten via Altinn."
    elif total_skipped > 0:
        status_message = (
            "Ingen nye tolldeklarasjoner ble importert. Alle i tidsrommet var allerede "
            "registrert eller hoppet over."
        )
    else:
        status_message = (
            "Fant ingen importdeklarasjoner å importere i de kontrollerte Altinn-meldingene."
        )

    if correspondences_found > MAX_ALTINN_CORRESPONDENCES_PER_PULL:
        status_message += (
            " Hentingen er begrenset til 24 meldinger per kjøring; snevre inn tidsrommet "
            "for å hente resten."
        )

    logger.info(
        "Altinn customs pull (dry_run=%s) checked %d/%d correspondences (%d imported, %d skipped, "
        "%d errors) for company %d",
        dry_run,
        len(corr_summaries),
        correspondences_found,
        total_imported,
        total_skipped,
        total_errors,
        company.id,
    )
    return AltinnCustomsPullResult(
        available=True,
        status="ok",
        status_message=status_message,
        dry_run=dry_run,
        from_date=resolved_from,
        to_date=resolved_to,
        correspondences_found=correspondences_found,
        correspondences_checked=len(corr_summaries),
        correspondences=tuple(corr_summaries),
        total_rows=len(all_rows),
        imported_count=total_imported,
        skipped_count=total_skipped,
        error_count=total_errors,
        rows=tuple(all_rows),
        altinn_inbox_url=altinn_status.altinn_inbox_url,
    )


def _require_active_account(accounts: dict[str, Account], number: str, label: str) -> Account:
    cleaned = number.strip()
    account = accounts.get(cleaned)
    if account is None:
        raise InvalidCustomsDeclarationError(f"{label} {cleaned!r} finnes ikke i kontoplanen")
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {cleaned} er deaktivert. Aktiver den i kontoplanen, eller velg en annen"
        )
    return account


async def book_declaration(
    db: AsyncSession,
    *,
    company: Company,
    declaration_id: int,
    cost_account_number: str = "4000",
    contra_account_number: str = "2400",
    created_by_user_id: int | None = None,
) -> tuple[CustomsDeclaration, Transaction]:
    """Post a balanced ``BILAG`` reverse-charge import VAT voucher for a customs declaration.

    Enforces period locks, open financial year, and VAT registration status on
    ``declaration_date``. Uses ``2711`` / ``2700`` for deductible import VAT
    (codes 81 and 83), ``cost_account`` / ``2700`` for non-deductible import VAT
    (codes 82 and 84), and a memo basis pair carrying SAF-T ``TaxInformation`` so
    the MVA-melding picks up codes 81-85 accurately without inflating cost of goods.
    """
    decl = await get_declaration(db, company=company, declaration_id=declaration_id)
    if decl.status != "registrert":
        raise CustomsDeclarationStateError(
            f"tolldeklarasjon {decl.declaration_number} har status «{decl.status}» og kan "
            "ikke bokføres på nytt"
        )
    if not vatstatus.registered_on(company, decl.declaration_date):
        raise NotVatRegisteredError(
            f"selskapet var ikke mva-registrert {decl.declaration_date.isoformat()}, og kan "
            "ikke bokføre innførselsmva med kode 81-85"
        )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, decl.declaration_date.year, on=decl.declaration_date
    )
    await period_locks.require_period_open(db, company=company, on=decl.declaration_date)

    accounts = await ledger_service._accounts_by_number(db, company)
    cost_account = _require_active_account(accounts, cost_account_number, "kostnadskonto")
    output_vat = _require_active_account(accounts, OUTPUT_VAT_ACCOUNT, "utgående mva-konto")

    tax_code = await ledger_service._resolve_tax_code(db, company, decl.mva_code)
    rate = posting.rate_on(tax_code, decl.declaration_date)
    vat_amount = posting.compute_tax(decl.customs_value_nok, rate)

    text = f"Innførselsmva deklarasjon {decl.declaration_number} ({decl.supplier_name})"[:255]
    basis_line = TransactionLine(
        record_id="1",
        account=cost_account,
        description=f"Tollgrunnlag kode {decl.mva_code}: {decl.declaration_number}"[:255],
        debit=decl.customs_value_nok,
        credit=ZERO,
    )
    posting.set_tax_information(
        basis_line,
        tax_code=tax_code,
        rate=rate,
        basis=decl.customs_value_nok,
        amount=vat_amount,
    )
    # Memo clearing credit on the same cost account so the foreign supplier
    # invoice's cost booking is not doubled in P&L.
    memo_clear_line = TransactionLine(
        record_id="2",
        account=cost_account,
        description=f"Motpost tollgrunnlag {decl.declaration_number}"[:255],
        debit=ZERO,
        credit=decl.customs_value_nok,
    )

    lines: list[TransactionLine] = [basis_line, memo_clear_line]
    next_rec = 3

    if vat_amount > ZERO:
        if decl.mva_code in DEDUCTIBLE_CUSTOMS_CODES:
            input_import_vat = await ensure_import_vat_account(db, company)
            lines.append(
                TransactionLine(
                    record_id=str(next_rec),
                    account=input_import_vat,
                    description=f"Fradrag innførselsmva kode {decl.mva_code}"[:255],
                    debit=vat_amount,
                    credit=ZERO,
                )
            )
            next_rec += 1
        else:
            lines.append(
                TransactionLine(
                    record_id=str(next_rec),
                    account=cost_account,
                    description=(f"Ikke fradragsberettiget innførselsmva kode {decl.mva_code}")[
                        :255
                    ],
                    debit=vat_amount,
                    credit=ZERO,
                )
            )
            next_rec += 1

        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=output_vat,
                description=f"Beregnet innførselsmva kode {decl.mva_code}"[:255],
                debit=ZERO,
                credit=vat_amount,
            )
        )
        next_rec += 1

    if decl.freight_duty_nok > ZERO:
        contra_account = _require_active_account(accounts, contra_account_number, "motkonto")
        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=cost_account,
                description=f"Toll og fraktavgift, deklarasjon {decl.declaration_number}"[:255],
                debit=decl.freight_duty_nok,
                credit=ZERO,
            )
        )
        next_rec += 1
        lines.append(
            TransactionLine(
                record_id=str(next_rec),
                account=contra_account,
                description=f"Skyldig toll/frakt, deklarasjon {decl.declaration_number}"[:255],
                debit=ZERO,
                credit=decl.freight_duty_nok,
            )
        )

    journal = await ensure_bilag_journal(db, company)
    tx_no = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=tx_no,
        financial_year=financial_year.year,
        period=decl.declaration_date.month,
        transaction_date=decl.declaration_date,
        gl_posting_date=decl.declaration_date,
        description=text,
        voucher_type=CUSTOMS_VOUCHER_TYPE,
        source_document_id=decl.declaration_number,
        created_by_user_id=created_by_user_id,
    )
    tx.lines = lines
    posting.post(tx)
    db.add(tx)
    await db.flush()

    decl.vat_amount_nok = vat_amount
    decl.status = "bokfort"
    decl.transaction_pk = tx.id
    await db.flush()
    return decl, tx

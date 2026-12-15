"""Switching and migration tools: bulk CSV imports, invoice start number, generic bilag ZIP.

Makes moving from Fiken, Tripletex, PowerOffice Go, Conta, Visma eAccounting,
or spreadsheets seamless while preserving Myntos accounting invariants (#17):

1. **Bulk Product CSV import** with UTF-8 BOM / Windows-1252 / ``;`` / ``,``
   support and dry-run preview.
2. **Bulk Customer/Supplier CSV import** with orgnr modulus-11 validation and
   dry-run preview.
3. **Invoice number continuation**: advances :class:`DocumentSeries` forward to
   continue an existing invoice sequence without ever going backwards past
   already-issued invoices (bokføringsforskriften § 5-1-3).
4. **Generic bilag ZIP matcher**: matches PDFs and images in a ZIP export from
   another program to posted vouchers in this company and archives unmatched
   files safely in the append-only :class:`ImportedDocument` store.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
import zipfile
import zlib
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, Attachment, sniff_content_type
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.models import (
    DocumentNumberFormat,
    DocumentSeries,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger.chart import IMPORT_JOURNAL_ID
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    DuplicatePartyError,
    InvalidOrgnrError,
    LedgerError,
)
from myntos.domain.ledger.models import Company, Journal, Party, PartyType, Transaction
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.produkter import service as produkt_service
from myntos.domain.produkter.errors import DuplicateProductError, InvalidProductError
from myntos.domain.produkter.models import Product
from myntos.domain.skatt_ekstra._common import (
    ZERO,
    parse_decimal_text,
    parse_tabular_rows,
)
from myntos.domain.skatt_ekstra.errors import (
    InvalidMigrationDataError,
    InvoiceStartNumberConflictError,
)
from myntos.saft.archive import path_of as zip_path_of
from myntos.saft.formats.common import identify_program
from myntos.saft.models import ImportedDocument
from myntos.saft.reader import document_element as saft_document_element
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

MAX_ZIP_FILES = 500
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024  # 100 MiB uncompressed safety ceiling
_JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})

# Structured voucher directory names used by Fiken, Myntos dumps, and similar
# exports (e.g. ``bilag/2026/78-46-fiken-bilag-2026-03-30.jpg``).
_VOUCHER_DIR_NAMES = frozenset({"bilag", "bilagsvedlegg", "vouchers"})
# Export folders whose files are keyed by pay date, invoice number, or inbox
# order rather than accounting voucher number. Never guess a voucher from
# filenames inside these folders: archive them safely as unmatched instead.
_NON_VOUCHER_DIR_NAMES = frozenset(
    {
        "lønnsslipp",
        "lonnsslipp",
        "lønnsslipper",
        "lonnsslipper",
        "lønn",
        "lonn",
        "payslip",
        "payslips",
        "ehf",
        "innboks",
        "inbox",
        "bank",
        "kontoutskrift",
        "kontoutskrifter",
        "mva",
        "skatt",
        "a-melding",
        "amelding",
        "årsregnskap",
        "aarsregnskap",
        "rapporter",
        "tilbud",
        "ordre",
        "purring",
        "purringer",
    }
)
# EHF / Peppol UBL XML root elements archived byte-for-byte in ImportedDocument
# (bokføringsloven § 13 primary electronic documentation). HTML/SVG and DTDs are
# never archived here.
_ARCHIVABLE_XML_ROOTS = frozenset({"Invoice", "CreditNote", "StandardBusinessDocument", "Reminder"})
_IGNORED_XML_ROOTS = frozenset({"html", "svg"})
_XML_CONTENT_TYPE = "application/xml"
_SAFE_XML_ROOT_RE = re.compile(r"[^A-Za-z0-9_.:-]")

_YEAR_SEGMENT_RE = re.compile(r"^20\d{2}$")
_LEADING_NUM_RE = re.compile(r"^(\d{1,8})(?:$|[-_\s])")
_LEADING_YEAR_NUM_RE = re.compile(r"^(20\d{2})[-_](\d{1,8})(?:$|[-_\s])")
_ISO_DATE_RE = re.compile(
    r"(?<![0-9])(?:19|20)\d{2}([-_.])(?:0[1-9]|1[0-2])\1(?:0[1-9]|[12]\d|3[01])"
    r"(?:t\d{2}[:_-]\d{2}(?:[:_-]\d{2})?)?(?![0-9])",
    re.IGNORECASE,
)
_EURO_DATE_RE = re.compile(
    r"(?<![0-9])(?:0?[1-9]|[12]\d|3[01])([-_.])(?:0?[1-9]|1[0-2])\1(?:19|20)\d{2}(?![0-9])"
)
_YEAR_NUM_RE = re.compile(r"(?<![a-z0-9])(20\d{2})[-_](\d{1,8})(?![a-z0-9])")
_NUM_YEAR_RE = re.compile(r"(?<![a-z0-9])(\d{1,8})[-_](20\d{2})(?![a-z0-9])")
_EXPLICIT_VOUCHER_PREFIX_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:bilag|bilagsnr|voucher|postering|verifikat)[-_.\s#]*$"
)
_NON_VOUCHER_PREFIX_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:invoice|faktura|kreditnota|order|ordre|tilbud|ref|lønnsslipp|lonnsslipp|"
    r"payslip|mva|kontoutskrift|rapport|bank)[-_.\s#]*$"
)
_BILAG_NUM_RE = re.compile(
    r"(?<![a-z0-9])(?:bilag|bilagsnr|voucher|postering|verifikat)[-_.\s#]*(\d{1,8})(?![a-z0-9])"
)
_YEAR_MONTH_TX_RE = re.compile(r"^20\d{2}[-_](?:0[1-9]|1[0-2])$")
_SPLIT_TX_RE = re.compile(r"^(20\d{2})-(\d{1,8})(?:-\d{4})?$")
_SPLIT_PART_TX_RE = re.compile(r"^20\d{2}-\d{1,8}-\d{4}$")

# Thresholds for zero-PII anomaly logging at ERROR (reaches /drift/ without
# firing on ordinary valid or partial-year uploads).
_ANOMALY_COLLAPSE_THRESHOLD = 10
_ANOMALY_STRUCTURED_UNPARSED_MIN = 10
_ANOMALY_STRUCTURED_ZERO_MATCH_MIN = 10
_ANOMALY_UNSUPPORTED_XML_MIN = 3

_PRODUCT_HEADERS = frozenset(
    {
        "produktnummer",
        "produktkode",
        "varenr",
        "varenummer",
        "artikkelnr",
        "artikkelnummer",
        "product_number",
        "product_code",
        "itemcode",
        "item_code",
        "sku",
        "produktnavn",
        "varenavn",
        "artikkelnavn",
        "itemname",
        "item_name",
        "product_service_name",
        "product_name",
        "navn",
        "name",
        "enhetspris",
        "salgspris",
        "unit_price",
        "salesunitprice",
        "sales_unit_price",
    }
)

_PARTY_HEADERS = frozenset(
    {
        "kundenr",
        "kundenummer",
        "leverandornr",
        "leverandornummer",
        "kundenavn",
        "leverandornavn",
        "contactname",
        "contact_name",
        "customer",
        "customer_name",
        "supplier",
        "supplier_name",
        "vendor",
        "vendor_name",
        "orgnr",
        "organisasjonsnummer",
        "organisasjonsnr",
        "taxnumber",
        "tax_number",
        "navn",
        "firmanavn",
        "name",
    }
)


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val:
            return val
    return ""


def _parse_bool(raw: str, *, default: bool = True) -> bool:
    if not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "ja", "yes", "true", "aktiv", "active", "y"}:
        return True
    if lowered in {"0", "nei", "no", "false", "inaktiv", "inactive", "n"}:
        return False
    return default


def _normalize_sales_tax_code(raw: str, *, vat_registered: bool) -> str:
    cleaned = raw.strip().replace("%", "").replace(",", ".")
    if not cleaned:
        return "3" if vat_registered else "0"
    if cleaned in SALES_TAX_OPTIONS_BY_CODE:
        return cleaned
    lowered = cleaned.lower()
    if (
        lowered
        in {
            "25",
            "25.0",
            "25.00",
            "0.25",
            "høy",
            "hoy",
            "high",
            "standard",
            "output2",
            "tax on sales",
        }
        or "25" in lowered
    ):
        return "3"
    if lowered in {"15", "15.0", "15.00", "0.15", "middels", "mat"} or "15" in lowered:
        return "31"
    if lowered in {"12", "12.0", "12.00", "0.12", "lav", "low"} or "12" in lowered:
        return "33"
    if lowered in {
        "0",
        "0.0",
        "0.00",
        "ingen",
        "ingen mva",
        "fritatt",
        "avgiftsfri",
        "zero rated",
        "zero",
        "exempt",
        "tax exempt",
        "none",
        "no vat",
    }:
        return "5" if vat_registered else "0"
    return cleaned


# --- 1. Bulk Product CSV Import --------------------------------------------------


@dataclass(frozen=True)
class CsvRowOutcome:
    row_number: int
    identifier: str
    name: str
    status: str  # "created" | "preview" | "skipped_duplicate" | "error"
    message: str
    created_id: int | None = None


@dataclass(frozen=True)
class BulkCsvImportResult:
    dry_run: bool
    total_rows: int
    valid_rows: int
    created_count: int
    skipped_count: int
    error_count: int
    rows: tuple[CsvRowOutcome, ...]


async def import_products_csv(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    dry_run: bool = False,
) -> BulkCsvImportResult:
    """Import products from CSV or Excel ``.xlsx`` with dry-run preview."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidMigrationDataError("Filen er tom")
    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=("produkter", "products", "varer", "items", "artikler"),
        expected_headers=_PRODUCT_HEADERS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")

    existing_numbers = set(
        await db.scalars(select(Product.product_number).where(Product.company_id == company.id))
    )
    seen_numbers: set[str] = set()
    outcomes: list[CsvRowOutcome] = []
    valid_rows = 0
    created_count = 0
    skipped_count = 0
    error_count = 0

    for idx, row in enumerate(rows, start=1):
        prod_no = _pick(
            row,
            "produktnummer",
            "produktkode",
            "varenr",
            "varenummer",
            "artikkelnr",
            "artikkelnummer",
            "nummer",
            "nr",
            "product_number",
            "product_code",
            "itemcode",
            "item_code",
            "code",
            "sku",
        )
        name = _pick(
            row,
            "navn",
            "produktnavn",
            "varenavn",
            "artikkelnavn",
            "itemname",
            "item_name",
            "product_service_name",
            "product_name",
            "product_service",
            "name",
            "title",
        )
        description = (
            _pick(
                row, "beskrivelse", "description", "salesdescription", "sales_description", "tekst"
            )
            or None
        )
        unit = _pick(row, "enhet", "enhetsnavn", "unit") or "stk"
        raw_price = _pick(
            row,
            "enhetspris",
            "pris",
            "salgspris",
            "utpris",
            "pris_eks_mva",
            "unit_price",
            "salesunitprice",
            "sales_unit_price",
            "sales_price_rate",
            "sales_price",
            "price",
            "rate",
        )
        raw_cost = _pick(
            row,
            "kostpris",
            "innkjopspris",
            "innpris",
            "cost_price",
            "purchasesunitprice",
            "purchases_unit_price",
            "cost",
        )
        raw_tax = _pick(
            row,
            "mva_kode",
            "mvakode",
            "mva",
            "mva_sats",
            "mvasats",
            "tax_code",
            "vat_code",
            "salestaxtype",
            "sales_tax_type",
            "tax_rate",
        )
        sales_account = (
            _pick(
                row,
                "salgskonto",
                "konto",
                "inntektskonto",
                "sales_account_number",
                "sales_account",
                "salesaccount",
                "income_account",
                "account",
            )
            or None
        )
        if sales_account and " " in sales_account:
            sales_account = sales_account.split(" ", 1)[0].strip()
        active = _parse_bool(_pick(row, "aktiv", "active"), default=True)

        if not name:
            error_count += 1
            outcomes.append(CsvRowOutcome(idx, prod_no, "", "error", "produktnavn mangler"))
            continue

        unit_price = parse_decimal_text(raw_price, max_decimals=2) if raw_price else ZERO
        if unit_price is None or unit_price < ZERO:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, prod_no, name, "error", f"ugyldig enhetspris: {raw_price!r}")
            )
            continue

        cost_price: Decimal | None = None
        if raw_cost:
            cost_price = parse_decimal_text(raw_cost, max_decimals=2)
            if cost_price is None or cost_price < ZERO:
                error_count += 1
                outcomes.append(
                    CsvRowOutcome(idx, prod_no, name, "error", f"ugyldig kostpris: {raw_cost!r}")
                )
                continue

        tax_code = _normalize_sales_tax_code(raw_tax, vat_registered=company.vat_registered)
        if tax_code not in SALES_TAX_OPTIONS_BY_CODE:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, prod_no, name, "error", f"ugyldig mva-kode: {raw_tax!r}")
            )
            continue

        if prod_no and (prod_no in existing_numbers or prod_no in seen_numbers):
            skipped_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, prod_no, name, "skipped_duplicate", "produktnummeret finnes allerede"
                )
            )
            continue

        if prod_no:
            seen_numbers.add(prod_no)

        if dry_run:
            # Validate sales account existence without writing.
            try:
                chosen_acct = (
                    sales_account
                    if sales_account is not None
                    else SALES_TAX_OPTIONS_BY_CODE[tax_code].income_account
                )
                await produkt_service._validate_sales_account(db, company, chosen_acct)
            except InvalidProductError as error:
                error_count += 1
                outcomes.append(CsvRowOutcome(idx, prod_no, name, "error", str(error)))
                continue
            valid_rows += 1
            outcomes.append(
                CsvRowOutcome(idx, prod_no or "(auto)", name, "preview", "klar for import")
            )
            continue

        try:
            async with db.begin_nested():
                created = await produkt_service.create_product(
                    db,
                    company=company,
                    product_number=prod_no or None,
                    name=name,
                    description=description,
                    unit=unit,
                    unit_price=unit_price.quantize(Decimal("0.01")),
                    cost_price=(
                        cost_price.quantize(Decimal("0.01")) if cost_price is not None else None
                    ),
                    tax_code=tax_code,
                    sales_account_number=sales_account,
                    active=active,
                )
            existing_numbers.add(created.product_number)
            valid_rows += 1
            created_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, created.product_number, created.name, "created", "opprettet", created.id
                )
            )
        except DuplicateProductError as error:
            skipped_count += 1
            outcomes.append(CsvRowOutcome(idx, prod_no, name, "skipped_duplicate", str(error)))
        except InvalidProductError as error:
            error_count += 1
            outcomes.append(CsvRowOutcome(idx, prod_no, name, "error", str(error)))

    return BulkCsvImportResult(
        dry_run=dry_run,
        total_rows=len(rows),
        valid_rows=valid_rows,
        created_count=created_count,
        skipped_count=skipped_count,
        error_count=error_count,
        rows=tuple(outcomes),
    )


# --- 2. Bulk Customers / Suppliers CSV Import ------------------------------------


def _parse_party_type(raw: str, default: PartyType) -> PartyType | None:
    cleaned = raw.strip().lower()
    if not cleaned:
        return default
    if cleaned in {"kunde", "customer", "k", "c"}:
        return PartyType.KUNDE
    if cleaned in {"leverandor", "leverandør", "supplier", "vendor", "l", "s"}:
        return PartyType.LEVERANDOR
    return None


def _clean_orgnr_input(raw: str) -> str | None:
    cleaned = raw.strip().upper()
    if not cleaned:
        return None
    cleaned = cleaned.removeprefix("NO")
    cleaned = cleaned.removesuffix("MVA")
    digits = "".join(ch for ch in cleaned if ch.isdigit())
    return digits or None


async def import_parties_csv(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    default_party_type: PartyType = PartyType.KUNDE,
    dry_run: bool = False,
) -> BulkCsvImportResult:
    """Import customers and/or suppliers from CSV or Excel ``.xlsx`` with orgnr validation."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidMigrationDataError("Filen er tom")
    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=(
            "kunder",
            "leverand",
            "kontakter",
            "contacts",
            "customers",
            "suppliers",
            "vendors",
        ),
        expected_headers=_PARTY_HEADERS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")

    header_set = set(headers)
    has_supplier_cols = bool(
        header_set
        & {
            "leverandornr",
            "leverandornummer",
            "leverandornavn",
            "vendor",
            "vendor_name",
            "supplier_name",
        }
    )
    has_customer_cols = bool(
        header_set & {"kundenr", "kundenummer", "kundenavn", "customer", "customer_name"}
    )

    existing_keys: set[tuple[PartyType, str]] = {
        (row[0], str(row[1]))
        for row in (
            await db.execute(
                select(Party.party_type, Party.party_id).where(Party.company_id == company.id)
            )
        ).all()
    }
    seen_keys: set[tuple[PartyType, str]] = set()
    outcomes: list[CsvRowOutcome] = []
    valid_rows = 0
    created_count = 0
    skipped_count = 0
    error_count = 0

    for idx, row in enumerate(rows, start=1):
        raw_type = _pick(
            row, "type", "partstype", "party_type", "rolle", "kontakttype", "contact_type"
        )
        row_default = default_party_type
        if not raw_type:
            if has_supplier_cols and not has_customer_cols:
                row_default = PartyType.LEVERANDOR
            elif has_customer_cols and not has_supplier_cols:
                row_default = PartyType.KUNDE
            elif has_supplier_cols and has_customer_cols:
                sup_id = _pick(row, "leverandornr", "leverandornummer", "leverandornavn")
                cust_id = _pick(row, "kundenr", "kundenummer", "kundenavn")
                if sup_id and not cust_id:
                    row_default = PartyType.LEVERANDOR
                elif cust_id and not sup_id:
                    row_default = PartyType.KUNDE
        party_type = _parse_party_type(raw_type, row_default)
        party_id = _pick(
            row,
            "party_id",
            "kundenr",
            "kundenummer",
            "leverandornr",
            "leverandornummer",
            "kontaktnr",
            "accountnumber",
            "account_number",
            "customer_number",
            "supplier_number",
            "nummer",
            "nr",
            "id",
        )
        name = _pick(
            row,
            "navn",
            "kundenavn",
            "leverandornavn",
            "firmanavn",
            "selskap",
            "contactname",
            "contact_name",
            "customer",
            "customer_name",
            "supplier",
            "supplier_name",
            "vendor",
            "vendor_name",
            "company_name",
            "name",
            "company",
        )
        raw_orgnr = _pick(
            row,
            "orgnr",
            "organisasjonsnummer",
            "organisasjonsnr",
            "org_nr",
            "org_number",
            "orgnummer",
            "taxnumber",
            "tax_number",
            "vat_number",
            "business_id",
        )
        address = (
            _pick(
                row,
                "adresse",
                "gateadresse",
                "postadresse",
                "fakturadresse",
                "adresse_1",
                "address_line",
                "address_line_1",
                "address",
                "street_address",
                "poaddressline1",
                "saaddressline1",
                "billing_address",
            )
            or None
        )
        postal_code = (
            _pick(
                row,
                "postnr",
                "postnummer",
                "postal_code",
                "zip",
                "zipcode",
                "zip_code",
                "popostalcode",
                "sapostalcode",
            )
            or None
        )
        city = _pick(row, "poststed", "sted", "by", "city", "pocity", "sacity") or None
        country = (
            (_pick(row, "land", "landkode", "country", "pocountry", "sacountry") or "NO")
            .strip()
            .upper()[:2]
        )
        if len(country) != 2 or not country.isalpha():
            country = "NO"
        invoice_language = _pick(row, "sprak", "fakturasprak", "invoice_language") or None

        if party_type is None:
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, party_id, name, "error", f"ugyldig partstype: {raw_type!r}")
            )
            continue
        if not name:
            error_count += 1
            outcomes.append(CsvRowOutcome(idx, party_id, "", "error", "navn mangler"))
            continue

        cleaned_orgnr = _clean_orgnr_input(raw_orgnr)
        if cleaned_orgnr is not None:
            try:
                cleaned_orgnr = validate_orgnr(cleaned_orgnr)
            except InvalidOrgnrError as error:
                error_count += 1
                outcomes.append(CsvRowOutcome(idx, party_id, name, "error", str(error)))
                continue

        if party_id and (
            (party_type, party_id) in existing_keys or (party_type, party_id) in seen_keys
        ):
            skipped_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx,
                    party_id,
                    name,
                    "skipped_duplicate",
                    f"{party_type.value}-nummer {party_id} finnes allerede",
                )
            )
            continue

        if party_id:
            seen_keys.add((party_type, party_id))

        if dry_run:
            valid_rows += 1
            outcomes.append(
                CsvRowOutcome(idx, party_id or "(auto)", name, "preview", "klar for import")
            )
            continue

        try:
            async with db.begin_nested():
                created = await party_service.create_party(
                    db,
                    company=company,
                    party_type=party_type,
                    name=name,
                    orgnr=cleaned_orgnr,
                    party_id=party_id or None,
                    address_line=address,
                    postal_code=postal_code,
                    city=city,
                    country=country,
                    invoice_language=invoice_language,
                )
            existing_keys.add((created.party_type, created.party_id))
            valid_rows += 1
            created_count += 1
            outcomes.append(
                CsvRowOutcome(
                    idx, created.party_id, created.name, "created", "opprettet", created.id
                )
            )
        except DuplicatePartyError as error:
            skipped_count += 1
            outcomes.append(CsvRowOutcome(idx, party_id, name, "skipped_duplicate", str(error)))
        except LedgerError as error:
            if isinstance(error, ChartIncompleteError):
                logger.exception(
                    "Unexpected chart error importing party row %d for company %d", idx, company.id
                )
                error_count += 1
                outcomes.append(
                    CsvRowOutcome(idx, party_id, name, "error", "Kunne ikke opprette parten")
                )
            else:
                error_count += 1
                outcomes.append(CsvRowOutcome(idx, party_id, name, "error", str(error)))
        except Exception:
            logger.exception(
                "Unexpected error importing party row %d for company %d", idx, company.id
            )
            error_count += 1
            outcomes.append(
                CsvRowOutcome(idx, party_id, name, "error", "Kunne ikke opprette parten")
            )

    return BulkCsvImportResult(
        dry_run=dry_run,
        total_rows=len(rows),
        valid_rows=valid_rows,
        created_count=created_count,
        skipped_count=skipped_count,
        error_count=error_count,
        rows=tuple(outcomes),
    )


# --- 3. Invoice Number Continuation ----------------------------------------------


@dataclass(frozen=True)
class InvoiceStartNumberResult:
    previous_next_number: int
    next_number: int
    highest_issued_number: int | None


async def set_invoice_start_number(
    db: AsyncSession,
    *,
    company: Company,
    start_number: int,
) -> InvoiceStartNumberResult:
    """Safely advance ``DocumentSeries.next_number`` without ever going backwards.

    Enforces bokføringsforskriften § 5-1-3: the next invoice number can move
    forward (e.g., to continue a series migrated from Fiken or Tripletex), but
    can never move below the current ``next_number`` or at/below any already-issued
    invoice number in this company.
    """
    if start_number < 1:
        raise InvalidMigrationDataError("startnummer for fakturaserien må være minst 1")
    if start_number > 999_999_999:
        raise InvalidMigrationDataError("startnummer for fakturaserien er for høyt")

    series = await db.scalar(
        select(DocumentSeries).where(DocumentSeries.company_id == company.id).with_for_update()
    )
    previous_next = series.next_number if series is not None else 1

    issued_numbers = list(
        await db.scalars(
            select(SalesDocument.document_number).where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_number.is_not(None),
            )
        )
    )
    numeric_issued = [int(num) for num in issued_numbers if num is not None and num.isdigit()]
    highest_issued = max(numeric_issued) if numeric_issued else None

    minimum_allowed = max(previous_next, (highest_issued + 1) if highest_issued is not None else 1)
    if start_number < minimum_allowed:
        raise InvoiceStartNumberConflictError(
            f"kan ikke sette startnummer til {start_number}: fakturaserien kan ikke gå "
            f"bakover (neste tillatte nummer er minst {minimum_allowed})"
        )

    if series is None:
        series = DocumentSeries(
            company_id=company.id,
            number_format=DocumentNumberFormat.SEQUENTIAL,
            next_number=start_number,
        )
        db.add(series)
    else:
        series.number_format = DocumentNumberFormat.SEQUENTIAL
        series.next_number = start_number
    await db.flush()

    return InvoiceStartNumberResult(
        previous_next_number=previous_next,
        next_number=series.next_number,
        highest_issued_number=highest_issued,
    )


# --- 4. Generic Bilag ZIP Matcher ------------------------------------------------


@dataclass(frozen=True)
class BilagZipItemOutcome:
    path: str
    filename: str
    content_type: str | None
    byte_size: int
    # "matched" | "archived_unmatched" | "skipped_duplicate" | "skipped_unsupported" | "error"
    status: str
    message: str
    matched_voucher_id: int | None = None
    matched_voucher_no: str | None = None
    attachment_id: int | None = None
    imported_document_id: int | None = None


@dataclass(frozen=True)
class BilagZipImportResult:
    export_name: str
    dry_run: bool
    total_files: int
    matched_count: int
    archived_unmatched_count: int
    skipped_count: int
    items: tuple[BilagZipItemOutcome, ...]


def _is_junk_member(info: zipfile.ZipInfo, path: str) -> bool:
    if info.is_dir() or not path:
        return True
    lower = path.lower()
    name = lower.rsplit("/", 1)[-1]
    return lower.startswith("__macosx/") or name in _JUNK_NAMES or name.startswith("._")


def _base_voucher_key(tx: Transaction) -> tuple[int, int] | None:
    """Base ``(year, number)`` shared by a voucher and any date-split parts (``2026-246-1010``)."""
    m = _SPLIT_TX_RE.match(tx.transaction_id.strip())
    if m is not None:
        return int(m.group(1)), int(m.group(2))
    _, sep, tail = tx.transaction_id.partition("-")
    num_str = (
        tail
        if sep and tail.isdigit()
        else (tx.transaction_id if tx.transaction_id.isdigit() else "")
    )
    if num_str:
        return tx.financial_year, int(num_str)
    return None


def _unique_voucher_group(
    candidates: list[Transaction],
    *,
    prefer_journal_id: int | None = None,
) -> list[Transaction] | None:
    """Return all date-split parts of ONE voucher in ONE journal, else None.

    Never merges transactions from different journals (e.g. an imported Fiken
    voucher ``IMPORT 2026-1`` and a native Myntos bank voucher ``B 2026-0001``
    both share base key ``(2026, 1)`` but are unrelated entries). When
    ``prefer_journal_id`` is given (the ``IMPORT`` journal during migration ZIP
    matching) and candidates span multiple journals, narrows to ``IMPORT`` if
    it uniquely holds the voucher; otherwise refuses to guess.
    """
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates
    journal_ids = {tx.journal_id for tx in candidates}
    if len(journal_ids) > 1:
        if prefer_journal_id is not None:
            preferred = [tx for tx in candidates if tx.journal_id == prefer_journal_id]
            if preferred:
                return _unique_voucher_group(preferred)
        return None
    keys = {_base_voucher_key(tx) for tx in candidates}
    if len(keys) == 1 and None not in keys:
        return sorted(candidates, key=lambda t: (t.transaction_date, t.transaction_id))
    return None


@dataclass(frozen=True)
class _VoucherMatchResult:
    vouchers: list[Transaction]
    #: Financial year from a structured ``bilag/<YYYY>/...`` folder when present.
    structured_year: int | None = None
    #: True when the path sat inside ``bilag/<YYYY>/`` and carried an explicit
    #: voucher number/ID (even if that voucher is not imported yet).
    structured_key_parsed: bool = False


def _strip_dates(text: str) -> str:
    """Blank out full calendar dates so YYYY-MM-DD / DD.MM.YYYY never look like voucher IDs."""
    cleaned = _ISO_DATE_RE.sub(" ", text)
    return _EURO_DATE_RE.sub(" ", cleaned)


def _is_two_digit_month(num_str: str) -> bool:
    return len(num_str) == 2 and 1 <= int(num_str) <= 12


def _structured_bilag_dir(dirs: list[str]) -> tuple[int, list[str]] | None:
    """Return ``(year, sub_dirs)`` for ``.../bilag/<YYYY>/...`` or ``.../<YYYY>/bilag/...``."""
    for idx in range(len(dirs) - 1):
        first = dirs[idx]
        second = dirs[idx + 1]
        if first in _VOUCHER_DIR_NAMES and _YEAR_SEGMENT_RE.match(second):
            return int(second), dirs[idx + 2 :]
        if _YEAR_SEGMENT_RE.match(first) and second in _VOUCHER_DIR_NAMES:
            return int(first), dirs[idx + 2 :]
    return None


def _unique_group_from_candidates(candidates: list[list[Transaction]]) -> list[Transaction]:
    """Return the single unambiguous voucher group, or ``[]`` when zero or conflicting."""
    by_identity: dict[tuple[int, ...], list[Transaction]] = {}
    for group in candidates:
        if not group:
            continue
        identity = tuple(tx.id for tx in group)
        by_identity.setdefault(identity, group)
    if len(by_identity) == 1:
        return next(iter(by_identity.values()))
    return []


def _bounded_occurrences(text: str, needle: str) -> list[tuple[int, int]]:
    """All ``(start, end)`` spans of ``needle`` in ``text`` bounded by non-alphanumerics."""
    spans: list[tuple[int, int]] = []
    pos = 0
    nlen = len(needle)
    tlen = len(text)
    while True:
        idx = text.find(needle, pos)
        if idx == -1:
            break
        end = idx + nlen
        left_ok = idx == 0 or not text[idx - 1].isalnum()
        right_ok = end == tlen or not text[end].isalnum()
        if left_ok and right_ok:
            spans.append((idx, end))
        pos = idx + 1
    return spans


def _is_covered(span: tuple[int, int], covered: list[tuple[int, int]]) -> bool:
    return any(c_start <= span[0] and span[1] <= c_end for c_start, c_end in covered)


def _match_filename_vouchers(
    lower_stem: str,
    *,
    in_bilag_dir: bool,
    restrict_year: int | None,
    import_journal_id: int | None,
    by_exact_tx_id: dict[str, list[Transaction]],
    by_source_doc: dict[str, list[Transaction]],
    by_year_and_num: dict[tuple[int, int], list[Transaction]],
    by_plain_num: dict[int, list[Transaction]],
) -> list[Transaction]:
    cleaned_stem = _strip_dates(lower_stem)

    def _filter_year(txs: list[Transaction]) -> list[Transaction]:
        if restrict_year is None:
            return txs
        return [tx for tx in txs if tx.financial_year == restrict_year]

    # 1. Exact transaction_id token match (strict non-alphanumeric boundaries,
    #    dates already stripped, YYYY-MM requires explicit voucher context so
    #    payslips like "lønnsslipp-2024-10-ola.pdf" never match voucher 2024-10,
    #    and invoice/order prefixes never match voucher numbers).
    step1_groups: list[list[Transaction]] = []
    step1_secondary: list[list[Transaction]] = []
    covered_spans: list[tuple[int, int]] = []
    for tx_key in sorted(by_exact_tx_id.keys(), key=len, reverse=True):
        if len(tx_key) < 4 or tx_key not in cleaned_stem:
            continue
        group = _unique_voucher_group(_filter_year(by_exact_tx_id[tx_key]))
        if group is None:
            continue
        looks_like_year_month = bool(_YEAR_MONTH_TX_RE.match(tx_key))
        m_simple = _YEAR_NUM_RE.fullmatch(tx_key)
        is_zero_padded = bool(
            m_simple is not None
            and len(m_simple.group(2)) >= 4
            and m_simple.group(2).startswith("0")
        )
        is_simple_year_num = m_simple is not None and not is_zero_padded
        for span in _bounded_occurrences(cleaned_stem, tx_key):
            if _is_covered(span, covered_spans):
                continue
            prefix = cleaned_stem[: span[0]]
            if _NON_VOUCHER_PREFIX_RE.search(prefix):
                continue
            has_voucher_prefix = bool(_EXPLICIT_VOUCHER_PREFIX_RE.search(prefix))
            at_start = span[0] == 0
            if looks_like_year_month:
                if not (has_voucher_prefix or (in_bilag_dir and at_start)):
                    continue
            elif is_simple_year_num and not (at_start or has_voucher_prefix or in_bilag_dir):
                covered_spans.append(span)
                step1_secondary.append(group)
                continue
            covered_spans.append(span)
            step1_groups.append(group)
    if step1_groups:
        return _unique_group_from_candidates(step1_groups + step1_secondary)

    # 2. Exact source_document_id token match (bounded, >= 4 chars, never bare year/month).
    step2_groups: list[list[Transaction]] = []
    src_covered: list[tuple[int, int]] = []
    for src_key in sorted(by_source_doc.keys(), key=len, reverse=True):
        if len(src_key) < 4 or src_key not in cleaned_stem:
            continue
        if src_key.isdigit() and 1900 <= int(src_key) <= 2100:
            continue
        if _YEAR_MONTH_TX_RE.match(src_key):
            continue
        group = _unique_voucher_group(_filter_year(by_source_doc[src_key]))
        if group is None:
            continue
        for span in _bounded_occurrences(cleaned_stem, src_key):
            if _is_covered(span, src_covered):
                continue
            src_covered.append(span)
            step2_groups.append(group)
    if step2_groups:
        return _unique_group_from_candidates(step2_groups)

    # 3a. Year-Number pattern like 2026-0042 or 2026_42 (stem only, dates stripped).
    step3a_groups: list[list[Transaction]] = []
    for match in _YEAR_NUM_RE.finditer(cleaned_stem):
        yr = int(match.group(1))
        if restrict_year is not None and yr != restrict_year:
            continue
        num_str = match.group(2)
        num = int(num_str)
        prefix = cleaned_stem[: match.start(1)]
        if _NON_VOUCHER_PREFIX_RE.search(prefix):
            continue
        has_voucher_prefix = bool(_EXPLICIT_VOUCHER_PREFIX_RE.search(prefix))
        at_start = match.start(1) == 0
        is_zero_padded = len(num_str) >= 4 and num_str.startswith("0")
        if _is_two_digit_month(num_str):
            if not (has_voucher_prefix or (in_bilag_dir and at_start)):
                continue
        elif not (at_start or has_voucher_prefix or in_bilag_dir or is_zero_padded):
            continue
        group = _unique_voucher_group(
            _filter_year(by_year_and_num.get((yr, num), [])),
            prefer_journal_id=import_journal_id,
        )
        if group is not None:
            step3a_groups.append(group)
    if step3a_groups:
        return _unique_group_from_candidates(step3a_groups)

    # 3b. Number-Year pattern like Tripletex's Bilag-240-2026.pdf or 500165-2026.pdf.
    step3b_groups: list[list[Transaction]] = []
    for match in _NUM_YEAR_RE.finditer(cleaned_stem):
        num_str = match.group(1)
        num = int(num_str)
        yr = int(match.group(2))
        if restrict_year is not None and yr != restrict_year:
            continue
        prefix = cleaned_stem[: match.start(1)]
        if _NON_VOUCHER_PREFIX_RE.search(prefix):
            continue
        has_voucher_prefix = bool(_EXPLICIT_VOUCHER_PREFIX_RE.search(prefix))
        at_start = match.start(1) == 0
        if _is_two_digit_month(num_str):
            if not (has_voucher_prefix or (in_bilag_dir and at_start)):
                continue
        elif not (at_start or has_voucher_prefix or in_bilag_dir):
            continue
        group = _unique_voucher_group(
            _filter_year(by_year_and_num.get((yr, num), [])),
            prefer_journal_id=import_journal_id,
        )
        if group is not None:
            step3b_groups.append(group)
    if step3b_groups:
        return _unique_group_from_candidates(step3b_groups)

    # 4. Explicit voucher keyword prefix without year (e.g. bilag-42.pdf, voucher_42.pdf).
    #    Never uses "faktura", "nr", or bare "v", and never matches arbitrary numbers.
    step4_groups: list[list[Transaction]] = []
    for match in _BILAG_NUM_RE.finditer(cleaned_stem):
        num = int(match.group(1))
        if 1900 <= num <= 2100:
            continue
        group = _unique_voucher_group(
            _filter_year(by_plain_num.get(num, [])),
            prefer_journal_id=import_journal_id,
        )
        if group is not None:
            step4_groups.append(group)
    if step4_groups:
        return _unique_group_from_candidates(step4_groups)

    return []


def _match_vouchers(
    path: str,
    *,
    by_exact_tx_id: dict[str, list[Transaction]],
    by_source_doc: dict[str, list[Transaction]],
    by_year_and_num: dict[tuple[int, int], list[Transaction]],
    by_plain_num: dict[int, list[Transaction]],
    import_journal_id: int | None = None,
) -> _VoucherMatchResult:
    """Match an archive member path to its unique voucher (or split parts).

    Because the bilag archive is append-only (bokføringsloven § 13), an
    ambiguous or uncertain file must return no match (so it is archived safely
    in ``ImportedDocument``) rather than risk attaching to the wrong voucher.
    """
    lower_path = path.lower()
    parts = [p for p in lower_path.split("/") if p]
    if not parts:
        return _VoucherMatchResult(vouchers=[])
    dirs = parts[:-1]
    lower_stem = parts[-1].rsplit(".", 1)[0]

    # 0. Authoritative structured voucher folder:
    #    ``bilag/<YYYY>/<nr>-...`` (Fiken), ``bilag/<YYYY>/<YYYY>-<nr>_...`` (Myntos),
    #    ``bilag/<YYYY>/<nr>/...``, or ``<YYYY>/bilag/...``.
    structured = _structured_bilag_dir(dirs)
    if structured is not None:
        folder_year, sub_dirs = structured
        if sub_dirs:
            seg = sub_dirs[0]
            if seg in by_exact_tx_id:
                group = _unique_voucher_group(
                    [tx for tx in by_exact_tx_id[seg] if tx.financial_year == folder_year]
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )
            if seg.isdigit() and 1 <= len(seg) <= 8:
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(seg)), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )
            m_sub = _LEADING_YEAR_NUM_RE.fullmatch(seg)
            if m_sub is not None and int(m_sub.group(1)) == folder_year:
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(m_sub.group(2))), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )
            vouchers = _match_filename_vouchers(
                lower_stem,
                in_bilag_dir=True,
                restrict_year=folder_year,
                import_journal_id=import_journal_id,
                by_exact_tx_id=by_exact_tx_id,
                by_source_doc=by_source_doc,
                by_year_and_num=by_year_and_num,
                by_plain_num=by_plain_num,
            )
            return _VoucherMatchResult(
                vouchers=vouchers,
                structured_year=folder_year,
                structured_key_parsed=bool(vouchers),
            )

        # File directly inside ``bilag/<YYYY>/``: ignore leading full calendar dates
        # (``2026-03-30-kvittering.pdf`` or ``30.03.2026-kvittering.pdf``).
        if not (_ISO_DATE_RE.match(lower_stem) or _EURO_DATE_RE.match(lower_stem)):
            # 0a. Exact transaction_id prefix (e.g. ``2026-0001_01_kvittering.pdf``
            #     or multi-journal ``2026-k-10_01_doc.pdf``).
            year_prefix = f"{folder_year}-"
            has_year_as_voucher_num = (folder_year, folder_year) in by_year_and_num
            for tx_key in sorted(by_exact_tx_id.keys(), key=len, reverse=True):
                if len(tx_key) < 4 or not lower_stem.startswith(tx_key):
                    continue
                end = len(tx_key)
                if end < len(lower_stem) and lower_stem[end] not in "-_ ":
                    continue
                if has_year_as_voucher_num and tx_key.startswith(year_prefix):
                    tail = tx_key[len(year_prefix) :]
                    if tail.isdigit() and not tail.startswith("0"):
                        return _VoucherMatchResult(
                            vouchers=[],
                            structured_year=folder_year,
                            structured_key_parsed=True,
                        )
                group = _unique_voucher_group(
                    [tx for tx in by_exact_tx_id[tx_key] if tx.financial_year == folder_year]
                )
                if group is not None:
                    base_key = _base_voucher_key(group[0])
                    if base_key is not None and not _SPLIT_PART_TX_RE.match(tx_key):
                        same_journal = [
                            tx
                            for tx in by_year_and_num.get(base_key, [])
                            if tx.journal_id == group[0].journal_id
                        ]
                        full_group = _unique_voucher_group(same_journal)
                        if full_group is not None:
                            group = full_group
                    return _VoucherMatchResult(
                        vouchers=group,
                        structured_year=folder_year,
                        structured_key_parsed=True,
                    )

            # 0b. Leading ``<YYYY>-<nr>`` / ``<YYYY>_<nr>`` matching ``folder_year``.
            m_yn = _LEADING_YEAR_NUM_RE.match(lower_stem)
            if m_yn is not None and int(m_yn.group(1)) == folder_year:
                num_str = m_yn.group(2)
                if has_year_as_voucher_num and not num_str.startswith("0"):
                    return _VoucherMatchResult(
                        vouchers=[],
                        structured_year=folder_year,
                        structured_key_parsed=True,
                    )
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(num_str)), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )

            # 0c. Fiken's exact layout: ``bilag/<YYYY>/<bilagsnr>-<vedleggsid>-...``
            #     (also ``<bilagsnr>_...``, ``<bilagsnr> ...``, or ``<bilagsnr>.pdf``).
            #     Authoritative: if ``(folder_year, num)`` is not in the books, stop
            #     instead of falling through to later attachment IDs or dates.
            m_num = _LEADING_NUM_RE.match(lower_stem)
            if m_num is not None:
                group = _unique_voucher_group(
                    by_year_and_num.get((folder_year, int(m_num.group(1))), []),
                    prefer_journal_id=import_journal_id,
                )
                return _VoucherMatchResult(
                    vouchers=group or [],
                    structured_year=folder_year,
                    structured_key_parsed=True,
                )

        # Named file inside ``bilag/<YYYY>/`` (e.g. ``bilag/2026/Bilag-78-2026.pdf``).
        vouchers = _match_filename_vouchers(
            lower_stem,
            in_bilag_dir=True,
            restrict_year=folder_year,
            import_journal_id=import_journal_id,
            by_exact_tx_id=by_exact_tx_id,
            by_source_doc=by_source_doc,
            by_year_and_num=by_year_and_num,
            by_plain_num=by_plain_num,
        )
        return _VoucherMatchResult(
            vouchers=vouchers,
            structured_year=folder_year,
            structured_key_parsed=bool(vouchers),
        )

    # Non-voucher export directories (payslips, EHF, inbox, bank statements, reports)
    # never carry reliable voucher numbers in filenames.
    in_bilag_dir = any(d in _VOUCHER_DIR_NAMES for d in dirs)
    if not in_bilag_dir and any(d in _NON_VOUCHER_DIR_NAMES for d in dirs):
        return _VoucherMatchResult(vouchers=[])

    vouchers = _match_filename_vouchers(
        lower_stem,
        in_bilag_dir=in_bilag_dir,
        restrict_year=None,
        import_journal_id=import_journal_id,
        by_exact_tx_id=by_exact_tx_id,
        by_source_doc=by_source_doc,
        by_year_and_num=by_year_and_num,
        by_plain_num=by_plain_num,
    )
    return _VoucherMatchResult(vouchers=vouchers)


def _sniff_archivable_xml(content: bytes) -> tuple[str | None, str | None]:
    """Return ``("application/xml", None)`` for EHF/UBL XML, or ``(None, unknown_root)``."""
    element = saft_document_element(io.BytesIO(content))
    if element is None:
        return None, None
    _, local = element
    if local in _ARCHIVABLE_XML_ROOTS:
        return _XML_CONTENT_TYPE, None
    if local.lower() in _IGNORED_XML_ROOTS:
        return None, None
    safe_root = _SAFE_XML_ROOT_RE.sub("", local)[:40]
    return None, safe_root or None


def _safe_software_label(software: str | None) -> str:
    """Zero-PII software label for server logs (never logs arbitrary user text)."""
    if not software or not software.strip():
        return "none"
    prog = identify_program(software=software)
    return prog.slug if prog is not None else "custom"


async def import_bilag_zip(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    raw_zip: bytes,
    export_name: str = "bilag-eksport.zip",
    software: str | None = None,
    dry_run: bool = False,
    uploaded_by_user_id: int | None = None,
) -> BilagZipImportResult:
    """Unpack a generic accounting bilag ZIP, match to posted vouchers, and archive the rest."""
    if not raw_zip:
        raise InvalidMigrationDataError("ZIP-filen er tom")
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw_zip))
    except zipfile.BadZipFile as error:
        raise InvalidMigrationDataError("filen er ikke et gyldig ZIP-arkiv") from error

    # Load company's posted non-reversal vouchers strictly scoped to company.id.
    import_journal_id = await db.scalar(
        select(Journal.id).where(
            Journal.company_id == company.id, Journal.journal_id == IMPORT_JOURNAL_ID
        )
    )
    vouchers = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
            )
        )
    )
    by_exact_tx_id: dict[str, list[Transaction]] = {}
    by_source_doc: dict[str, list[Transaction]] = {}
    by_year_and_num: dict[tuple[int, int], list[Transaction]] = {}
    by_plain_num: dict[int, list[Transaction]] = {}

    for tx in vouchers:
        tx_key = tx.transaction_id.strip().lower()
        if tx_key:
            by_exact_tx_id.setdefault(tx_key, []).append(tx)
        if tx.source_document_id and tx.source_document_id.strip():
            s_key = tx.source_document_id.strip().lower()
            by_source_doc.setdefault(s_key, []).append(tx)
        base = _base_voucher_key(tx)
        if base is not None:
            yr, num = base
            by_year_and_num.setdefault((yr, num), []).append(tx)
            by_plain_num.setdefault(num, []).append(tx)

    existing_att_hashes: set[tuple[int, str]] = {
        (int(row[0]), str(row[1]))
        for row in (
            await db.execute(
                select(Attachment.transaction_pk, Attachment.sha256).where(
                    Attachment.company_id == company.id
                )
            )
        ).all()
    }
    existing_imp_hashes: set[tuple[str, str]] = {
        (str(row[0]), str(row[1]))
        for row in (
            await db.execute(
                select(ImportedDocument.path, ImportedDocument.sha256).where(
                    ImportedDocument.company_id == company.id
                )
            )
        ).all()
    }

    items: list[BilagZipItemOutcome] = []
    matched_count = 0
    archived_unmatched_count = 0
    skipped_count = 0
    total_unpacked = 0
    processed_files = 0
    voucher_years: set[int] = {tx.financial_year for tx in vouchers}
    structured_existing_year_total = 0
    structured_existing_year_matched = 0
    structured_existing_year_unparsed = 0
    unstructured_voucher_hits: dict[int, int] = {}
    unrecognized_xml_count = 0
    unrecognized_xml_roots: list[str] = []
    extract_error_count = 0

    with archive:
        for info in archive.infolist():
            member_path = zip_path_of(info)
            if _is_junk_member(info, member_path):
                continue
            processed_files += 1
            if processed_files > MAX_ZIP_FILES:
                skipped_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=member_path.rsplit("/", 1)[-1],
                        content_type=None,
                        byte_size=info.file_size,
                        status="error",
                        message=f"overstiger grensen på {MAX_ZIP_FILES} filer per opplasting",
                    )
                )
                break
            if info.flag_bits & 0x1:
                skipped_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=member_path.rsplit("/", 1)[-1],
                        content_type=None,
                        byte_size=info.file_size,
                        status="error",
                        message="filen er passordbeskyttet",
                    )
                )
                continue
            if info.file_size > MAX_ATTACHMENT_BYTES:
                skipped_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=member_path.rsplit("/", 1)[-1],
                        content_type=None,
                        byte_size=info.file_size,
                        status="error",
                        message="filen er større enn 25 MB",
                    )
                )
                continue

            # Stream-decompress in chunks so a spoofed ZIP header file_size can
            # never exhaust RAM past MAX_ATTACHMENT_BYTES or MAX_ZIP_TOTAL_BYTES.
            pieces: list[bytes] = []
            member_bytes = 0
            too_large_member = False
            try:
                with archive.open(info) as stream:
                    while chunk := stream.read(65536):
                        member_bytes += len(chunk)
                        if total_unpacked + member_bytes > MAX_ZIP_TOTAL_BYTES:
                            raise InvalidMigrationDataError(
                                "ZIP-arkivet pakker ut mer enn 100 MB og ble stoppet av "
                                "sikkerhetshensyn"
                            )
                        if member_bytes > MAX_ATTACHMENT_BYTES:
                            too_large_member = True
                            break
                        pieces.append(chunk)
            except (
                zipfile.BadZipFile,
                RuntimeError,
                EOFError,
                zlib.error,
                NotImplementedError,
            ) as error:
                skipped_count += 1
                extract_error_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=member_path.rsplit("/", 1)[-1],
                        content_type=None,
                        byte_size=info.file_size,
                        status="error",
                        message=f"kunne ikke pakke ut filen: {error}",
                    )
                )
                continue

            if too_large_member:
                skipped_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=member_path.rsplit("/", 1)[-1],
                        content_type=None,
                        byte_size=member_bytes,
                        status="error",
                        message="filen er større enn 25 MB",
                    )
                )
                continue

            content = b"".join(pieces)
            total_unpacked += len(content)
            if total_unpacked > MAX_ZIP_TOTAL_BYTES:
                raise InvalidMigrationDataError(
                    "ZIP-arkivet pakker ut mer enn 100 MB og ble stoppet av sikkerhetshensyn"
                )
            if not content or len(content) > MAX_ATTACHMENT_BYTES:
                skipped_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=member_path.rsplit("/", 1)[-1],
                        content_type=None,
                        byte_size=len(content),
                        status="skipped_unsupported",
                        message="filen er tom eller for stor",
                    )
                )
                continue

            sniffed = sniff_content_type(content)
            is_xml_doc = False
            if sniffed is None:
                xml_type, unknown_xml_root = _sniff_archivable_xml(content)
                if xml_type is not None:
                    sniffed = xml_type
                    is_xml_doc = True
                else:
                    if unknown_xml_root is not None:
                        unrecognized_xml_count += 1
                        if (
                            unknown_xml_root not in unrecognized_xml_roots
                            and len(unrecognized_xml_roots) < 5
                        ):
                            unrecognized_xml_roots.append(unknown_xml_root)
                    skipped_count += 1
                    items.append(
                        BilagZipItemOutcome(
                            path=member_path,
                            filename=member_path.rsplit("/", 1)[-1],
                            content_type=None,
                            byte_size=len(content),
                            status="skipped_unsupported",
                            message=(
                                "ikke støttet bilagsformat (bare PDF, bilder og EHF/XML støttes)"
                            ),
                        )
                    )
                    continue

            display_name = bilag_service.sanitise_filename(member_path, content_type=sniffed)
            digest = hashlib.sha256(content).hexdigest()
            if is_xml_doc:
                # EHF/UBL XML documents cannot be stored on bilag_attachment
                # (which accepts PDF and images only); archive them byte-for-byte
                # in the append-only ImportedDocument store for § 13 retention.
                match_result = _VoucherMatchResult(vouchers=[])
            else:
                match_result = _match_vouchers(
                    member_path,
                    by_exact_tx_id=by_exact_tx_id,
                    by_source_doc=by_source_doc,
                    by_year_and_num=by_year_and_num,
                    by_plain_num=by_plain_num,
                    import_journal_id=import_journal_id,
                )
                if (
                    match_result.structured_year is not None
                    and match_result.structured_year in voucher_years
                ):
                    structured_existing_year_total += 1
                    if match_result.vouchers:
                        structured_existing_year_matched += 1
                    elif not match_result.structured_key_parsed:
                        structured_existing_year_unparsed += 1
            matched_txs = match_result.vouchers

            if matched_txs:
                primary_tx = matched_txs[0]
                if not match_result.structured_key_parsed:
                    unstructured_voucher_hits[primary_tx.id] = (
                        unstructured_voucher_hits.get(primary_tx.id, 0) + 1
                    )
                pending_txs = [
                    tx for tx in matched_txs if (tx.id, digest) not in existing_att_hashes
                ]
                if not pending_txs:
                    skipped_count += 1
                    items.append(
                        BilagZipItemOutcome(
                            path=member_path,
                            filename=display_name,
                            content_type=sniffed,
                            byte_size=len(content),
                            status="skipped_duplicate",
                            message=f"allerede vedlagt bilag {primary_tx.transaction_id}",
                            matched_voucher_id=primary_tx.id,
                            matched_voucher_no=primary_tx.transaction_id,
                        )
                    )
                    continue
                voucher_label = (
                    primary_tx.transaction_id
                    if len(pending_txs) == 1
                    else ", ".join(tx.transaction_id for tx in pending_txs)
                )
                if dry_run:
                    matched_count += 1
                    items.append(
                        BilagZipItemOutcome(
                            path=member_path,
                            filename=display_name,
                            content_type=sniffed,
                            byte_size=len(content),
                            status="matched",
                            message=f"matcher bilag {voucher_label} (forhåndsvisning)",
                            matched_voucher_id=primary_tx.id,
                            matched_voucher_no=primary_tx.transaction_id,
                        )
                    )
                    continue

                first_att_id: int | None = None
                for target_tx in pending_txs:
                    att = await bilag_service.attach_document(
                        db,
                        storage,
                        company=company,
                        transaction=target_tx,
                        content=content,
                        filename=display_name,
                        uploaded_by_user_id=uploaded_by_user_id,
                        content_type=sniffed,
                    )
                    existing_att_hashes.add((target_tx.id, digest))
                    if first_att_id is None:
                        first_att_id = att.id
                matched_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=display_name,
                        content_type=sniffed,
                        byte_size=len(content),
                        status="matched",
                        message=f"vedlagt bilag {voucher_label}",
                        matched_voucher_id=primary_tx.id,
                        matched_voucher_no=primary_tx.transaction_id,
                        attachment_id=first_att_id,
                    )
                )
            else:
                if (member_path, digest) in existing_imp_hashes:
                    skipped_count += 1
                    dup_msg = (
                        "allerede lagret i dokumentarkivet (EHF/XML)"
                        if is_xml_doc
                        else "allerede lagret i dokumentarkivet (ingen bilagsmatch)"
                    )
                    items.append(
                        BilagZipItemOutcome(
                            path=member_path,
                            filename=display_name,
                            content_type=sniffed,
                            byte_size=len(content),
                            status="skipped_duplicate",
                            message=dup_msg,
                        )
                    )
                    continue
                if dry_run:
                    archived_unmatched_count += 1
                    preview_msg = (
                        "EHF/XML-dokument; lagres i dokumentarkivet"
                        if is_xml_doc
                        else "ingen bilagsmatch; lagres i uavhengig bilagsarkiv"
                    )
                    items.append(
                        BilagZipItemOutcome(
                            path=member_path,
                            filename=display_name,
                            content_type=sniffed,
                            byte_size=len(content),
                            status="archived_unmatched",
                            message=preview_msg,
                        )
                    )
                    continue

                storage_key = await storage.save(
                    content=content, filename=display_name, content_type=sniffed
                )
                doc = ImportedDocument(
                    company_id=company.id,
                    import_id=None,
                    software=software[:255] if software else None,
                    export_name=export_name[:255],
                    path=member_path[:1024],
                    filename=display_name[:255],
                    content_type=sniffed[:127],
                    byte_size=len(content),
                    sha256=digest,
                    storage_key=storage_key,
                    kept_at=utc_now(),
                    kept_by_user_id=uploaded_by_user_id,
                )
                db.add(doc)
                await db.flush()
                existing_imp_hashes.add((member_path, digest))
                archived_unmatched_count += 1
                archived_msg = (
                    "EHF/XML-dokument lagret i dokumentarkivet"
                    if is_xml_doc
                    else "lagret i uavhengig bilagsarkiv (ingen direkte bilagsmatch)"
                )
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=display_name,
                        content_type=sniffed,
                        byte_size=len(content),
                        status="archived_unmatched",
                        message=archived_msg,
                        imported_document_id=doc.id,
                    )
                )

    software_label = _safe_software_label(software)
    max_unstructured_hits = max(unstructured_voucher_hits.values(), default=0)
    if max_unstructured_hits >= _ANOMALY_COLLAPSE_THRESHOLD:
        logger.error(
            "Bilag ZIP matcher collapsed %d unstructured files onto a single voucher "
            "(software=%s, dry_run=%s)",
            max_unstructured_hits,
            software_label,
            dry_run,
        )
    if (
        structured_existing_year_unparsed >= _ANOMALY_STRUCTURED_UNPARSED_MIN
        and structured_existing_year_matched == 0
    ):
        logger.error(
            "Bilag ZIP matcher could not parse %d structured bilag/<year> files for "
            "existing voucher years (software=%s, dry_run=%s)",
            structured_existing_year_unparsed,
            software_label,
            dry_run,
        )
    elif (
        structured_existing_year_total >= _ANOMALY_STRUCTURED_ZERO_MATCH_MIN
        and structured_existing_year_matched == 0
    ):
        logger.error(
            "Bilag ZIP matcher matched 0 of %d structured bilag/<year> files for "
            "existing voucher years (software=%s, dry_run=%s)",
            structured_existing_year_total,
            software_label,
            dry_run,
        )
    if unrecognized_xml_count >= _ANOMALY_UNSUPPORTED_XML_MIN:
        logger.error(
            "Bilag ZIP import skipped %d unrecognized XML document(s) "
            "(roots=%s, software=%s, dry_run=%s)",
            unrecognized_xml_count,
            ",".join(unrecognized_xml_roots),
            software_label,
            dry_run,
        )
    if extract_error_count > 0:
        logger.error(
            "Bilag ZIP import failed to extract %d archive member(s) (software=%s, dry_run=%s)",
            extract_error_count,
            software_label,
            dry_run,
        )

    logger.info(
        "Bilag ZIP import (%s, dry_run=%s) processed %d files for company %d: "
        "%d matched, %d archived",
        export_name,
        dry_run,
        processed_files,
        company.id,
        matched_count,
        archived_unmatched_count,
    )
    return BilagZipImportResult(
        export_name=export_name,
        dry_run=dry_run,
        total_files=processed_files,
        matched_count=matched_count,
        archived_unmatched_count=archived_unmatched_count,
        skipped_count=skipped_count,
        items=tuple(items),
    )

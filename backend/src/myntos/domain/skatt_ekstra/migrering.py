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
from myntos.saft.models import ImportedDocument
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

MAX_ZIP_FILES = 500
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024  # 100 MiB uncompressed safety ceiling
_JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})

_YEAR_NUM_RE = re.compile(r"\b(20\d{2})[-_](\d{1,8})\b")
_NUM_YEAR_RE = re.compile(r"(?:^|[^0-9])(\d{1,8})[-_](20\d{2})(?:[^0-9]|$)")
_BILAG_NUM_RE = re.compile(r"(?:bilag|voucher|faktura|nr|v)[-_.\s]*(\d{1,8})\b", re.IGNORECASE)
_ANY_NUM_RE = re.compile(r"\b(\d{1,8})\b")
_SPLIT_TX_RE = re.compile(r"^(20\d{2})-(\d{1,8})(?:-\d{4})?$")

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


def _unique_voucher_group(candidates: list[Transaction]) -> list[Transaction] | None:
    """Return all parts when ``candidates`` belong to a single source voucher, else None."""
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates
    keys = {_base_voucher_key(tx) for tx in candidates}
    if len(keys) == 1 and None not in keys:
        return sorted(candidates, key=lambda t: (t.transaction_date, t.transaction_id))
    return None


def _match_vouchers(
    path: str,
    *,
    by_exact_tx_id: dict[str, list[Transaction]],
    by_source_doc: dict[str, list[Transaction]],
    by_year_and_num: dict[tuple[int, int], list[Transaction]],
    by_plain_num: dict[int, list[Transaction]],
) -> list[Transaction]:
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    lower_stem = stem.lower()
    lower_path = path.lower()

    # 1. Exact transaction_id substring match (longest first so "2026-0010" beats "10")
    for tx_key in sorted(by_exact_tx_id.keys(), key=len, reverse=True):
        if len(tx_key) >= 4 and tx_key in lower_stem:
            group = _unique_voucher_group(by_exact_tx_id[tx_key])
            if group is not None:
                return group

    # 2. Exact source_document_id match
    for src_key in sorted(by_source_doc.keys(), key=len, reverse=True):
        if len(src_key) >= 3 and src_key in lower_stem:
            group = _unique_voucher_group(by_source_doc[src_key])
            if group is not None:
                return group

    # 3a. Year-Number pattern like 2026-0042 or 2026_42
    for match in _YEAR_NUM_RE.finditer(lower_path):
        yr = int(match.group(1))
        num = int(match.group(2))
        group = _unique_voucher_group(by_year_and_num.get((yr, num), []))
        if group is not None:
            return group

    # 3b. Number-Year pattern like Tripletex's Bilag-240-2026.pdf or 500165-2026.pdf
    for match in _NUM_YEAR_RE.finditer(lower_path):
        num = int(match.group(1))
        yr = int(match.group(2))
        group = _unique_voucher_group(by_year_and_num.get((yr, num), []))
        if group is not None:
            return group

    # 4. Explicit bilag/voucher/faktura prefix number
    for match in _BILAG_NUM_RE.finditer(lower_stem):
        num = int(match.group(1))
        group = _unique_voucher_group(by_plain_num.get(num, []))
        if group is not None:
            return group

    # 5. Unambiguous standalone number in filename stem
    for match in _ANY_NUM_RE.finditer(lower_stem):
        num = int(match.group(1))
        if 1900 <= num <= 2100:
            continue
        group = _unique_voucher_group(by_plain_num.get(num, []))
        if group is not None:
            return group

    return []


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

    # Load company's posted vouchers strictly scoped to company.id.
    vouchers = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(Journal.company_id == company.id, Transaction.posted_at.is_not(None))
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
            if sniffed is None:
                skipped_count += 1
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=member_path.rsplit("/", 1)[-1],
                        content_type=None,
                        byte_size=len(content),
                        status="skipped_unsupported",
                        message="ikke støttet bilagsformat (bare PDF og bilder støttes)",
                    )
                )
                continue

            display_name = bilag_service.sanitise_filename(member_path, content_type=sniffed)
            digest = hashlib.sha256(content).hexdigest()
            matched_txs = _match_vouchers(
                member_path,
                by_exact_tx_id=by_exact_tx_id,
                by_source_doc=by_source_doc,
                by_year_and_num=by_year_and_num,
                by_plain_num=by_plain_num,
            )

            if matched_txs:
                primary_tx = matched_txs[0]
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
                    items.append(
                        BilagZipItemOutcome(
                            path=member_path,
                            filename=display_name,
                            content_type=sniffed,
                            byte_size=len(content),
                            status="skipped_duplicate",
                            message="allerede lagret i dokumentarkivet",
                        )
                    )
                    continue
                if dry_run:
                    archived_unmatched_count += 1
                    items.append(
                        BilagZipItemOutcome(
                            path=member_path,
                            filename=display_name,
                            content_type=sniffed,
                            byte_size=len(content),
                            status="archived_unmatched",
                            message="ingen bilagsmatch; lagres i uavhengig bilagsarkiv",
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
                items.append(
                    BilagZipItemOutcome(
                        path=member_path,
                        filename=display_name,
                        content_type=sniffed,
                        byte_size=len(content),
                        status="archived_unmatched",
                        message="lagret i uavhengig bilagsarkiv (ingen direkte bilagsmatch)",
                        imported_document_id=doc.id,
                    )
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

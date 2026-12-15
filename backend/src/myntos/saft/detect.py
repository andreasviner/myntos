"""Content-based auto-detection of accounting program exports.

Pure: takes an uploaded file stream and the active company's organisasjonsnummer,
inspects real bytes (magic headers, XML root & ``<Header>``, ZIP central
directory, Excel sheet headers, SIE4/GBAT10 markers, CSV column signatures, and
PDF cover pages) and returns:

- what kind of export the file is (``export_type``),
- which accounting program wrote it (``program_slug``, ``program_name``),
- which financial years and organisasjonsnummer it declares (with a warning if
  the file belongs to a different company, without exposing its ledger lines),
- which Myntos import route handles it (``target_route`` and optional
  ``ledger_format``), and
- a concise Norwegian summary for the UI.

Large archives (e.g. 500 MB Fiken complete exports) are never loaded whole into
memory: ZIP central directories are read in place and only the first kilobytes
of XML/CSV members are sniffed.
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Literal
from xml.etree import ElementTree as ET
from xml.parsers import expat

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from myntos.core.xml_safe import DeclarationRefusedError, make_safe_parser
from myntos.core.xml_safe import local_name as _local
from myntos.domain.arsoppgjor import saldobalanse
from myntos.domain.arsoppgjor.errors import InvalidSaldobalanseError
from myntos.saft import archive as export_archive
from myntos.saft import formats, reader
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import (
    PROGRAMS,
    clean_orgnr,
    decode_text_bytes,
    identify_program,
    normalize_header,
    parse_csv_matrix,
    parse_date,
)
from myntos.saft.xlsx_reader import read_xlsx

ExportType = Literal[
    "saft_xml",
    "saft_zip",
    "complete_export_zip",
    "kronel_dump",
    "myntos_dump",
    "tripletex_csv_dump",
    "tripletex_printout_pdf",
    "sie4",
    "gbat10",
    "journal_csv",
    "journal_xlsx",
    "saldobalanse_csv",
    "saldobalanse_xlsx",
    "parties_csv",
    "parties_xlsx",
    "products_csv",
    "products_xlsx",
    "invoices_csv",
    "invoices_xlsx",
    "expenses_csv",
    "expenses_xlsx",
    "bilag_zip",
    "bank_camt",
    "ehf_invoice",
    "mva_melding_xml",
    "a07_avstemming",
    "unsupported",
]

TargetRoute = Literal[
    "ledger_import",
    "printout_vedlegg",
    "bilag_zip",
    "saldobalanse",
    "parties",
    "products",
    "invoices_csv",
    "expenses_csv",
    "bank",
    "ehf",
    "mva",
    "amelding",
    "unsupported",
]

Confidence = Literal["high", "medium", "low"]

_EXPORT_LABELS: dict[ExportType, str] = {
    "saft_xml": "SAF-T Financial (XML)",
    "saft_zip": "SAF-T Financial (ZIP)",
    "complete_export_zip": "Komplett eksport (SAF-T og bilag)",
    "kronel_dump": "Kronel regnskapsdump (ZIP med bilag og PDF-er)",
    "myntos_dump": "Myntos regnskapsdump (ZIP med bilag og PDF-er)",
    "tripletex_csv_dump": "Tripletex Årsregnskap (CSV-eksport)",
    "tripletex_printout_pdf": "Bilagsutskrift med vedlegg (PDF fra Tripletex)",
    "sie4": "SIE4 regnskapsfil (.se / .si)",
    "gbat10": "GBAT10 regnskapsfil",
    "journal_csv": "Hovedbok / bilagsjournal (CSV)",
    "journal_xlsx": "Hovedbok / bilagsjournal (Excel)",
    "saldobalanse_csv": "Saldobalanse (CSV)",
    "saldobalanse_xlsx": "Saldobalanse (Excel)",
    "parties_csv": "Kunder / leverandører (CSV)",
    "parties_xlsx": "Kunder / leverandører (Excel)",
    "products_csv": "Produkter / varer (CSV)",
    "products_xlsx": "Produkter / varer (Excel)",
    "invoices_csv": "Salgsfakturaer (CSV)",
    "invoices_xlsx": "Salgsfakturaer (Excel)",
    "expenses_csv": "Utgifter / leverandørfakturaer (CSV)",
    "expenses_xlsx": "Utgifter / leverandørfakturaer (Excel)",
    "bilag_zip": "Bilagsarkiv (ZIP med PDF/bilder)",
    "bank_camt": "Kontoutskrift fra bank (camt.053)",
    "ehf_invoice": "EHF-faktura / kreditnota (XML)",
    "mva_melding_xml": "Mva-melding fra Altinn (XML)",
    "a07_avstemming": "A-melding avstemmingsrapport (A07)",
    "unsupported": "Ikke gjenkjent format",
}

_ZIP_MAGIC = b"PK\x03\x04"
_PDF_MAGIC = b"%PDF"
_SNIFF_HEAD_BYTES = 64 * 1024
_MAX_XLSX_SNIFF_BYTES = 50 * 1024 * 1024
_MAX_PDF_SNIFF_BYTES = 200 * 1024 * 1024
_SAFT_HEADER_READ_BYTES = 64 * 1024

_DOC_EXTS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif")
_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_PDF_TRIPLETEX_HEADER = re.compile(r"^\s*Bilag nummer (\d{1,12})-(\d{4})\b", re.MULTILINE)
_PDF_ORGNR = re.compile(r"Org\.nr\.:\s*(\d{9})\b")
_PDF_ERRORS = (PyPdfError, ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError)

_PARTY_STRONG_HEADERS = frozenset(
    {
        "kundenr",
        "kundenummer",
        "kundenavn",
        "leverandornr",
        "leverandornummer",
        "leverandornavn",
        "contactname",
        "contact_name",
        "customer_name",
        "supplier_name",
        "vendor_name",
        "partstype",
        "party_type",
        "orgnr",
        "organisasjonsnummer",
        "organisasjonsnr",
        "taxnumber",
        "tax_number",
    }
)
_PARTY_NAME_HEADERS = frozenset(
    {
        "navn",
        "firmanavn",
        "selskap",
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
        "company",
        "company_name",
        "name",
    }
)
_PARTY_ADDRESS_HEADERS = frozenset(
    {
        "adresse",
        "gateadresse",
        "postadresse",
        "postnr",
        "postnummer",
        "poststed",
        "address",
        "address_line",
        "street_address",
        "poaddressline1",
        "postal_code",
        "city",
        "zip",
    }
)

_PRODUCT_STRONG_HEADERS = frozenset(
    {
        "produktnummer",
        "produktkode",
        "produktnavn",
        "varenr",
        "varenummer",
        "varenavn",
        "artikkelnr",
        "artikkelnummer",
        "artikkelnavn",
        "product_number",
        "product_code",
        "product_name",
        "product_service_name",
        "itemcode",
        "item_code",
        "itemname",
        "item_name",
        "sku",
        "enhetspris",
        "salgspris",
        "utpris",
        "kostpris",
        "unit_price",
        "salesunitprice",
        "sales_unit_price",
        "sales_price_rate",
        "salgskonto",
        "salesaccount",
        "sales_account",
    }
)
_PRODUCT_PRICE_OR_UNIT_HEADERS = frozenset(
    {
        "enhetspris",
        "pris",
        "salgspris",
        "utpris",
        "pris_eks_mva",
        "kostpris",
        "unit_price",
        "price",
        "salesunitprice",
        "sales_unit_price",
        "sales_price_rate",
        "rate",
        "enhet",
        "unit",
    }
)

_GL_ACCOUNT_HEADERS = frozenset(
    {
        "konto",
        "kontonr",
        "kontonummer",
        "account",
        "account_code",
        "account_no",
        "account_number",
        "hovedbokskonto",
        "gl_account",
    }
)
_GL_DEBIT_CREDIT_HEADERS = frozenset(
    {"debet", "debit", "debet_nok", "debit_nok", "kredit", "credit", "kredit_nok", "credit_nok"}
)
_SHEET_DATE_HEADERS = frozenset(
    {
        "dato",
        "fakturadato",
        "bilagsdato",
        "utgiftsdato",
        "kjopsdato",
        "utstedelsesdato",
        "date",
        "invoice_date",
        "expense_date",
        "bill_date",
        "transaksjonsdato",
    }
)
_SHEET_AMOUNT_HEADERS = frozenset(
    {
        "belop",
        "belop_inkl_mva",
        "belop_eks_mva",
        "inkl_mva",
        "eks_mva",
        "enhetspris",
        "pris",
        "pris_eks_mva",
        "unit_price",
        "netto",
        "nettobelop",
        "net_amount",
        "net",
        "brutto",
        "bruttobelop",
        "gross",
        "gross_amount",
        "total",
        "totalbelop",
        "sum",
        "amount",
    }
)
_INVOICE_CUSTOMER_HEADERS = frozenset(
    {
        "kunde",
        "kundenavn",
        "customer",
        "customer_name",
        "kjoper",
        "kjopernavn",
        "buyer",
        "buyer_name",
    }
)
_INVOICE_META_HEADERS = frozenset(
    {
        "fakturanr",
        "fakturanummer",
        "faktura_nr",
        "invoice_no",
        "invoice_number",
        "invoice",
        "fakturadato",
        "invoice_date",
        "forfallsdato",
        "due_date",
        "leveringsdato",
        "delivery_date",
    }
)
_EXPENSE_SUPPLIER_HEADERS = frozenset(
    {
        "leverandor",
        "leverandornavn",
        "supplier",
        "supplier_name",
        "vendor",
        "vendor_name",
        "butikk",
        "merchant",
    }
)
_EXPENSE_META_HEADERS = frozenset(
    {
        "kategori",
        "utgiftstype",
        "kostnadstype",
        "category",
        "expense_type",
        "utgiftsdato",
        "expense_date",
        "bill_date",
        "bill_no",
        "kvitteringsnr",
    }
)


@dataclass(frozen=True)
class DetectedFile:
    """Auto-detection result for one uploaded file."""

    filename: str
    size: int
    export_type: ExportType
    export_type_label: str
    target_route: TargetRoute
    confidence: Confidence
    summary: str
    ledger_format: str | None = None
    program_slug: str | None = None
    program_name: str | None = None
    years: list[int] = field(default_factory=list)
    orgnr: str | None = None
    orgnr_matches: bool | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _SaftHeaderMeta:
    software: str | None = None
    software_id: str | None = None
    orgnr: str | None = None
    year: int | None = None
    audit_file_version: str | None = None


class _HeaderDoneError(Exception):
    pass


def _sniff_saft_header(stream: reader.Readable) -> _SaftHeaderMeta:
    """Read ONLY ``<Header>`` of a SAF-T XML stream safely with Expat (no DTD)."""
    builder = ET.TreeBuilder()
    in_header = False
    header_root: ET.Element | None = None

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal in_header, header_root
        local = _local(tag)
        if local == "Header":
            in_header = True
            header_root = builder.start(tag, attrs)
        elif in_header:
            builder.start(tag, attrs)
        elif local in {"MasterFiles", "GeneralLedgerEntries"}:
            raise _HeaderDoneError

    def end(tag: str) -> None:
        nonlocal in_header
        if in_header:
            builder.end(tag)
            if _local(tag) == "Header":
                in_header = False
                raise _HeaderDoneError

    def data(text: str) -> None:
        if in_header:
            builder.data(text)

    parser = make_safe_parser()
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = data

    try:
        chunk = stream.read(_SAFT_HEADER_READ_BYTES)
        if chunk:
            parser.Parse(chunk, False)
    except _HeaderDoneError:
        pass
    except (DeclarationRefusedError, expat.ExpatError, EOFError, zipfile.BadZipFile):
        return _SaftHeaderMeta()

    if header_root is None:
        return _SaftHeaderMeta()

    def find_text(el: ET.Element | None, *path: str) -> str | None:
        cur = el
        for name in path:
            if cur is None:
                return None
            cur = next((c for c in cur if _local(c.tag) == name), None)
        if cur is None or cur.text is None:
            return None
        return cur.text.strip() or None

    software = find_text(header_root, "SoftwareCompanyName")
    software_id = find_text(header_root, "SoftwareID")
    version = find_text(header_root, "AuditFileVersion")
    orgnr = clean_orgnr(find_text(header_root, "Company", "RegistrationNumber"))
    start_raw = find_text(header_root, "SelectionCriteria", "SelectionStartDate")
    period_year_raw = find_text(header_root, "SelectionCriteria", "PeriodStartYear")
    year: int | None = None
    if start_raw:
        parsed_date = parse_date(start_raw)
        if parsed_date is not None:
            year = parsed_date.year
    if year is None and period_year_raw and period_year_raw.isdigit():
        year = int(period_year_raw)
    return _SaftHeaderMeta(
        software=software,
        software_id=software_id,
        orgnr=orgnr,
        year=year,
        audit_file_version=version,
    )


def _years_label(years: list[int]) -> str:
    if not years:
        return ""
    if len(years) == 1:
        return f" for {years[0]}"
    return f" for {years[0]}-{years[-1]} ({len(years)} år)"


def _orgnr_warning(orgnr: str | None, company_orgnr: str | None) -> tuple[bool | None, str]:
    if not orgnr:
        return None, ""
    if not company_orgnr:
        return (
            False,
            f" Advarsel: filen gjelder org.nr. {orgnr}, "
            "men valgt profil er en privatperson uten org.nr..",
        )
    matches = orgnr == company_orgnr
    if matches:
        return True, ""
    return (
        False,
        f" Advarsel: filen gjelder org.nr. {orgnr}, ikke dette selskapet ({company_orgnr}).",
    )


def _infer_program_from_banner(
    rows: list[list[str]], filename: str
) -> tuple[str | None, str | None]:
    banner = " ".join(cell.strip() for row in rows[:6] for cell in row if cell.strip())[:600]
    found = identify_program(filename=f"{filename} {banner}")
    if found is not None:
        return found.slug, found.name
    # Check distinctive English export phrases (Xero / QuickBooks).
    lower_banner = banner.lower()
    if "account transactions" in lower_banner or "xero" in lower_banner:
        return "xero", "Xero"
    if "quickbooks" in lower_banner or (
        "general ledger" in lower_banner and "split" in lower_banner
    ):
        return "quickbooks", "QuickBooks Online"
    return None, None


def _sniff_years_from_journal_rows(
    rows: list[list[str]], date_col: int, header_idx: int
) -> list[int]:
    years: set[int] = set()
    for row in rows[header_idx + 1 : header_idx + 200]:
        if date_col < len(row):
            d = parse_date(row[date_col])
            if d is not None and 2000 <= d.year <= 2100:
                years.add(d.year)
    return sorted(years)


def _looks_like_saldobalanse(rows: list[list[str]]) -> bool:
    if len(rows) < 2:
        return False
    for idx, row in enumerate(rows[:20]):
        try:
            acct_col, _, _, _, _ = saldobalanse._find_columns(row)
        except InvalidSaldobalanseError:
            continue
        # Require at least one plausible account-number row below the header so
        # we don't misclassify empty or unrelated tables.
        for data_row in rows[idx + 1 : idx + 40]:
            if acct_col < len(data_row):
                token = data_row[acct_col].strip().split(" ", 1)[0]
                if re.match(r"^[1-8]\d{3}(?:\.\d+)?$", token):
                    return True
    return False


def _detect_invoices_or_expenses(
    rows: list[list[str]],
) -> tuple[Literal["invoices", "expenses"] | None, list[int], dict[str, Any]]:
    """Detect plain-language sales invoice or expense spreadsheets without GL debit/credit."""
    for idx, row in enumerate(rows[:10]):
        norm_cells = [normalize_header(c) for c in row]
        headers = {h for h in norm_cells if h}
        if len(headers) < 3 or idx + 1 >= len(rows):
            continue
        # Never hijack double-entry general ledger / journal sheets.
        if (headers & _GL_ACCOUNT_HEADERS) and (headers & _GL_DEBIT_CREDIT_HEADERS):
            continue
        if not (headers & _SHEET_AMOUNT_HEADERS):
            continue
        date_cols = [col_i for col_i, h in enumerate(norm_cells) if h in _SHEET_DATE_HEADERS]
        if not date_cols:
            continue
        years_set: set[int] = set()
        for data_row in rows[idx + 1 : idx + 200]:
            for col_i in date_cols:
                if col_i < len(data_row) and data_row[col_i].strip():
                    parsed = parse_date(data_row[col_i])
                    if parsed is not None and 2000 <= parsed.year <= 2100:
                        years_set.add(parsed.year)
        if not years_set:
            continue

        has_customer = bool(headers & _INVOICE_CUSTOMER_HEADERS)
        has_invoice_meta = bool(headers & _INVOICE_META_HEADERS)
        has_supplier = bool(headers & _EXPENSE_SUPPLIER_HEADERS)
        has_expense_meta = bool(headers & _EXPENSE_META_HEADERS)

        invoice_score = (3 if has_customer else 0) + (2 if has_invoice_meta else 0)
        expense_score = (3 if has_supplier else 0) + (2 if has_expense_meta else 0)
        sample_rows = len(rows) - idx - 1
        years_sorted = sorted(years_set)

        if expense_score >= 2 and expense_score > invoice_score:
            return "expenses", years_sorted, {"row_count_sample": sample_rows}
        if invoice_score >= 2 and not has_supplier and invoice_score >= expense_score:
            return "invoices", years_sorted, {"row_count_sample": sample_rows}
    return None, [], {}


def _detect_parties_or_products(
    rows: list[list[str]],
) -> tuple[Literal["parties", "products"] | None, dict[str, Any]]:
    """Inspect headers (scanning up to 10 banner rows) for customer/supplier or product lists."""
    for idx, row in enumerate(rows[:10]):
        headers = {normalize_header(c) for c in row if c.strip()}
        if len(headers) < 2 or idx + 1 >= len(rows):
            continue
        # Products: distinct SKU/product number or price + name columns
        has_prod_strong = bool(headers & _PRODUCT_STRONG_HEADERS)
        has_prod_price = bool(headers & _PRODUCT_PRICE_OR_UNIT_HEADERS)
        has_name = (
            bool(headers & _PARTY_NAME_HEADERS)
            or "produktnavn" in headers
            or "varenavn" in headers
            or "itemname" in headers
        )
        # Parties: distinct customer/supplier/orgnr/contact columns
        has_party_strong = bool(headers & _PARTY_STRONG_HEADERS)
        has_party_addr = bool(headers & _PARTY_ADDRESS_HEADERS)

        prod_score = (2 if has_prod_strong else 0) + (1 if has_prod_price else 0)
        party_score = (2 if has_party_strong else 0) + (1 if has_party_addr else 0)

        if party_score >= 2 and party_score >= prod_score and has_name:
            has_sup = bool(
                headers
                & {
                    "leverandornr",
                    "leverandornummer",
                    "leverandornavn",
                    "vendor",
                    "vendor_name",
                    "supplier_name",
                }
            )
            has_cust = bool(
                headers & {"kundenr", "kundenummer", "kundenavn", "customer", "customer_name"}
            )
            if has_sup and not has_cust:
                suggested = "leverandor"
            elif has_cust and not has_sup:
                suggested = "kunde"
            elif has_sup and has_cust:
                suggested = "blandet"
            else:
                suggested = "kunde"
            return "parties", {
                "suggested_party_type": suggested,
                "row_count_sample": len(rows) - idx - 1,
            }
        if prod_score >= 2 and has_name:
            return "products", {"row_count_sample": len(rows) - idx - 1}
    return None, {}


def _detect_pdf(
    filename: str, stream: BinaryIO, size: int, company_orgnr: str | None
) -> DetectedFile:
    if size > _MAX_PDF_SNIFF_BYTES:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="PDF-filen er større enn 200 MB. Skriv ut en kortere periode om gangen.",
        )
    try:
        stream.seek(0)
        pdf = PdfReader(stream, strict=False)
        if pdf.is_encrypted and pdf.decrypt("") == 0:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="unsupported",
                export_type_label=_EXPORT_LABELS["unsupported"],
                target_route="unsupported",
                confidence="low",
                summary=(
                    "PDF-filen er passordbeskyttet og kan ikke leses. "
                    "Fjern passordbeskyttelsen og prøv igjen."
                ),
            )
        page_count = len(pdf.pages)
        sample_text = ""
        for page in pdf.pages[:3]:
            sample_text += "\n" + (page.extract_text() or "").replace("\u00a0", " ")
    except _PDF_ERRORS:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary=(
                "PDF-filen kunne ikke leses. Kontroller at den ikke er passordbeskyttet "
                "eller skadet."
            ),
        )

    header_match = _PDF_TRIPLETEX_HEADER.search(sample_text)
    if header_match is not None and "Konteringssammendrag" in sample_text:
        year = int(header_match.group(2))
        org_match = _PDF_ORGNR.search(sample_text)
        orgnr = org_match.group(1) if org_match is not None else None
        org_ok, warn = _orgnr_warning(orgnr, company_orgnr)
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="tripletex_printout_pdf",
            export_type_label=_EXPORT_LABELS["tripletex_printout_pdf"],
            target_route="printout_vedlegg",
            confidence="high",
            program_slug="tripletex",
            program_name="Tripletex",
            years=[year],
            orgnr=orgnr,
            orgnr_matches=org_ok,
            summary=(
                f"Bilagsutskrift fra Tripletex ({page_count} sider, {year}). "
                f"Myntos deler opp PDF-en og knytter vedleggene til riktige bilag.{warn}"
            ),
            details={"pages": page_count},
        )
    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="medium",
        summary=(
            "Dette er en vanlig PDF, ikke en bilagsutskrift fra Tripletex. "
            "Enkeltfakturaer og kvitteringer lastes opp under Innkommende eller direkte på bilaget."
        ),
        details={"pages": page_count},
    )


def _detect_xlsx(filename: str, stream: BinaryIO, size: int) -> DetectedFile:
    if size > _MAX_XLSX_SNIFF_BYTES:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="Excel-filen er større enn 50 MB. Eksporter ett år om gangen eller bruk SAF-T.",
        )
    stream.seek(0)
    raw = stream.read(_MAX_XLSX_SNIFF_BYTES + 1)
    if len(raw) > _MAX_XLSX_SNIFF_BYTES:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="Excel-filen er større enn 50 MB. Eksporter ett år om gangen eller bruk SAF-T.",
        )
    try:
        sheets = read_xlsx(raw)
    except InvalidSaftFileError as error:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary=f"Excel-filen kunne ikke leses: {error}.",
        )
    if not sheets:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="medium",
            summary="Regnearket har ingen regnskapsdata som Myntos gjenkjenner.",
        )

    sheet_names = [sheet.name for sheet in sheets]
    # 1. Hovedbok / Bilagsjournal workbook (e.g. Fiken Excel, PowerOffice, Xero, QuickBooks)
    picked = formats.pick_journal_sheet(sheets)
    if picked is not None:
        sheet, col_map = picked
        sheet_name = sheet.name
        rows = [list(r) for r in sheet.rows]
        years = _sniff_years_from_journal_rows(rows, col_map.date, col_map.header_row_index)
        prog_slug, prog_name = _infer_program_from_banner(rows, filename)
        if prog_slug is None and col_map.vendor_hint:
            found_vendor = identify_program(software=col_map.vendor_hint)
            if found_vendor is not None:
                prog_slug, prog_name = found_vendor.slug, found_vendor.name
            else:
                prog_name = col_map.vendor_hint
        if prog_slug is None and filename.lower().startswith("fiken"):
            prog_slug, prog_name = "fiken", "Fiken"
        who = f" fra {prog_name}" if prog_name else ""
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="journal_xlsx",
            export_type_label=_EXPORT_LABELS["journal_xlsx"],
            target_route="ledger_import",
            ledger_format="journal_xlsx",
            confidence="high",
            program_slug=prog_slug,
            program_name=prog_name,
            years=years,
            summary=(
                f"Hovedbok / bilagsjournal i Excel{who} (ark «{sheet_name}»)"
                f"{_years_label(years)}. Klar for gjennomgang og import til regnskapet."
            ),
            details={"sheet": sheet_name, "sheets": sheet_names},
        )

    # 2. Saldobalanse workbook
    for sheet in sheets:
        non_empty = [list(r) for r in sheet.rows if any(c.strip() for c in r)]
        if _looks_like_saldobalanse(non_empty):
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            who = f" fra {prog_name}" if prog_name else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="saldobalanse_xlsx",
                export_type_label=_EXPORT_LABELS["saldobalanse_xlsx"],
                target_route="saldobalanse",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    f"Saldobalanse i Excel{who} (ark «{sheet.name}»). "
                    "Kan brukes til å opprette inngående balanse."
                ),
                details={"sheet": sheet.name, "sheets": sheet_names},
            )

    # 3. Plain-language sales invoices or expenses workbook
    for sheet in sheets:
        non_empty = [list(r) for r in sheet.rows if any(c.strip() for c in r)]
        sheet_kind, sheet_years, sheet_meta = _detect_invoices_or_expenses(non_empty)
        if sheet_kind == "invoices":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="invoices_xlsx",
                export_type_label=_EXPORT_LABELS["invoices_xlsx"],
                target_route="invoices_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years,
                summary=(
                    f"Salgsfakturaer i Excel (ark «{sheet.name}»){_years_label(sheet_years)}. "
                    "Kan forhåndsvises og importeres som fakturautkast eller utstedte fakturaer."
                ),
                details={"sheet": sheet.name, **sheet_meta},
            )
        if sheet_kind == "expenses":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="expenses_xlsx",
                export_type_label=_EXPORT_LABELS["expenses_xlsx"],
                target_route="expenses_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years,
                summary=(
                    f"Utgifter eller leverandørfakturaer i Excel (ark «{sheet.name}»)"
                    f"{_years_label(sheet_years)}. "
                    "Kan forhåndsvises og importeres som betalte utgifter eller ubetalte fakturaer."
                ),
                details={"sheet": sheet.name, **sheet_meta},
            )

    # 4. Customers / Suppliers or Products workbook
    for sheet in sheets:
        non_empty = [list(r) for r in sheet.rows if any(c.strip() for c in r)]
        kind, meta = _detect_parties_or_products(non_empty)
        if kind == "parties":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="parties_xlsx",
                export_type_label=_EXPORT_LABELS["parties_xlsx"],
                target_route="parties",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    f"Kunde- eller leverandørliste i Excel (ark «{sheet.name}»). "
                    "Kan importeres direkte til kontaktregisteret."
                ),
                details={"sheet": sheet.name, **meta},
            )
        if kind == "products":
            prog_slug, prog_name = _infer_program_from_banner(non_empty, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="products_xlsx",
                export_type_label=_EXPORT_LABELS["products_xlsx"],
                target_route="products",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    f"Produktliste i Excel (ark «{sheet.name}»). "
                    "Kan importeres direkte til produktregisteret."
                ),
                details={"sheet": sheet.name, **meta},
            )

    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="medium",
        summary=(
            "Regnearket inneholder verken hovedbok, saldobalanse, fakturaer, utgifter, "
            "kunder/leverandører eller produkter som Myntos gjenkjenner."
        ),
        details={"sheets": sheet_names},
    )


def _detect_zip(
    filename: str, stream: BinaryIO, size: int, company_orgnr: str | None
) -> DetectedFile:
    stream.seek(0)
    try:
        archive = zipfile.ZipFile(stream)
    except zipfile.BadZipFile:
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="low",
            summary="ZIP-filen er skadet og kan ikke åpnes. Last den ned på nytt.",
        )

    with archive:
        lower_names = [info.filename.lower() for info in archive.infolist()]
        if "xl/workbook.xml" in lower_names:
            return _detect_xlsx(filename, stream, size)

        # 0. Portable Kronel or Myntos regnskap-dump v1.0 ZIP (no SAF-T needed)
        dump_meta = formats.inspect_regnskap_dump_zip(archive)
        if dump_meta is not None:
            is_kronel = dump_meta.source_program == "kronel"
            dump_type: ExportType = "kronel_dump" if is_kronel else "myntos_dump"
            prog_slug = "kronel" if is_kronel else "myntos-dump"
            prog_name = "Kronel" if is_kronel else "Myntos (regnskapsdump)"
            org_ok, warn = _orgnr_warning(dump_meta.company_orgnr or None, company_orgnr)
            years_list = list(dump_meta.fiscal_years)
            att_note = (
                f" og {dump_meta.attachment_count} bilagsvedlegg (PDF/bilder) "
                "som legges rett på bilagene"
                if dump_meta.attachment_count
                else ""
            )
            return DetectedFile(
                filename=filename,
                size=size,
                export_type=dump_type,
                export_type_label=_EXPORT_LABELS[dump_type],
                target_route="ledger_import",
                ledger_format=dump_type,
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=years_list,
                orgnr=dump_meta.company_orgnr or None,
                orgnr_matches=org_ok,
                summary=(
                    f"Regnskapsdump fra {dump_meta.source_program_name}{_years_label(years_list)} "
                    f"med {dump_meta.voucher_count} bilag{att_note}.{warn}"
                ),
                details={
                    "source_program": dump_meta.source_program,
                    "vouchers": dump_meta.voucher_count,
                    "attachments": dump_meta.attachment_count,
                    "invoices": dump_meta.invoice_count,
                    "products": dump_meta.product_count,
                },
            )

        # 1. SAF-T XML members directly inside ZIP or one level nested inside inner ZIPs
        try:
            direct = reader.saft_members(archive)
            nested = [] if direct else reader.nested_saft_members(archive)
        except InvalidSaftFileError as error:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="unsupported",
                export_type_label=_EXPORT_LABELS["unsupported"],
                target_route="unsupported",
                confidence="medium",
                summary=str(error),
            )

        if direct or nested:
            metas: list[_SaftHeaderMeta] = []
            for info in direct:
                with archive.open(info) as member:
                    metas.append(_sniff_saft_header(member))
            for item in nested:
                try:
                    outer_bytes = reader.read_zip_member_bounded(
                        archive, item.outer, max_bytes=reader.MAX_UPLOAD_BYTES
                    )
                    with (
                        zipfile.ZipFile(io.BytesIO(outer_bytes)) as inner_zf,
                        inner_zf.open(item.inner_name) as member,
                    ):
                        metas.append(_sniff_saft_header(member))
                except (
                    zipfile.BadZipFile,
                    KeyError,
                    EOFError,
                    RuntimeError,
                    zlib.error,
                    NotImplementedError,
                    reader.ZipMemberTooLargeError,
                ):
                    continue
            years = sorted({m.year for m in metas if m.year is not None})
            software = next((m.software for m in metas if m.software), None)
            software_id = next((m.software_id for m in metas if m.software_id), None)
            orgnr = next((m.orgnr for m in metas if m.orgnr), None)
            prog = identify_program(software=software, software_id=software_id, filename=filename)
            taken = direct or [item.outer for item in nested]
            has_docs = export_archive.has_documents(archive, taken)
            export_type: ExportType = "complete_export_zip" if has_docs else "saft_zip"
            org_ok, warn = _orgnr_warning(orgnr, company_orgnr)
            who = (
                f" fra {prog.name}"
                if prog is not None
                else (f" fra {software}" if software else "")
            )
            saft_count = len(direct) + len(nested)
            if has_docs:
                doc_count = max(0, len(export_archive.entries(archive)) - len(taken))
                summary = (
                    f"Komplett eksport{who} med {saft_count} SAF-T-fil(er){_years_label(years)} "
                    f"og {doc_count} vedlegg/dokumenter.{warn}"
                )
            else:
                summary = f"SAF-T-eksport{who}{_years_label(years)} ({saft_count} fil(er)).{warn}"
            return DetectedFile(
                filename=filename,
                size=size,
                export_type=export_type,
                export_type_label=_EXPORT_LABELS[export_type],
                target_route="ledger_import",
                ledger_format="saft",
                confidence="high",
                program_slug=prog.slug if prog is not None else None,
                program_name=prog.name if prog is not None else software,
                years=years,
                orgnr=orgnr,
                orgnr_matches=org_ok,
                summary=summary,
                details={
                    "saft_files": saft_count,
                    "has_documents": has_docs,
                    "nested_saft": bool(nested),
                    "software_raw": software,
                    "software_id": software_id,
                },
            )

        # 2. Tripletex Årsregnskap CSV dump ZIP
        if formats.is_tripletex_dump_zip(archive):
            csv_infos = [
                info
                for info in archive.infolist()
                if not info.is_dir()
                and info.filename.lower().endswith(".csv")
                and "__MACOSX/" not in info.filename
            ]
            years_set: set[int] = set()
            for info in csv_infos:
                for m in _YEAR_RE.finditer(info.filename):
                    yr = int(m.group(1))
                    if 2000 <= yr <= 2100:
                        years_set.add(yr)
            years = sorted(years_set)
            has_konto = any("kontospesifikasjon" in i.filename.lower() for i in csv_infos)
            has_bilag = any("bilagsoversikt" in i.filename.lower() for i in csv_infos)
            has_saldo = any("saldobalanse" in i.filename.lower() for i in csv_infos)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="tripletex_csv_dump",
                export_type_label=_EXPORT_LABELS["tripletex_csv_dump"],
                target_route="ledger_import",
                ledger_format="tripletex_csv",
                confidence="high",
                program_slug="tripletex",
                program_name="Tripletex",
                years=years,
                summary=(
                    f"Tripletex Årsregnskap CSV-eksport{_years_label(years)} "
                    f"({len(csv_infos)} CSV-filer). "
                    "Myntos leser bilag, mva-koder og inngående balanse samlet."
                ),
                details={
                    "csv_files": len(csv_infos),
                    "has_kontospesifikasjon": has_konto,
                    "has_bilagsoversikt": has_bilag,
                    "has_saldobalanse": has_saldo,
                },
            )

        # 3. Non-SAF-T ledger file inside a ZIP (SIE4, GBAT10, Journal CSV/XLSX),
        # capped to at most 20 probed members and 64 MiB total decompressed bytes (SEC-11).
        probed_ledger = 0
        sniffed_total = 0
        max_sniff_total = 64 * 1024 * 1024
        for info in sorted(archive.infolist(), key=lambda i: i.filename):
            if info.is_dir() or "__MACOSX/" in info.filename or info.flag_bits & 0x1:
                continue
            low = info.filename.lower()
            if not low.endswith((".se", ".si", ".gbat", ".txt", ".csv", ".xlsx")):
                continue
            if info.file_size == 0 or info.file_size > _MAX_XLSX_SNIFF_BYTES:
                continue
            if probed_ledger >= 20 or sniffed_total >= max_sniff_total:
                break
            probed_ledger += 1
            try:
                with archive.open(info) as member:
                    if low.endswith(".xlsx"):
                        budget = min(_MAX_XLSX_SNIFF_BYTES, max_sniff_total - sniffed_total)
                        sample = member.read(budget + 1)
                        if len(sample) > budget:
                            continue
                    else:
                        sample = member.read(_SNIFF_HEAD_BYTES)
            except (zipfile.BadZipFile, EOFError, RuntimeError, zlib.error, NotImplementedError):
                continue
            sniffed_total += len(sample)
            fmt = formats.can_parse_as_ledger(sample)
            if fmt is not None:
                inner = detect_file(
                    info.filename.rsplit("/", 1)[-1],
                    io.BytesIO(sample),
                    company_orgnr=company_orgnr,
                    size=info.file_size,
                )
                member_base = info.filename.rsplit("/", 1)[-1]
                return DetectedFile(
                    filename=filename,
                    size=size,
                    export_type=inner.export_type,
                    export_type_label=inner.export_type_label,
                    target_route="ledger_import",
                    ledger_format=fmt,
                    confidence=inner.confidence,
                    program_slug=inner.program_slug,
                    program_name=inner.program_name,
                    years=inner.years,
                    orgnr=inner.orgnr,
                    orgnr_matches=inner.orgnr_matches,
                    summary=(
                        f"ZIP-arkiv med {inner.export_type_label.lower()} "
                        f"(«{member_base}»). {inner.summary}"
                    ),
                    details={"inner_ledger_file": info.filename, **inner.details},
                )

        # 4. Standalone Bilag ZIP (PDFs and/or images)
        doc_infos = [
            info
            for info in archive.infolist()
            if not info.is_dir()
            and "__MACOSX/" not in info.filename
            and info.filename.lower().endswith(_DOC_EXTS)
        ]
        if doc_infos:
            prog = identify_program(filename=filename)
            who = f" fra {prog.name}" if prog is not None else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="bilag_zip",
                export_type_label=_EXPORT_LABELS["bilag_zip"],
                target_route="bilag_zip",
                confidence="high",
                program_slug=prog.slug if prog is not None else None,
                program_name=prog.name if prog is not None else None,
                summary=(
                    f"Bilagsarkiv{who} med {len(doc_infos)} PDF/bilde-filer. "
                    "Myntos kobler dem til importerte bilag og lagrer resten trygt "
                    "i dokumentarkivet."
                ),
                details={"document_files": len(doc_infos)},
            )

    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="medium",
        summary="ZIP-arkivet inneholder verken SAF-T, hovedbok eller gjenkjennelige bilagsvedlegg.",
    )


def detect_file(
    filename: str,
    stream: BinaryIO,
    *,
    company_orgnr: str | None,
    size: int | None = None,
) -> DetectedFile:
    """Auto-detect export type, accounting program, and target route from ``stream``."""
    stream.seek(0)
    if size is None:
        stream.seek(0, io.SEEK_END)
        size = stream.tell()
        stream.seek(0)

    if size == 0:
        return DetectedFile(
            filename=filename,
            size=0,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="high",
            summary="Filen er tom.",
        )

    head = stream.read(_SNIFF_HEAD_BYTES)
    stream.seek(0)

    # 1. PDF
    if head.startswith(_PDF_MAGIC):
        return _detect_pdf(filename, stream, size, company_orgnr)

    # 2. ZIP or XLSX
    if head.startswith(_ZIP_MAGIC):
        return _detect_zip(filename, stream, size, company_orgnr)

    # 3. XML (SAF-T, camt.053, EHF)
    element = reader.document_element(io.BytesIO(head))
    if element is not None:
        namespace, local = element
        if local == "AuditFile":
            meta = _sniff_saft_header(io.BytesIO(head))
            prog = identify_program(
                software=meta.software, software_id=meta.software_id, filename=filename
            )
            years = [meta.year] if meta.year is not None else []
            org_ok, warn = _orgnr_warning(meta.orgnr, company_orgnr)
            who = (
                f" fra {prog.name}"
                if prog is not None
                else (f" fra {meta.software}" if meta.software else "")
            )
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="saft_xml",
                export_type_label=_EXPORT_LABELS["saft_xml"],
                target_route="ledger_import",
                ledger_format="saft",
                confidence="high",
                program_slug=prog.slug if prog is not None else None,
                program_name=prog.name if prog is not None else meta.software,
                years=years,
                orgnr=meta.orgnr,
                orgnr_matches=org_ok,
                summary=f"SAF-T Financial-fil{who}{_years_label(years)}.{warn}",
                details={
                    "audit_file_version": meta.audit_file_version,
                    "software_raw": meta.software,
                    "software_id": meta.software_id,
                },
            )
        if local == "Document" and "camt.05" in namespace:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="bank_camt",
                export_type_label=_EXPORT_LABELS["bank_camt"],
                target_route="bank",
                confidence="high",
                summary="Kontoutskrift fra bank (ISO 20022 camt.053). Importeres under Bank.",
            )
        if local in {"Invoice", "CreditNote"}:
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="ehf_invoice",
                export_type_label=_EXPORT_LABELS["ehf_invoice"],
                target_route="ehf",
                confidence="high",
                summary="EHF-faktura eller kreditnota. Importeres under Innkommende fakturaer.",
            )
        if local == "mvaMeldingDto" or ("skattemeldingformerverdiavgift" in namespace.lower()):
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="mva_melding_xml",
                export_type_label=_EXPORT_LABELS["mva_melding_xml"],
                target_route="mva",
                confidence="high",
                summary=(
                    "Mva-melding (XML) fra Altinn / Skatteetaten. Importeres under Mva-melding."
                ),
            )
        if local in {"A07AOrdningenAvstemmingsinformasjon", "avstemmingsinformasjon"} or (
            local == "melding" and "a-ordningen" in namespace.lower()
        ):
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="a07_avstemming",
                export_type_label=_EXPORT_LABELS["a07_avstemming"],
                target_route="amelding",
                confidence="high",
                summary="Avstemmingsrapport for a-melding (A07). Importeres under A-melding.",
            )
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="unsupported",
            export_type_label=_EXPORT_LABELS["unsupported"],
            target_route="unsupported",
            confidence="medium",
            summary=(
                f"XML-fil med rotelement «{local}» "
                "(ikke SAF-T, camt.053, EHF, mva-melding eller A07)."
            ),
        )

    # 4. SIE4 (.se / .si)
    if formats.is_sie4(head):
        meta_sie = formats.sniff_sie4_metadata(head)
        raw_prog = meta_sie.get("program")
        software = raw_prog if isinstance(raw_prog, str) else None
        raw_org = meta_sie.get("orgnr")
        orgnr = raw_org if isinstance(raw_org, str) else None
        raw_year = meta_sie.get("year")
        years_sie: list[int] = [raw_year] if isinstance(raw_year, int) else []
        prog = identify_program(software=software, filename=filename)
        org_ok, warn = _orgnr_warning(orgnr, company_orgnr)
        who = f" fra {prog.name}" if prog is not None else (f" fra {software}" if software else "")
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="sie4",
            export_type_label=_EXPORT_LABELS["sie4"],
            target_route="ledger_import",
            ledger_format="sie4",
            confidence="high",
            program_slug=prog.slug if prog is not None else None,
            program_name=prog.name if prog is not None else software,
            years=years_sie,
            orgnr=orgnr,
            orgnr_matches=org_ok,
            summary=(
                f"SIE4 regnskapsfil{who}{_years_label(years_sie)}. "
                f"Klar for gjennomgang og import.{warn}"
            ),
            details={"program_raw": software},
        )

    # 5. GBAT10
    if formats.is_gbat10(head):
        years_gbat = formats.sniff_gbat10_years(head)
        prog = identify_program(filename=filename)
        who = f" ({prog.name})" if prog is not None else ""
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="gbat10",
            export_type_label=_EXPORT_LABELS["gbat10"],
            target_route="ledger_import",
            ledger_format="gbat10",
            confidence="high",
            program_slug=prog.slug if prog is not None else None,
            program_name=prog.name if prog is not None else None,
            years=years_gbat,
            summary=(
                f"Norsk GBAT10 regnskapsfil{who}{_years_label(years_gbat)}. "
                "Klar for gjennomgang og import."
            ),
        )

    # 6. Tripletex standalone Kontospesifikasjon / Bilagsoversikt CSV
    if formats.is_tripletex_ledger_csv(head):
        years_ttx: set[int] = set()
        for m in _YEAR_RE.finditer(filename):
            yr = int(m.group(1))
            if 2000 <= yr <= 2100:
                years_ttx.add(yr)
        if not years_ttx:
            rows_ttx = parse_csv_matrix(head)
            for row in rows_ttx[1:50]:
                for cell in row[:5]:
                    d = parse_date(cell)
                    if d is not None and 2000 <= d.year <= 2100:
                        years_ttx.add(d.year)
        years_sorted = sorted(years_ttx)
        return DetectedFile(
            filename=filename,
            size=size,
            export_type="tripletex_csv_dump",
            export_type_label=_EXPORT_LABELS["tripletex_csv_dump"],
            target_route="ledger_import",
            ledger_format="tripletex_csv",
            confidence="high",
            program_slug="tripletex",
            program_name="Tripletex",
            years=years_sorted,
            summary=(
                f"Tripletex hovedbok/bilagsoversikt CSV{_years_label(years_sorted)}. "
                "Har du flere månedsfiler eller Saldobalanse fra samme år, slipp alle sammen."
            ),
        )

    # 7. Tabular CSV: Journal, Saldobalanse, Parties, or Products
    rows = parse_csv_matrix(head)
    if len(rows) >= 2:
        col_map = formats.detect_journal_columns(rows)
        if col_map is not None and len(rows) > col_map.header_row_index + 1:
            years_csv = _sniff_years_from_journal_rows(rows, col_map.date, col_map.header_row_index)
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            if prog_slug is None and col_map.vendor_hint:
                found_vendor = identify_program(software=col_map.vendor_hint)
                if found_vendor is not None:
                    prog_slug, prog_name = found_vendor.slug, found_vendor.name
                else:
                    prog_name = col_map.vendor_hint
            who = f" fra {prog_name}" if prog_name else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="journal_csv",
                export_type_label=_EXPORT_LABELS["journal_csv"],
                target_route="ledger_import",
                ledger_format="journal_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=years_csv,
                summary=(
                    f"Hovedbok / bilagsjournal (CSV){who}{_years_label(years_csv)}. "
                    "Klar for gjennomgang og import."
                ),
            )

        if _looks_like_saldobalanse(rows):
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            who = f" fra {prog_name}" if prog_name else ""
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="saldobalanse_csv",
                export_type_label=_EXPORT_LABELS["saldobalanse_csv"],
                target_route="saldobalanse",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=f"Saldobalanse (CSV){who}. Kan brukes til å opprette inngående balanse.",
            )

        sheet_kind_csv, sheet_years_csv, sheet_meta_csv = _detect_invoices_or_expenses(rows)
        if sheet_kind_csv == "invoices":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="invoices_csv",
                export_type_label=_EXPORT_LABELS["invoices_csv"],
                target_route="invoices_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years_csv,
                summary=(
                    f"Salgsfakturaer (CSV){_years_label(sheet_years_csv)}. "
                    "Kan forhåndsvises og importeres som fakturautkast eller utstedte fakturaer."
                ),
                details=sheet_meta_csv,
            )
        if sheet_kind_csv == "expenses":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="expenses_csv",
                export_type_label=_EXPORT_LABELS["expenses_csv"],
                target_route="expenses_csv",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                years=sheet_years_csv,
                summary=(
                    f"Utgifter eller leverandørfakturaer (CSV){_years_label(sheet_years_csv)}. "
                    "Kan forhåndsvises og importeres som betalte utgifter eller ubetalte fakturaer."
                ),
                details=sheet_meta_csv,
            )

        kind, meta_pp = _detect_parties_or_products(rows)
        if kind == "parties":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="parties_csv",
                export_type_label=_EXPORT_LABELS["parties_csv"],
                target_route="parties",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary=(
                    "Kunde- eller leverandørliste (CSV). "
                    "Kan importeres direkte til kontaktregisteret."
                ),
                details=meta_pp,
            )
        if kind == "products":
            prog_slug, prog_name = _infer_program_from_banner(rows, filename)
            return DetectedFile(
                filename=filename,
                size=size,
                export_type="products_csv",
                export_type_label=_EXPORT_LABELS["products_csv"],
                target_route="products",
                confidence="high",
                program_slug=prog_slug,
                program_name=prog_name,
                summary="Produktliste (CSV). Kan importeres direkte til produktregisteret.",
                details=meta_pp,
            )

    # Check if text looks like an unknown plain text file
    _ = decode_text_bytes(head[:256])
    return DetectedFile(
        filename=filename,
        size=size,
        export_type="unsupported",
        export_type_label=_EXPORT_LABELS["unsupported"],
        target_route="unsupported",
        confidence="low",
        summary=(
            "Filen ble ikke gjenkjent som SAF-T, Tripletex CSV, SIE4, GBAT10, hovedbok, "
            "saldobalanse, faktura-/utgiftsliste, kontakt-/produktliste eller bilagsarkiv."
        ),
    )


def supported_programs_catalogue() -> dict[str, Any]:
    """Machine-readable catalogue of all supported accounting programs and export formats."""
    return {
        "programs": [
            {
                "slug": p.slug,
                "name": p.name,
                "region": p.region,
                "recommended_format": (
                    p.supported_formats[0] if p.supported_formats else "saft_zip"
                ),
                "supported_formats": list(p.supported_formats),
                "has_complete_export": any(
                    fmt in p.supported_formats
                    for fmt in ("complete_export_zip", "kronel_dump", "myntos_dump")
                ),
                "export_guide": p.export_hint,
            }
            for p in PROGRAMS
        ],
        "formats": [
            {
                "code": "kronel_dump",
                "label": "Kronel regnskapsdump (ZIP med PDF-er og bilder)",
                "extensions": [".zip"],
                "target_route": "ledger_import",
                "description": (
                    "Komplett regnskapsdump fra Kronel (kronel-dump-*.zip) uten SAF-T: "
                    "kontoplan, parter, produkter, bilag med mva og originale bilagsvedlegg "
                    "(PDF/bilder) lagt rett på hvert bilag."
                ),
            },
            {
                "code": "myntos_dump",
                "label": "Myntos regnskapsdump (ZIP med PDF-er og bilder)",
                "extensions": [".zip"],
                "target_route": "ledger_import",
                "description": (
                    "Komplett regnskapsdump fra Myntos (myntos-dump-*.zip) uten SAF-T: "
                    "kontoplan, parter, produkter, bilag med mva og originale bilagsvedlegg "
                    "(PDF/bilder) lagt rett på hvert bilag."
                ),
            },
            {
                "code": "saft",
                "label": "SAF-T Financial (XML / ZIP / Komplett eksport)",
                "extensions": [".xml", ".zip"],
                "target_route": "ledger_import",
                "description": (
                    "Norsk standardformat (v1.10-v1.40) fra Tripletex, Fiken "
                    "(inkludert Komplett eksport), PowerOffice Go, Conta, Visma "
                    "eAccounting/Business/Global/.net/Mamut, DNB Regnskap, SpareBank 1 "
                    "Regnskap, Uni Economy, 24SevenOffice/Finago, Duett, Xledger, Luca, "
                    "Systima og Agro."
                ),
            },
            {
                "code": "tripletex_csv",
                "label": "Tripletex Årsregnskap (CSV-eksport ZIP eller CSV-er)",
                "extensions": [".zip", ".csv"],
                "target_route": "ledger_import",
                "description": (
                    "Tripletex-eksport fra Regnskap → Årsregnskap (Kontospesifikasjon, "
                    "Bilagsoversikt og Saldobalanse). Krysskobler automatisk mva-koder, "
                    "mva-beløp, parter, dimensjoner og inngående balanse."
                ),
            },
            {
                "code": "sie4",
                "label": "Nordisk SIE4 (.se / .si)",
                "extensions": [".se", ".si"],
                "target_route": "ledger_import",
                "description": (
                    "Standard nordisk regnskapsformat brukt av Visma eAccounting "
                    "(Spiris), Fortnox, Bokio og Björn Lundén."
                ),
            },
            {
                "code": "gbat10",
                "label": "Norsk GBAT10",
                "extensions": [".txt", ".csv", ".gbat"],
                "target_route": "ledger_import",
                "description": (
                    "Eldre norsk bilagseksportformat brukt av Mamut, Visma "
                    "Global/Business, Tripletex og Duett."
                ),
            },
            {
                "code": "journal_tabular",
                "label": "Hovedbok / bilagsjournal (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "ledger_import",
                "description": (
                    "Generell hovedbok- eller bilagsjournaleksport fra PowerOffice, "
                    "Fiken Excel, Conta, Visma, Uni/DNB/SB1, Xero (Account Transactions), "
                    "QuickBooks (General Ledger) eller egne regneark."
                ),
            },
            {
                "code": "tripletex_printout_pdf",
                "label": "Tripletex bilagsutskrift med vedlegg (PDF)",
                "extensions": [".pdf"],
                "target_route": "printout_vedlegg",
                "description": (
                    "Samlet utskrift fra Tripletex (Bilag → Bilagsoversikt → Skriv ut "
                    "valgte bilag). Deles automatisk opp per bilag og legges i bilagsarkivet."
                ),
            },
            {
                "code": "bilag_zip",
                "label": "Bilagsarkiv (ZIP med PDF og bilder)",
                "extensions": [".zip"],
                "target_route": "bilag_zip",
                "description": (
                    "ZIP med bilagsvedlegg fra Fiken, PowerOffice, Conta, Visma, "
                    "Tripletex, DNB eller Uni. Matcher bilagsnumre automatisk og lagrer "
                    "øvrige filer trygt i dokumentarkivet."
                ),
            },
            {
                "code": "saldobalanse",
                "label": "Saldobalanse / Trial Balance (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "saldobalanse",
                "description": (
                    "Saldobalanse fra ethvert norsk eller internasjonalt program for å "
                    "opprette inngående balanse."
                ),
            },
            {
                "code": "parties",
                "label": "Kunder og leverandører (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "parties",
                "description": (
                    "Kontaktlister med automatisk org.nr.-validering og gjenkjenning av "
                    "kunde- vs. leverandørkolonner."
                ),
            },
            {
                "code": "products",
                "label": "Produkter og varer (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "products",
                "description": (
                    "Produkt- og varekartotek med pris, kostpris, salgskonto og mva-kode."
                ),
            },
            {
                "code": "invoices_csv",
                "label": "Salgsfakturaer (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "invoices_csv",
                "description": (
                    "Enkelt regneark med utgående salgsfakturaer (kunde, dato, beskrivelse, "
                    "beløp og mva) som importeres som utkast eller utstedte fakturaer uten "
                    "debet/kredit."
                ),
            },
            {
                "code": "expenses_csv",
                "label": "Utgifter og leverandørfakturaer (CSV eller Excel .xlsx)",
                "extensions": [".csv", ".xlsx"],
                "target_route": "expenses_csv",
                "description": (
                    "Enkelt regneark med utgifter og innkommende fakturaer (dato, leverandør, "
                    "kategori, beløp, mva og betalt/ubetalt) uten debet/kredit."
                ),
            },
        ],
    }


__all__ = [
    "Confidence",
    "DetectedFile",
    "ExportType",
    "TargetRoute",
    "detect_file",
    "supported_programs_catalogue",
]

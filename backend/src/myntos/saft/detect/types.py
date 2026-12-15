"""Types, header signatures, and metadata helpers for export auto-detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pypdf.errors import PyPdfError

from myntos.saft.formats.common import identify_program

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

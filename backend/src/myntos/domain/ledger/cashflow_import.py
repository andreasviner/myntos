"""Bulk Excel (``.xlsx``) and CSV import plus company-tailored Excel templates for In and out.

Users who do bookkeeping periodically (for example monthly or once a year) often
have 50 to 300 payments ready in a spreadsheet. Entering them one by one on
``/kontantstrom/`` is slow, while the general-ledger migration importer under
``/tidligere-program/`` expects double-entry debit/credit exports from another
accounting program.

This module provides two things directly for the cash-flow register
(``/kontantstrom/``):

1. :func:`build_cashflow_template_xlsx`: generates a pure-Python OOXML ``.xlsx``
   workbook tailored to one company's live active categories, VAT registration
   status, and language (Norwegian Bokmål or English). It includes:
   - Sheet 1 (``Inn og ut`` / ``In and out``): frozen styled headers, clear
     column instructions, two realistic example rows, and Excel dropdown data
     validation for direction, category, VAT code, and payment method.
   - Sheet 2 (``Kategorier`` / ``Categories``): every active cash-flow category
     available to the company, with its direction, code, NS 4102 account,
     default VAT code, and plain-language note.
   - Sheet 3 (``MVA-koder`` / ``VAT codes``): every SAF-T VAT code the company
     is allowed to use today.
2. :func:`import_cashflow_spreadsheet`: parses an uploaded ``.xlsx`` or ``.csv``
   file covering both money in (``inn``) and money out (``ut``), validates every
   row against Norwegian bookkeeping rules (exact ``Decimal`` amounts, period
   locks, closed years, company VAT status, VAT side matching, SAF-T text
   bounds, and existing-ledger duplicate checks), and either previews the result
   (``dry_run=True``) or books every valid row via
   :func:`~myntos.domain.ledger.service.record_cash_flow` inside per-row
   savepoints.

Every monetary figure stays exact :class:`~decimal.Decimal` end-to-end, every
query is scoped to ``company.id``, and nothing commits inside these functions
(the request owns the transaction).
"""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.core.clock import zip_datetime as _zip_datetime
from myntos.core.i18n import Language
from myntos.domain.ledger import (
    kontoplan,
    landbruk,
    period_locks,
    posting,
    vatstatus,
)
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import (
    CASH_FLOW_TYPES,
    CashFlowDirection,
    CashFlowType,
    types_for,
)
from myntos.domain.ledger.cashflow import (
    requires_bilag as cashflow_requires_bilag,
)
from myntos.domain.ledger.chart import (
    ADVANCE_TAX_ACCOUNT,
    AGA_PAYABLE_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    DIVIDEND_PAYABLE_ACCOUNT,
    LANDBRUK_ACCOUNTS,
    NO_VAT_CODE,
    SALARY_PAYABLE_ACCOUNT,
    STANDARD_TAX_CODES,
    TAX_CODES_BY_CODE,
    TAX_PAYABLE_ACCOUNT,
    SeedTaxCode,
)
from myntos.domain.ledger.errors import InvalidCashFlowImportError, LedgerError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Journal,
    Party,
    PartyType,
    Transaction,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ORE, ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.mva.codes import CodeKind, kind_of
from myntos.domain.skatt_ekstra._common import decode_csv_bytes, detect_csv_delimiter
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.formats.common import normalize_header, parse_amount, parse_date
from myntos.saft.xlsx_export import XLSX_MEDIA_TYPE, sanitize_cell_text
from myntos.saft.xlsx_reader import is_xlsx, read_xlsx

__all__ = [
    "MAX_IMPORT_BYTES",
    "MAX_IMPORT_ROWS",
    "XLSX_MEDIA_TYPE",
    "CashFlowImportResult",
    "CashFlowImportRowInput",
    "CashFlowImportRowOutcome",
    "build_cashflow_template_xlsx",
    "category_label_for_language",
    "import_cashflow_rows",
    "import_cashflow_spreadsheet",
    "template_filename",
]

MAX_IMPORT_BYTES = 5 * 1024 * 1024  # 5 MiB ceiling
MAX_IMPORT_ROWS = 500
_MAX_AMOUNT = Decimal("100000000000.00")
_SAFT_LONG_TEXT_MAX = 255
_DATA_VALIDATION_LAST_ROW = 503  # Row 4..503 = 500 data rows matching MAX_IMPORT_ROWS

_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
_SPACE_COLLAPSE_RE = re.compile(r"\s+")
_FOUR_DIGIT_ACCOUNT_RE = re.compile(r"^([1-8]\d{3})(?:\b|\s|$)")
_LEADING_CODE_RE = re.compile(r"^(\d{1,2})\b")
_TRAILING_ACCOUNT_PARENS_RE = re.compile(r"\s*\(\d{4}\)\s*$")
_NON_DIGITS_RE = re.compile(r"\D+")

_NS_CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_DOC_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_REL_OFFICE_DOC = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_REL_WORKSHEET = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_REL_STYLES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"

# Style indices matching _styles_xml().
_STYLE_BODY = 0
_STYLE_HEADER = 1
_STYLE_BANNER = 2
_STYLE_TIP = 3
_STYLE_MONEY = 4
_STYLE_NOTE = 5
_STYLE_EXAMPLE = 6
_STYLE_EXAMPLE_MONEY = 7

# Expected normalized header keys used to locate the real header row (skipping
# instruction banners in rows 1-2 of the downloadable template).
_EXPECTED_HEADERS = frozenset(
    {
        "dato",
        "date",
        "betalingsdato",
        "bilagsdato",
        "transaksjonsdato",
        "payment_date",
        "occurred_on",
        "retning",
        "direction",
        "inn_ut",
        "inn_eller_ut",
        "in_out",
        "kategori",
        "category",
        "hva_gjaldt_det",
        "typekode",
        "type_code",
        "beskrivelse",
        "description",
        "belop_inkl_mva",
        "belop",
        "amount_incl_vat",
        "amount",
        "mva_kode",
        "vat_code",
        "mva_belop",
        "vat_amount",
        "mva",
        "vat",
        "motpart",
        "counterparty",
        "betalt_via",
        "payment_method",
    }
)

_PREFERRED_SHEET_KEYWORDS = (
    "inn og ut",
    "in and out",
    "betalinger",
    "payments",
    "kontantstrom",
    "kontantstrøm",
    "cashflow",
)

_REFERENCE_SHEET_NAMES = frozenset(
    {
        "kategorier",
        "categories",
        "mva-koder",
        "mva koder",
        "vat codes",
        "veiledning",
        "instructions",
    }
)

_INN_TOKENS = frozenset(
    {
        "inn",
        "in",
        "penger inn",
        "money in",
        "innbetaling",
        "inntekt",
        "income",
        "salg",
        "sale",
        "credit",
        "kredit",
        "+",
    }
)
_UT_TOKENS = frozenset(
    {
        "ut",
        "out",
        "penger ut",
        "money out",
        "utbetaling",
        "utgift",
        "kostnad",
        "expense",
        "kjop",
        "kjøp",
        "purchase",
        "debit",
        "debet",
        "-",
    }
)
_CASH_METHOD_TOKENS = frozenset({"kontant", "kasse", "cash", "1900", "kontanter"})
_CREDIT_CARD_METHOD_TOKENS = frozenset(
    {
        "kredittkort",
        "credit card",
        "creditcard",
        "credit_card",
        "firmakort",
        "company card",
        "corporate card",
        "kort",
        "card",
        "visa",
        "mastercard",
        "eurocard",
        "amex",
        "cc",
        "2385",
    }
)
_BANK_METHOD_TOKENS = frozenset(
    {
        "bank",
        "bankkonto",
        "bank account",
        "bankkort",
        "debit",
        "debit card",
        "debetkort",
        "vipps",
        "overforing",
        "overføring",
        "transfer",
        "1920",
    }
)

# English labels for base cash-flow categories, used both when generating the
# English Excel template and when matching English category names on upload.
_EN_BASE_CATEGORY_LABELS: dict[str, str] = {
    # Money in
    "salg_hoy_sats": "Sales with 25% VAT",
    "salg_middels_sats": "Sales with 15% VAT",
    "salg_lav_sats": "Sales with 12% VAT",
    "salg_utenfor_loven": "Sales without VAT",
    "salg_eksport": "Export sales (abroad)",
    "salg_driftsmiddel": "Sale of fixed asset",
    "annen_inntekt": "Other income",
    "renteinntekt": "Interest income",
    "valutagevinst": "Foreign exchange gain",
    "mva_tilgode": "VAT refund from Skatteetaten",
    "laneopptak": "New loan received",
    "egenkapitalinnskudd": "Owner deposit",
    # Money out
    "varekjop": "Purchase of goods",
    "mva_innforsel": "Import VAT paid (customs)",
    "fremmed_tjeneste": "Accounting, audit, and consulting",
    "lonn": "Employee salary",
    "arbeidsgiveravgift": "Employer's national insurance",
    "husleie": "Rent of premises",
    "strom": "Electricity and heating",
    "inventar": "Tools and equipment",
    "driftsmiddel": "Major asset purchase (driftsmiddel)",
    "kontorrekvisita": "Office supplies",
    "datakostnad": "Software and IT expenses",
    "telefon_internett": "Phone and internet",
    "bilkostnad": "Fuel and vehicle expenses",
    "reise": "Travel and accommodation",
    "markedsforing": "Advertising and marketing",
    "forsikring": "Insurance",
    "bankgebyr": "Bank and card fees",
    "rentekostnad": "Interest and loan costs",
    "valutatap": "Foreign exchange loss",
    "avdrag_lan": "Loan repayment",
    "kredittkort_oppgjor": "Credit card bill payment",
    "mva_oppgjor": "VAT payment to Skatteetaten",
    "lonn_utbetaling": "Net salary paid (payable)",
    "forskuddstrekk": "Withholding tax paid",
    "arbeidsgiveravgift_oppgjor": "Employer national insurance paid (payable)",
    "forskuddsskatt": "Advance corporate tax",
    "skatt_oppgjor": "Corporate tax settlement / payable tax",
    "annen_kostnad": "Other operating expenses",
    "privatuttak": "Owner withdrawal",
    # Farming add-on (landbruk)
    "landbruk_melk": "Milk settlement",
    "landbruk_distriktstilskudd_melk": "Regional milk subsidy",
    "landbruk_slakt": "Slaughter settlement",
    "landbruk_distriktstilskudd_slakt": "Regional slaughter subsidy",
    "landbruk_livdyr": "Sale of livestock",
    "landbruk_korn": "Grain settlement and seed sales",
    "landbruk_grovfor_salg": "Sale of hay, straw, and roughage",
    "landbruk_poteter": "Sale of potatoes",
    "landbruk_gront": "Sale of vegetables, fruit, and berries",
    "landbruk_egg": "Sale of eggs and animal products",
    "landbruk_ull": "Sale of wool and hides",
    "landbruk_leiekjoring": "Contract farming for others",
    "landbruk_skogsvirke": "Timber settlement and firewood sales",
    "landbruk_tilskudd_areal": "Production subsidy: acreage",
    "landbruk_tilskudd_kulturlandskap": "Production subsidy: cultural landscape",
    "landbruk_tilskudd_husdyr": "Production subsidy: livestock",
    "landbruk_tilskudd_driftstilskudd": "Production subsidy: operations",
    "landbruk_tilskudd_beite": "Production subsidy: grazing",
    "landbruk_tilskudd_avloser": "Farm relief subsidy",
    "landbruk_tilskudd_miljo": "Environmental subsidy",
    "landbruk_tilskudd_annet": "Other farm subsidy",
    "landbruk_jordleie_inn": "Land and pasture rental income",
    "landbruk_jakt": "Hunting and fishing rental income",
    "landbruk_kvote_inn": "Milk quota rental income",
    "landbruk_erstatning": "Crop or livestock compensation",
    "landbruk_andel_utbetalt": "Cooperative share capital payout",
    "landbruk_skogfond_frigitt": "Forestry fund payout",
    "landbruk_trekk_avgift": "Deduction: marketing and research levy",
    "landbruk_trekk_andel": "Deduction: cooperative share deposit",
    "landbruk_trekk_skogfond": "Deduction: forestry fund",
    "landbruk_trekk_tilskudd": "Subsidy reduction or deductible",
    "landbruk_kraftfor": "Concentrate feed",
    "landbruk_grovfor_kjop": "Purchase of roughage and straw",
    "landbruk_annet_for": "Minerals and supplementary feed",
    "landbruk_gjodsel": "Fertilizer and lime",
    "landbruk_savarer": "Seeds and seed potatoes",
    "landbruk_plantevern": "Crop protection products",
    "landbruk_forbruksmateriell": "Bale wrap, bedding, and consumables",
    "landbruk_konservering": "Silage additives and preservation",
    "landbruk_veterinaer": "Veterinary services",
    "landbruk_medisin": "Animal medicine",
    "landbruk_semin": "Insemination and breeding fees",
    "landbruk_husdyrkontroll": "Livestock recording",
    "landbruk_leiekjoring_kjop": "Hired agricultural machinery work",
    "landbruk_avloser": "Farm relief worker",
    "landbruk_kjop_dyr": "Purchase of livestock",
    "landbruk_jordleie_ut": "Land and pasture lease",
    "landbruk_kvote_ut": "Milk quota lease",
}

# Common plain-language Norwegian and English shorthand names people type into spreadsheets.
_CATEGORY_ALIASES: dict[str, str] = {
    # Money in
    "salg": "salg_hoy_sats",
    "sales": "salg_hoy_sats",
    "salg 25": "salg_hoy_sats",
    "salg 25%": "salg_hoy_sats",
    "sales 25%": "salg_hoy_sats",
    "salg 15": "salg_middels_sats",
    "salg 15%": "salg_middels_sats",
    "sales 15%": "salg_middels_sats",
    "salg 12": "salg_lav_sats",
    "salg 12%": "salg_lav_sats",
    "sales 12%": "salg_lav_sats",
    "salg 0%": "salg_utenfor_loven",
    "salg uten mva": "salg_utenfor_loven",
    "sales without vat": "salg_utenfor_loven",
    "eksport": "salg_eksport",
    "export": "salg_eksport",
    "inntekt": "annen_inntekt",
    "income": "annen_inntekt",
    "other income": "annen_inntekt",
    "tilskudd": "annen_inntekt",
    "grant": "annen_inntekt",
    "renter inn": "renteinntekt",
    "interest income": "renteinntekt",
    "innskudd": "egenkapitalinnskudd",
    "eierinnskudd": "egenkapitalinnskudd",
    "owner deposit": "egenkapitalinnskudd",
    "lan": "laneopptak",
    "loan": "laneopptak",
    # Money out
    "varer": "varekjop",
    "varekostnad": "varekjop",
    "goods": "varekjop",
    "cogs": "varekjop",
    "programvare": "datakostnad",
    "programvare og it-tjenester": "datakostnad",
    "it": "datakostnad",
    "it-kostnader": "datakostnad",
    "software": "datakostnad",
    "saas": "datakostnad",
    "hosting": "datakostnad",
    "server": "datakostnad",
    "kontor": "kontorrekvisita",
    "rekvisita": "kontorrekvisita",
    "office": "kontorrekvisita",
    "office supplies": "kontorrekvisita",
    "husleie": "husleie",
    "leie": "husleie",
    "rent": "husleie",
    "strom": "strom",
    "electricity": "strom",
    "telefon": "telefon_internett",
    "internett": "telefon_internett",
    "mobil": "telefon_internett",
    "phone": "telefon_internett",
    "internet": "telefon_internett",
    "reise": "reise",
    "reisekostnad": "reise",
    "travel": "reise",
    "bil": "bilkostnad",
    "drivstoff": "bilkostnad",
    "fuel": "bilkostnad",
    "car": "bilkostnad",
    "markedsforing": "markedsforing",
    "reklame": "markedsforing",
    "marketing": "markedsforing",
    "ads": "markedsforing",
    "annonsering": "markedsforing",
    "konsulent": "fremmed_tjeneste",
    "regnskap": "fremmed_tjeneste",
    "revisor": "fremmed_tjeneste",
    "advokat": "fremmed_tjeneste",
    "accounting": "fremmed_tjeneste",
    "consulting": "fremmed_tjeneste",
    "legal": "fremmed_tjeneste",
    "utstyr": "inventar",
    "verktoy": "inventar",
    "equipment": "inventar",
    "tools": "inventar",
    "forsikring": "forsikring",
    "insurance": "forsikring",
    "gebyr": "bankgebyr",
    "bankgebyr": "bankgebyr",
    "bank fee": "bankgebyr",
    "bank fees": "bankgebyr",
    "renter": "rentekostnad",
    "interest": "rentekostnad",
    "lonn": "lonn",
    "salary": "lonn",
    "payroll": "lonn",
    "nettolonn": "lonn_utbetaling",
    "utbetalt lonn": "lonn_utbetaling",
    "utbetalt skyldig nettolonn": "lonn_utbetaling",
    "lonnsutbetaling": "lonn_utbetaling",
    "net salary": "lonn_utbetaling",
    "salary payout": "lonn_utbetaling",
    "salary payment": "lonn_utbetaling",
    "uttak": "privatuttak",
    "privat": "privatuttak",
    "withdrawal": "privatuttak",
    "annet": "annen_kostnad",
    "diverse": "annen_kostnad",
    "other": "annen_kostnad",
    "other expense": "annen_kostnad",
    "other expenses": "annen_kostnad",
    "mva": "mva_oppgjor",
    "vat payment": "mva_oppgjor",
    "skyldig arbeidsgiveravgift": "arbeidsgiveravgift_oppgjor",
    "innbetalt skyldig arbeidsgiveravgift": "arbeidsgiveravgift_oppgjor",
    "aga payment": "arbeidsgiveravgift_oppgjor",
    "employer tax payment": "arbeidsgiveravgift_oppgjor",
    "forskuddsskatt": "forskuddsskatt",
    "advance tax": "forskuddsskatt",
    "restskatt": "skatt_oppgjor",
    "betalbar skatt": "skatt_oppgjor",
    "selskapsskatt": "skatt_oppgjor",
    "corporate tax": "skatt_oppgjor",
    "tax settlement": "skatt_oppgjor",
    "kredittkort": "kredittkort_oppgjor",
    "betaling av kredittkort": "kredittkort_oppgjor",
    "kredittkortregning": "kredittkort_oppgjor",
    "kredittkortbetaling": "kredittkort_oppgjor",
    "kortregning": "kredittkort_oppgjor",
    "credit card": "kredittkort_oppgjor",
    "credit card payment": "kredittkort_oppgjor",
    "credit card bill": "kredittkort_oppgjor",
    "credit card bill payment": "kredittkort_oppgjor",
    "card payment": "kredittkort_oppgjor",
}

_EN_TAX_DESCRIPTIONS: dict[str, str] = {
    "0": "No VAT (outside VAT scope or not VAT-registered)",
    "1": "Input VAT, standard rate (25%)",
    "11": "Input VAT, food and beverage rate (15%)",
    "13": "Input VAT, low rate (12%)",
    "14": "Import VAT deducted, standard rate (25%)",
    "15": "Import VAT deducted, food rate (15%)",
    "3": "Output VAT, standard rate (25%)",
    "31": "Output VAT, food and beverage rate (15%)",
    "33": "Output VAT, low rate (12%)",
    "5": "Zero-rated domestic sales (exempt with right to deduct)",
    "52": "Zero-rated export sales outside Norway",
    "6": "Sales outside the Norwegian VAT Act",
    "81": "Import of goods, standard rate with deduction (25%)",
    "82": "Import of goods, standard rate without deduction (25%)",
    "83": "Import of goods, food rate with deduction (15%)",
    "84": "Import of goods, food rate without deduction (15%)",
    "85": "Import of goods, zero-rated (0%)",
    "86": "Services bought from abroad, reverse charge with deduction (25%)",
    "87": "Services bought from abroad, reverse charge without deduction (25%)",
    "88": "Services bought from abroad, low rate with deduction (12%)",
    "89": "Services bought from abroad, low rate without deduction (12%)",
    "91": "Domestic reverse charge with deduction (25%)",
    "92": "Domestic reverse charge without deduction (25%)",
}


def category_label_for_language(entry: CashFlowType, lang: Language) -> str:
    """Return a human-readable category label in ``nb`` or ``en``."""
    if lang != "en":
        return entry.label
    direct = _EN_BASE_CATEGORY_LABELS.get(entry.code)
    if direct is not None:
        return direct
    if entry.reverses is not None:
        base_en = _EN_BASE_CATEGORY_LABELS.get(entry.reverses)
        if base_en is not None:
            if entry.direction is CashFlowDirection.INN:
                return f"Refund: {base_en}"
            return f"Credit note: {base_en}"
    return entry.label


def template_filename(lang: Language) -> str:
    """Download filename for the cash-flow Excel import template."""
    return "myntos-in-and-out-template.xlsx" if lang == "en" else "myntos-inn-og-ut-mal.xlsx"


def _fold(text: str) -> str:
    lowered = text.strip().lower()
    lowered = lowered.replace("æ", "ae").replace("ø", "o").replace("å", "a")
    return _SPACE_COLLAPSE_RE.sub(" ", lowered)


def _name_key(name: str) -> str:
    return _SPACE_COLLAPSE_RE.sub(" ", name.strip()).lower()


# --- Company catalogue helper (shared by template & importer) -------------------


async def _company_active_catalogue(
    db: AsyncSession,
    *,
    company: Company,
    on_date: date,
) -> tuple[
    bool,
    dict[str, Account | None],
    dict[str, AccountType],
    list[CashFlowType],
    list[SeedTaxCode],
]:
    """Load active accounts, categories, and allowed tax codes for one company.

    Mirrors ``GET /api/v1/companies/{company_id}/cashflow/types`` so the
    downloadable template and the bulk importer agree with the web form.
    """
    registered = vatstatus.registered_on(company, on_date)
    allowed = vatstatus.allowed_tax_codes_on(company, on_date)
    segments = landbruk.segments_for(company)

    all_accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
    known = {acct.account_number for acct in all_accounts}
    active_by_number: dict[str, Account | None] = {
        acct.account_number: acct for acct in all_accounts if acct.is_active
    }
    account_types: dict[str, AccountType] = {
        acct.account_number: acct.account_type for acct in all_accounts if acct.is_active
    }
    for auto_seeded_liability in (
        CREDIT_CARD_ACCOUNT,
        TAX_PAYABLE_ACCOUNT,
        ADVANCE_TAX_ACCOUNT,
        AGA_PAYABLE_ACCOUNT,
        DIVIDEND_PAYABLE_ACCOUNT,
        SALARY_PAYABLE_ACCOUNT,
    ):
        if auto_seeded_liability not in known:
            active_by_number[auto_seeded_liability] = None
            account_types[auto_seeded_liability] = AccountType.GJELD
    if landbruk.SEGMENT in segments:
        for seed in LANDBRUK_ACCOUNTS:
            if seed.number not in known:
                active_by_number[seed.number] = None
                account_types[seed.number] = seed.account_type

    active_types: list[CashFlowType] = []
    for entry in types_for(segments=segments):
        if entry.account_number not in active_by_number:
            continue
        if not registered and entry.code in vatstatus.REGISTERED_ONLY_TYPES:
            continue
        active_types.append(entry)

    allowed_seeds = [seed for seed in STANDARD_TAX_CODES if allowed is None or seed.code in allowed]
    return registered, active_by_number, account_types, active_types, allowed_seeds


# --- 1. Pure-Python OOXML (.xlsx) Template Builder ------------------------------


@dataclass(frozen=True)
class _Cell:
    value: str | Decimal | int | None
    style: int = _STYLE_BODY


@dataclass(frozen=True)
class _DataValidation:
    sqref: str
    formula1: str
    prompt_title: str
    prompt: str


def _col_letters(index: int) -> str:
    chars: list[str] = []
    n = index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _format_decimal(value: Decimal) -> str:
    quantized = value.quantize(ORE)
    text = format(quantized, "f")
    return "0.00" if text == "-0.00" else text


def _xml_bytes(root: ET.Element) -> bytes:
    payload: bytes = ET.tostring(root, encoding="utf-8")
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + payload


def _styles_xml() -> bytes:
    """Build ``xl/styles.xml`` with Myntos ledger-green headers and clean tabular formats."""
    ET.register_namespace("", _NS_MAIN)
    ss = ET.Element(f"{{{_NS_MAIN}}}styleSheet")

    num_fmts = ET.SubElement(ss, f"{{{_NS_MAIN}}}numFmts", {"count": "1"})
    ET.SubElement(
        num_fmts,
        f"{{{_NS_MAIN}}}numFmt",
        {"numFmtId": "164", "formatCode": "#,##0.00"},
    )

    fonts = ET.SubElement(ss, f"{{{_NS_MAIN}}}fonts", {"count": "4"})
    # 0: regular body (#10201C)
    f0 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f0, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f0, f"{{{_NS_MAIN}}}color", {"rgb": "FF10201C"})
    ET.SubElement(f0, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})
    # 1: white bold header
    f1 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f1, f"{{{_NS_MAIN}}}b")
    ET.SubElement(f1, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f1, f"{{{_NS_MAIN}}}color", {"rgb": "FFFFFFFF"})
    ET.SubElement(f1, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})
    # 2: deep green bold banner
    f2 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f2, f"{{{_NS_MAIN}}}b")
    ET.SubElement(f2, f"{{{_NS_MAIN}}}sz", {"val": "11"})
    ET.SubElement(f2, f"{{{_NS_MAIN}}}color", {"rgb": "FF0B4F40"})
    ET.SubElement(f2, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})
    # 3: muted secondary text
    f3 = ET.SubElement(fonts, f"{{{_NS_MAIN}}}font")
    ET.SubElement(f3, f"{{{_NS_MAIN}}}sz", {"val": "10"})
    ET.SubElement(f3, f"{{{_NS_MAIN}}}color", {"rgb": "FF425954"})
    ET.SubElement(f3, f"{{{_NS_MAIN}}}name", {"val": "Calibri"})

    # Fills 0 and 1 are reserved by OOXML (none, gray125).
    fills = ET.SubElement(ss, f"{{{_NS_MAIN}}}fills", {"count": "5"})
    for pattern in ("none", "gray125"):
        fill = ET.SubElement(fills, f"{{{_NS_MAIN}}}fill")
        ET.SubElement(fill, f"{{{_NS_MAIN}}}patternFill", {"patternType": pattern})
    for hex_rgb in ("FF0B7A61", "FFE8F3F0", "FFF4F8F7"):
        fill = ET.SubElement(fills, f"{{{_NS_MAIN}}}fill")
        pf = ET.SubElement(fill, f"{{{_NS_MAIN}}}patternFill", {"patternType": "solid"})
        ET.SubElement(pf, f"{{{_NS_MAIN}}}fgColor", {"rgb": hex_rgb})

    borders = ET.SubElement(ss, f"{{{_NS_MAIN}}}borders", {"count": "2"})
    b0 = ET.SubElement(borders, f"{{{_NS_MAIN}}}border")
    for side in ("left", "right", "top", "bottom", "diagonal"):
        ET.SubElement(b0, f"{{{_NS_MAIN}}}{side}")
    b1 = ET.SubElement(borders, f"{{{_NS_MAIN}}}border")
    for side in ("left", "right", "top", "bottom"):
        s_el = ET.SubElement(b1, f"{{{_NS_MAIN}}}{side}", {"style": "thin"})
        ET.SubElement(s_el, f"{{{_NS_MAIN}}}color", {"rgb": "FFD5E2DE"})
    ET.SubElement(b1, f"{{{_NS_MAIN}}}diagonal")

    style_xfs = ET.SubElement(ss, f"{{{_NS_MAIN}}}cellStyleXfs", {"count": "1"})
    ET.SubElement(
        style_xfs,
        f"{{{_NS_MAIN}}}xf",
        {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0"},
    )

    cell_xfs = ET.SubElement(ss, f"{{{_NS_MAIN}}}cellXfs", {"count": "8"})
    # 0: _STYLE_BODY
    ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0", "xfId": "0"},
    )
    # 1: _STYLE_HEADER
    xf1 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "1",
            "fillId": "2",
            "borderId": "1",
            "xfId": "0",
            "applyFont": "1",
            "applyFill": "1",
            "applyBorder": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf1, f"{{{_NS_MAIN}}}alignment", {"vertical": "center"})
    # 2: _STYLE_BANNER
    xf2 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "2",
            "fillId": "3",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyFill": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf2, f"{{{_NS_MAIN}}}alignment", {"vertical": "center", "wrapText": "1"})
    # 3: _STYLE_TIP
    xf3 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "3",
            "fillId": "4",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyFill": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf3, f"{{{_NS_MAIN}}}alignment", {"vertical": "center", "wrapText": "1"})
    # 4: _STYLE_MONEY
    xf4 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "164",
            "fontId": "0",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyNumberFormat": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf4, f"{{{_NS_MAIN}}}alignment", {"horizontal": "right"})
    # 5: _STYLE_NOTE
    xf5 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "3",
            "fillId": "0",
            "borderId": "0",
            "xfId": "0",
            "applyFont": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf5, f"{{{_NS_MAIN}}}alignment", {"wrapText": "1"})
    # 6: _STYLE_EXAMPLE
    ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "0",
            "fontId": "0",
            "fillId": "0",
            "borderId": "1",
            "xfId": "0",
            "applyBorder": "1",
        },
    )
    # 7: _STYLE_EXAMPLE_MONEY
    xf7 = ET.SubElement(
        cell_xfs,
        f"{{{_NS_MAIN}}}xf",
        {
            "numFmtId": "164",
            "fontId": "0",
            "fillId": "0",
            "borderId": "1",
            "xfId": "0",
            "applyNumberFormat": "1",
            "applyBorder": "1",
            "applyAlignment": "1",
        },
    )
    ET.SubElement(xf7, f"{{{_NS_MAIN}}}alignment", {"horizontal": "right"})

    return _xml_bytes(ss)


def _build_worksheet_xml(
    rows: Sequence[Sequence[_Cell]],
    *,
    col_widths: Sequence[float],
    freeze_rows: int = 1,
    row_heights: dict[int, float] | None = None,
    merges: Sequence[str] = (),
    validations: Sequence[_DataValidation] = (),
    tab_selected: bool = False,
) -> bytes:
    """Build one OOXML worksheet with elements in strict ECMA-376 XSD order."""
    ET.register_namespace("", _NS_MAIN)
    ws = ET.Element(f"{{{_NS_MAIN}}}worksheet")

    # 1. sheetViews (frozen header pane)
    sheet_views = ET.SubElement(ws, f"{{{_NS_MAIN}}}sheetViews")
    view_attrs = {"workbookViewId": "0"}
    if tab_selected:
        view_attrs["tabSelected"] = "1"
    sv = ET.SubElement(sheet_views, f"{{{_NS_MAIN}}}sheetView", view_attrs)
    if freeze_rows > 0:
        ET.SubElement(
            sv,
            f"{{{_NS_MAIN}}}pane",
            {
                "ySplit": str(freeze_rows),
                "topLeftCell": f"A{freeze_rows + 1}",
                "activePane": "bottomLeft",
                "state": "frozen",
            },
        )

    # 2. cols
    if col_widths:
        cols = ET.SubElement(ws, f"{{{_NS_MAIN}}}cols")
        for idx, width in enumerate(col_widths, start=1):
            ET.SubElement(
                cols,
                f"{{{_NS_MAIN}}}col",
                {
                    "min": str(idx),
                    "max": str(idx),
                    "width": f"{width:.1f}",
                    "customWidth": "1",
                },
            )

    # 3. sheetData
    sheet_data = ET.SubElement(ws, f"{{{_NS_MAIN}}}sheetData")
    heights = row_heights or {}
    for row_idx, row in enumerate(rows, start=1):
        row_attrs: dict[str, str] = {"r": str(row_idx)}
        if row_idx in heights:
            row_attrs["ht"] = f"{heights[row_idx]:.1f}"
            row_attrs["customHeight"] = "1"
        row_el = ET.SubElement(sheet_data, f"{{{_NS_MAIN}}}row", row_attrs)
        for col_idx, cell in enumerate(row, start=1):
            if cell.value is None:
                continue
            ref = f"{_col_letters(col_idx)}{row_idx}"
            attrs: dict[str, str] = {"r": ref}
            if cell.style != _STYLE_BODY:
                attrs["s"] = str(cell.style)
            if isinstance(cell.value, Decimal):
                c_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                v_el = ET.SubElement(c_el, f"{{{_NS_MAIN}}}v")
                v_el.text = _format_decimal(cell.value)
            elif isinstance(cell.value, int) and not isinstance(cell.value, bool):
                c_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                v_el = ET.SubElement(c_el, f"{{{_NS_MAIN}}}v")
                v_el.text = str(cell.value)
            else:
                text = sanitize_cell_text(str(cell.value))
                attrs["t"] = "inlineStr"
                c_el = ET.SubElement(row_el, f"{{{_NS_MAIN}}}c", attrs)
                is_el = ET.SubElement(c_el, f"{{{_NS_MAIN}}}is")
                t_el = ET.SubElement(is_el, f"{{{_NS_MAIN}}}t")
                if text != text.strip():
                    t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                t_el.text = text

    # 4. mergeCells
    if merges:
        mc = ET.SubElement(ws, f"{{{_NS_MAIN}}}mergeCells", {"count": str(len(merges))})
        for ref in merges:
            ET.SubElement(mc, f"{{{_NS_MAIN}}}mergeCell", {"ref": ref})

    # 5. dataValidations (must follow mergeCells in ECMA-376)
    if validations:
        dvs = ET.SubElement(ws, f"{{{_NS_MAIN}}}dataValidations", {"count": str(len(validations))})
        for dv in validations:
            dv_el = ET.SubElement(
                dvs,
                f"{{{_NS_MAIN}}}dataValidation",
                {
                    "type": "list",
                    "allowBlank": "1",
                    "showInputMessage": "1",
                    "showErrorMessage": "1",
                    "errorStyle": "warning",
                    "promptTitle": dv.prompt_title,
                    "prompt": dv.prompt,
                    "sqref": dv.sqref,
                },
            )
            f1 = ET.SubElement(dv_el, f"{{{_NS_MAIN}}}formula1")
            f1.text = dv.formula1

    return _xml_bytes(ws)


def _content_types_xml(sheet_count: int) -> bytes:
    ET.register_namespace("", _NS_CONTENT_TYPES)
    root = ET.Element(f"{{{_NS_CONTENT_TYPES}}}Types")
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Default",
        {
            "Extension": "rels",
            "ContentType": "application/vnd.openxmlformats-package.relationships+xml",
        },
    )
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Default",
        {"Extension": "xml", "ContentType": "application/xml"},
    )
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Override",
        {
            "PartName": "/xl/workbook.xml",
            "ContentType": (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
            ),
        },
    )
    ET.SubElement(
        root,
        f"{{{_NS_CONTENT_TYPES}}}Override",
        {
            "PartName": "/xl/styles.xml",
            "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml",
        },
    )
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            root,
            f"{{{_NS_CONTENT_TYPES}}}Override",
            {
                "PartName": f"/xl/worksheets/sheet{idx}.xml",
                "ContentType": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
                ),
            },
        )
    return _xml_bytes(root)


def _root_rels_xml() -> bytes:
    ET.register_namespace("", _NS_RELS)
    root = ET.Element(f"{{{_NS_RELS}}}Relationships")
    ET.SubElement(
        root,
        f"{{{_NS_RELS}}}Relationship",
        {"Id": "rId1", "Type": _REL_OFFICE_DOC, "Target": "xl/workbook.xml"},
    )
    return _xml_bytes(root)


def _workbook_xml(sheet_names: Sequence[str]) -> bytes:
    ET.register_namespace("", _NS_MAIN)
    ET.register_namespace("r", _NS_DOC_RELS)
    wb = ET.Element(f"{{{_NS_MAIN}}}workbook")
    sheets_el = ET.SubElement(wb, f"{{{_NS_MAIN}}}sheets")
    for idx, name in enumerate(sheet_names, start=1):
        ET.SubElement(
            sheets_el,
            f"{{{_NS_MAIN}}}sheet",
            {"name": name, "sheetId": str(idx), f"{{{_NS_DOC_RELS}}}id": f"rId{idx}"},
        )
    return _xml_bytes(wb)


def _workbook_rels_xml(sheet_count: int) -> bytes:
    ET.register_namespace("", _NS_RELS)
    root = ET.Element(f"{{{_NS_RELS}}}Relationships")
    for idx in range(1, sheet_count + 1):
        ET.SubElement(
            root,
            f"{{{_NS_RELS}}}Relationship",
            {"Id": f"rId{idx}", "Type": _REL_WORKSHEET, "Target": f"worksheets/sheet{idx}.xml"},
        )
    ET.SubElement(
        root,
        f"{{{_NS_RELS}}}Relationship",
        {"Id": f"rId{sheet_count + 1}", "Type": _REL_STYLES, "Target": "styles.xml"},
    )
    return _xml_bytes(root)


def _vat_side_label(kind: CodeKind | None, lang: Language) -> str:
    if lang == "en":
        if kind is CodeKind.UTGAAENDE:
            return "Sales (In)"
        if kind is CodeKind.INNGAAENDE:
            return "Purchases (Out)"
        if kind is CodeKind.OMVENDT:
            return "Reverse charge (Out)"
        return "Both (In / Out)"
    if kind is CodeKind.UTGAAENDE:
        return "Salg (Inn)"
    if kind is CodeKind.INNGAAENDE:
        return "Kjøp (Ut)"
    if kind is CodeKind.OMVENDT:
        return "Omvendt avgiftsplikt (Ut)"
    return "Begge (Inn / Ut)"


async def build_cashflow_template_xlsx(
    db: AsyncSession,
    *,
    company: Company,
    lang: Language = "nb",
    today: date | None = None,
) -> bytes:
    """Build a company-tailored OOXML ``.xlsx`` import template for In and out."""
    on_date = today or date.today()
    (
        registered,
        _active_by_number,
        _acct_types,
        active_types,
        allowed_seeds,
    ) = await _company_active_catalogue(db, company=company, on_date=on_date)
    year = on_date.year
    is_en = lang == "en"

    # Put everyday (non-refund) categories first, then refunds/credit notes.
    ordered_types = sorted(
        active_types,
        key=lambda t: (
            1 if t.is_refund else 0,
            0 if t.direction is CashFlowDirection.UT else 1,
            t.account_number,
            t.code,
        ),
    )

    sheet1_name = "In and out" if is_en else "Inn og ut"
    sheet2_name = "Categories" if is_en else "Kategorier"
    sheet3_name = "VAT codes" if is_en else "MVA-koder"

    # Pick realistic example rows that exist in this company's active catalogue.
    by_code = {t.code: t for t in ordered_types}
    ex_out = (
        by_code.get("datakostnad")
        or by_code.get("annen_kostnad")
        or next((t for t in ordered_types if t.direction is CashFlowDirection.UT), None)
    )
    ex_in = (
        by_code.get("salg_hoy_sats" if registered else "salg_utenfor_loven")
        or by_code.get("salg_utenfor_loven")
        or by_code.get("annen_inntekt")
        or next((t for t in ordered_types if t.direction is CashFlowDirection.INN), None)
    )

    if is_en:
        banner = (
            "Myntos In and out import template. Do not rename, reorder, or delete the column "
            "headers in row 3, or the import may fail. Replace or delete the example rows below."
        )
        tip = (
            "Date: YYYY-MM-DD (or DD.MM.YYYY). Direction: In or Out. Amount: incl. VAT "
            "(positive number). Leave VAT amount blank to calculate automatically, or enter "
            "the exact VAT from the invoice (for mixed VAT, invoice rounding, or VAT-free "
            "deductions). Payment method: Bank, Credit card (2385), or Cash."
        )
        headers = [
            "Date",
            "Direction",
            "Category",
            "Description",
            "Amount incl. VAT",
            "VAT code",
            "VAT amount",
            "Counterparty",
            "Payment method",
        ]
    else:
        banner = (
            "Myntos importmal for Inn og ut. Ikke endre, flytt eller slett kolonneoverskriftene "
            "i rad 3, ellers kan importen feile. Slett eller skriv over eksempelradene under."
        )
        tip = (
            "Dato: ÅÅÅÅ-MM-DD (eller DD.MM.ÅÅÅÅ). Retning: Inn eller Ut. Beløp: inkl. mva "
            "(positivt tall). La MVA-beløp stå tomt for automatisk beregning, eller skriv inn "
            "faktisk mva fra fakturaen (ved delvis mva, øresavrunding eller avgiftsfrie fradrag). "
            "Betalt via: Bankkonto, Kredittkort (2385) eller Kontant."
        )
        headers = [
            "Dato",
            "Retning",
            "Kategori",
            "Beskrivelse",
            "Beløp inkl. mva",
            "MVA-kode",
            "MVA-beløp",
            "Motpart",
            "Betalt via",
        ]

    sheet1_rows: list[list[_Cell]] = [
        [_Cell(banner, _STYLE_BANNER)] + [_Cell("", _STYLE_BANNER)] * 8,
        [_Cell(tip, _STYLE_TIP)] + [_Cell("", _STYLE_TIP)] * 8,
        [_Cell(h, _STYLE_HEADER) for h in headers],
    ]

    if ex_out is not None:
        out_vat = vatstatus.default_tax_code(ex_out.default_tax_code, registered)
        sheet1_rows.append(
            [
                _Cell(f"{year}-01-15", _STYLE_EXAMPLE),
                _Cell("Out" if is_en else "Ut", _STYLE_EXAMPLE),
                _Cell(category_label_for_language(ex_out, lang), _STYLE_EXAMPLE),
                _Cell(
                    "Monthly software subscription" if is_en else "Månedlig programvareabonnement",
                    _STYLE_EXAMPLE,
                ),
                _Cell(Decimal("1250.00"), _STYLE_EXAMPLE_MONEY),
                _Cell(out_vat, _STYLE_EXAMPLE),
                _Cell(None, _STYLE_EXAMPLE_MONEY),
                _Cell("Skyhost AS", _STYLE_EXAMPLE),
                _Cell("Bank" if is_en else "Bankkonto", _STYLE_EXAMPLE),
            ]
        )
    if ex_in is not None:
        in_vat = vatstatus.default_tax_code(ex_in.default_tax_code, registered)
        sheet1_rows.append(
            [
                _Cell(f"{year}-01-20", _STYLE_EXAMPLE),
                _Cell("In" if is_en else "Inn", _STYLE_EXAMPLE),
                _Cell(category_label_for_language(ex_in, lang), _STYLE_EXAMPLE),
                _Cell(
                    "Consulting services January" if is_en else "Konsulenttjenester januar",
                    _STYLE_EXAMPLE,
                ),
                _Cell(Decimal("12500.00"), _STYLE_EXAMPLE_MONEY),
                _Cell(in_vat, _STYLE_EXAMPLE),
                _Cell(None, _STYLE_EXAMPLE_MONEY),
                _Cell("Example Customer AS" if is_en else "Eksempel Kunde AS", _STYLE_EXAMPLE),
                _Cell("Bank" if is_en else "Bankkonto", _STYLE_EXAMPLE),
            ]
        )

    # Sheet 2: active company categories
    cat_headers = (
        ["Direction", "Category", "Code", "Account", "Default VAT", "Notes"]
        if is_en
        else ["Retning", "Kategori", "Kode", "Konto", "Standard MVA", "Forklaring"]
    )
    sheet2_rows: list[list[_Cell]] = [[_Cell(h, _STYLE_HEADER) for h in cat_headers]]
    for entry in ordered_types:
        dir_label = (
            ("In" if entry.direction is CashFlowDirection.INN else "Out")
            if is_en
            else ("Inn" if entry.direction is CashFlowDirection.INN else "Ut")
        )
        default_vat = vatstatus.default_tax_code(entry.default_tax_code, registered)
        sheet2_rows.append(
            [
                _Cell(dir_label),
                _Cell(category_label_for_language(entry, lang)),
                _Cell(entry.code),
                _Cell(entry.account_number),
                _Cell(default_vat),
                _Cell(entry.note, _STYLE_NOTE),
            ]
        )

    # Sheet 3: allowed VAT codes
    vat_headers = (
        ["VAT code", "Rate (%)", "Applies to", "Description"]
        if is_en
        else ["MVA-kode", "Sats (%)", "Gjelder", "Beskrivelse"]
    )
    sheet3_rows: list[list[_Cell]] = [[_Cell(h, _STYLE_HEADER) for h in vat_headers]]
    for seed in allowed_seeds:
        rate_pct = (seed.rate * Decimal("100")).quantize(Decimal("0.01"))
        desc = _EN_TAX_DESCRIPTIONS.get(seed.code, seed.description) if is_en else seed.description
        sheet3_rows.append(
            [
                _Cell(seed.code),
                _Cell(rate_pct, _STYLE_MONEY),
                _Cell(_vat_side_label(kind_of(seed.code), lang)),
                _Cell(desc, _STYLE_NOTE),
            ]
        )

    # Dropdown validations for rows 4..503 on Sheet 1
    validations: list[_DataValidation] = [
        _DataValidation(
            sqref=f"B4:B{_DATA_VALIDATION_LAST_ROW}",
            formula1='"In,Out"' if is_en else '"Inn,Ut"',
            prompt_title="Direction" if is_en else "Retning",
            prompt="Choose In or Out." if is_en else "Velg Inn eller Ut.",
        ),
        _DataValidation(
            sqref=f"I4:I{_DATA_VALIDATION_LAST_ROW}",
            formula1='"Bank,Credit card,Cash"' if is_en else '"Bankkonto,Kredittkort,Kontant"',
            prompt_title="Payment method" if is_en else "Betalt via",
            prompt=(
                "Choose Bank, Credit card, or Cash."
                if is_en
                else "Velg Bankkonto, Kredittkort eller Kontant."
            ),
        ),
    ]
    if len(sheet2_rows) > 1:
        validations.append(
            _DataValidation(
                sqref=f"C4:C{_DATA_VALIDATION_LAST_ROW}",
                formula1=f"'{sheet2_name}'!$B$2:$B${len(sheet2_rows)}",
                prompt_title="Category" if is_en else "Kategori",
                prompt=(
                    "Pick a category from the list (or enter a 4-digit account number)."
                    if is_en
                    else "Velg en kategori fra listen (eller skriv et 4-sifret kontonummer)."
                ),
            )
        )
    if len(sheet3_rows) > 1:
        validations.append(
            _DataValidation(
                sqref=f"F4:F{_DATA_VALIDATION_LAST_ROW}",
                formula1=f"'{sheet3_name}'!$A$2:$A${len(sheet3_rows)}",
                prompt_title="VAT code" if is_en else "MVA-kode",
                prompt=(
                    "Pick a VAT code or leave blank for the category default."
                    if is_en
                    else "Velg mva-kode eller la feltet stå tomt for standard."
                ),
            )
        )

    sheet1_xml = _build_worksheet_xml(
        sheet1_rows,
        col_widths=(14.0, 12.0, 34.0, 38.0, 18.0, 12.0, 16.0, 26.0, 16.0),
        freeze_rows=3,
        row_heights={1: 28.0, 2: 36.0, 3: 24.0},
        merges=("A1:I1", "A2:I2"),
        validations=validations,
        tab_selected=True,
    )
    sheet2_xml = _build_worksheet_xml(
        sheet2_rows,
        col_widths=(12.0, 38.0, 28.0, 10.0, 14.0, 56.0),
        freeze_rows=1,
        row_heights={1: 24.0},
    )
    sheet3_xml = _build_worksheet_xml(
        sheet3_rows,
        col_widths=(12.0, 12.0, 24.0, 52.0),
        freeze_rows=1,
        row_heights={1: 24.0},
    )

    buf = io.BytesIO()
    ts = _zip_datetime(utc_now())

    def _write_member(zf: zipfile.ZipFile, name: str, data: bytes) -> None:
        info = zipfile.ZipInfo(name, date_time=ts)
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, data)

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        _write_member(zf, "[Content_Types].xml", _content_types_xml(3))
        _write_member(zf, "_rels/.rels", _root_rels_xml())
        _write_member(zf, "xl/workbook.xml", _workbook_xml((sheet1_name, sheet2_name, sheet3_name)))
        _write_member(zf, "xl/_rels/workbook.xml.rels", _workbook_rels_xml(3))
        _write_member(zf, "xl/styles.xml", _styles_xml())
        _write_member(zf, "xl/worksheets/sheet1.xml", sheet1_xml)
        _write_member(zf, "xl/worksheets/sheet2.xml", sheet2_xml)
        _write_member(zf, "xl/worksheets/sheet3.xml", sheet3_xml)

    return buf.getvalue()


# --- 2. Unified In-and-out Spreadsheet Parser & Importer ------------------------


@dataclass(frozen=True)
class CashFlowImportRowInput:
    """One reviewed/edited payment row submitted as structured JSON."""

    row_number: int
    occurred_on: date | None = None
    direction: CashFlowDirection | None = None
    type_code: str | None = None
    account_number: str | None = None
    tax_code: str | None = None
    description: str = ""
    party_name: str | None = None
    orgnr: str | None = None
    payment_method: PaymentMethod = PaymentMethod.BANK
    gross_amount: Decimal | None = None
    explicit_vat_amount: Decimal | None = None


@dataclass(frozen=True)
class CashFlowImportRowOutcome:
    row_number: int
    occurred_on: date | None
    direction: CashFlowDirection | None
    type_code: str | None
    type_label: str | None
    account_number: str | None
    tax_code: str | None
    description: str
    party_name: str | None
    party_action: str  # "existing" | "will_create" | "created" | "none" | "error"
    payment_method: PaymentMethod
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    requires_bilag: bool
    possible_duplicate: bool
    status: str  # "preview" | "booked" | "error"
    message: str
    explicit_vat_amount: Decimal | None = None
    vat_free_amount: Decimal = ZERO
    high_vat_warning: bool = False
    reverse_charge: bool = False
    reverse_charge_deductible: bool = False
    voucher_id: int | None = None
    voucher_no: str | None = None


@dataclass(frozen=True)
class CashFlowImportResult:
    dry_run: bool
    total_rows: int
    valid_count: int
    booked_count: int
    error_count: int
    duplicate_warning_count: int
    missing_bilag_count: int
    total_in: Decimal
    total_out: Decimal
    net: Decimal
    total_vat: Decimal
    rows: tuple[CashFlowImportRowOutcome, ...]
    total_credit_card: Decimal = ZERO
    high_vat_warning_count: int = 0
    total_reverse_charge_vat: Decimal = ZERO
    reverse_charge_count: int = 0


def _extract_rows_with_numbers(raw: bytes) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Parse ``.xlsx`` or ``.csv`` into headers and ``(excel_row_no, row_dict)`` pairs."""
    matrix: list[list[str]]
    if is_xlsx(raw):
        try:
            sheets = read_xlsx(raw)
        except InvalidSaftFileError as err:
            raise InvalidCashFlowImportError(str(err)) from err
        if not sheets:
            raise InvalidCashFlowImportError("Excel-filen inneholder ingen ark")

        def _sheet_rank(name: str) -> tuple[int, int]:
            low = name.strip().lower()
            if any(kw in low for kw in _PREFERRED_SHEET_KEYWORDS):
                return (0, 0)
            if low in _REFERENCE_SHEET_NAMES:
                return (2, 0)
            return (1, 0)

        chosen = min(sheets, key=lambda s: _sheet_rank(s.name))
        matrix = [list(row) for row in chosen.rows]
    else:
        if b"\x00" in raw:
            raise InvalidCashFlowImportError(
                "Filen inneholder ugyldige binærtegn (NUL) og kan ikke leses som CSV"
            )
        text = decode_csv_bytes(raw)
        if "\x00" in text:
            raise InvalidCashFlowImportError(
                "Filen inneholder ugyldige binærtegn (NUL) og kan ikke leses som CSV"
            )
        delimiter = detect_csv_delimiter(text)
        try:
            matrix = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        except csv.Error as err:
            raise InvalidCashFlowImportError(f"Ugyldig CSV-fil: {err}") from err

    if not matrix or not any(any(cell.strip() for cell in row) for row in matrix):
        raise InvalidCashFlowImportError("Filen er tom")

    # Locate the header row within the first 15 rows by matching expected column names.
    header_idx: int | None = None
    best_hits = 0
    for idx, row in enumerate(matrix[:15]):
        norm = {normalize_header(cell) for cell in row if cell.strip()}
        hits = len(norm & _EXPECTED_HEADERS)
        if hits > best_hits:
            best_hits = hits
            header_idx = idx
    if header_idx is None or best_hits < 2:
        raise InvalidCashFlowImportError(
            "Fant ikke kolonneoverskriftene (Dato, Retning, Kategori, Beløp inkl. mva). "
            "Bruk importmalen uten å endre kolonneoverskriftene i rad 3."
        )

    headers = [normalize_header(cell) for cell in matrix[header_idx]]
    parsed_rows: list[tuple[int, dict[str, str]]] = []
    for row_idx in range(header_idx + 1, len(matrix)):
        raw_row = matrix[row_idx]
        if not any(cell.strip() for cell in raw_row):
            continue
        row_dict: dict[str, str] = {}
        for col_idx, key in enumerate(headers):
            if not key:
                continue
            val = raw_row[col_idx].strip() if col_idx < len(raw_row) else ""
            if key not in row_dict or not row_dict[key]:
                row_dict[key] = val
        if any(row_dict.values()):
            parsed_rows.append((row_idx + 1, row_dict))

    return [h for h in headers if h], parsed_rows


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val is not None and val.strip():
            return val.strip()
    return ""


def _parse_direction(raw: str) -> tuple[CashFlowDirection | None, str | None]:
    cleaned = raw.strip()
    if not cleaned:
        return None, None
    key = _fold(cleaned)
    if key in _INN_TOKENS:
        return CashFlowDirection.INN, None
    if key in _UT_TOKENS:
        return CashFlowDirection.UT, None
    return None, f"ugyldig retning {cleaned!r} (bruk Inn eller Ut)"


def _parse_payment_method(raw: str) -> tuple[PaymentMethod, str | None]:
    cleaned = raw.strip()
    if not cleaned:
        return PaymentMethod.BANK, None
    key = _fold(cleaned)
    if key in _CASH_METHOD_TOKENS:
        return PaymentMethod.KONTANT, None
    if key in _CREDIT_CARD_METHOD_TOKENS:
        return PaymentMethod.KREDITTKORT, None
    if key in _BANK_METHOD_TOKENS:
        return PaymentMethod.BANK, None
    return (
        PaymentMethod.BANK,
        f"ugyldig betalingsmåte {cleaned!r} (bruk Bankkonto, Kredittkort eller Kontant)",
    )


def _parse_money(raw: str) -> Decimal | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    cleaned = re.sub(r"\b(?:NOK|kr\.?)\b", "", cleaned, flags=re.IGNORECASE).strip()
    parsed = parse_amount(cleaned)
    if parsed is None or not parsed.is_finite():
        return None
    if abs(parsed) > _MAX_AMOUNT:
        return None
    exp = parsed.normalize().as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        return None
    return quantize_money(parsed)


def _resolve_category(
    raw_category: str,
    raw_account: str,
    *,
    direction: CashFlowDirection | None,
    registered: bool,
    active_types: Sequence[CashFlowType],
    all_segment_types: Sequence[CashFlowType],
    active_account_types: dict[str, AccountType],
    segments: frozenset[str],
) -> tuple[CashFlowType | None, str | None, str | None]:
    """Resolve ``(entry_type, account_override, error_message)`` for one row."""
    by_code = {t.code: t for t in active_types}
    all_by_code = {t.code: t for t in all_segment_types}

    def _check_entry(entry: CashFlowType) -> tuple[CashFlowType | None, str | None]:
        if entry.segment is not None and entry.segment not in segments:
            return None, f"kategorien «{entry.label}» krever tillegget «{entry.segment}»"
        if not registered and entry.code in vatstatus.REGISTERED_ONLY_TYPES:
            return (
                None,
                f"selskapet er ikke mva-registrert på denne datoen, så «{entry.label}» kan ikke "
                "brukes. Velg «Salg uten mva» i stedet.",
            )
        if entry.code not in by_code:
            return (
                None,
                f"kontoen for kategorien «{entry.label}» ({entry.account_number}) er deaktivert",
            )
        if direction is not None and entry.direction is not direction:
            expected = "Inn" if entry.direction is CashFlowDirection.INN else "Ut"
            got = "Inn" if direction is CashFlowDirection.INN else "Ut"
            return (
                None,
                f"kategorien «{entry.label}» gjelder «{expected}», "
                f"men retningen på raden er «{got}»",
            )
        return entry, None

    def _match_text(text: str) -> tuple[CashFlowType | None, str | None, str | None]:
        cleaned = text.strip()
        if not cleaned:
            return None, None, None
        folded = _fold(cleaned)
        without_parens = _fold(_TRAILING_ACCOUNT_PARENS_RE.sub("", cleaned))

        # 1. Exact category code
        if folded in CASH_FLOW_TYPES:
            entry, err = _check_entry(CASH_FLOW_TYPES[folded])
            return entry, None, err

        # 2. Exact Norwegian or English label (with or without trailing "(6810)")
        for candidate in (folded, without_parens):
            for entry in all_segment_types:
                if (
                    _fold(entry.label) == candidate
                    or _fold(category_label_for_language(entry, "en")) == candidate
                ):
                    checked, err = _check_entry(entry)
                    return checked, None, err

        # 3. Plain-language shorthand aliases (respecting VAT registration for "salg")
        alias_code = _CATEGORY_ALIASES.get(without_parens) or _CATEGORY_ALIASES.get(folded)
        if alias_code is not None:
            if alias_code == "salg_hoy_sats" and not registered:
                alias_code = "salg_utenfor_loven"
            alias_entry = all_by_code.get(alias_code) or CASH_FLOW_TYPES.get(alias_code)
            if alias_entry is not None:
                checked, err = _check_entry(alias_entry)
                return checked, None, err

        # 4. 4-digit NS 4102 account number (disambiguated by direction when shared)
        acct_match = _FOUR_DIGIT_ACCOUNT_RE.match(cleaned)
        if acct_match is not None:
            acct_no = acct_match.group(1)
            matching_types = [
                t for t in active_types if t.account_number == acct_no and not t.is_refund
            ]
            if direction is not None:
                dir_matches = [t for t in matching_types if t.direction is direction]
                if dir_matches:
                    return dir_matches[0], None, None
            if len(matching_types) == 1:
                checked, err = _check_entry(matching_types[0])
                return checked, None, err
            if len(matching_types) > 1:
                return (
                    None,
                    None,
                    f"konto {acct_no} kan gjelde både Inn og Ut; oppgi retning på raden",
                )
            # Custom or secondary active account of a compatible AccountType
            acct_type = active_account_types.get(acct_no)
            if acct_type is not None and acct_no not in kontoplan.LOCKED_ACCOUNTS:
                fallback_code: str | None = None
                if acct_type is AccountType.KOSTNAD and direction in (None, CashFlowDirection.UT):
                    fallback_code = "annen_kostnad"
                elif acct_type is AccountType.INNTEKT and direction in (
                    None,
                    CashFlowDirection.INN,
                ):
                    fallback_code = "annen_inntekt"
                if fallback_code is not None and fallback_code in by_code:
                    return by_code[fallback_code], acct_no, None
            return None, None, f"konto {acct_no} kan ikke brukes direkte i Inn og ut"

        return None, None, f"ukjent kategori {cleaned!r} (velg en kategori fra arket «Kategorier»)"

    entry_type: CashFlowType | None = None
    acct_override: str | None = None
    if raw_category:
        entry_type, acct_override, err = _match_text(raw_category)
        if err is not None:
            return None, None, err
    elif raw_account:
        entry_type, acct_override, err = _match_text(raw_account)
        if err is not None:
            return None, None, err
    else:
        return None, None, "kategori mangler"

    assert entry_type is not None  # noqa: S101 - checked above

    # Optional explicit Account column override when Category was also given.
    if raw_category and raw_account:
        acct_match = _FOUR_DIGIT_ACCOUNT_RE.match(raw_account)
        if acct_match is None:
            return None, None, f"ugyldig kontonummer {raw_account!r}"
        chosen_acct = acct_match.group(1)
        if chosen_acct != entry_type.account_number:
            if chosen_acct in kontoplan.LOCKED_ACCOUNTS:
                return None, None, f"konto {chosen_acct} er reservert av Myntos"
            chosen_type = active_account_types.get(chosen_acct)
            base_type = active_account_types.get(entry_type.account_number)
            if chosen_type is None:
                return None, None, f"konto {chosen_acct} finnes ikke eller er deaktivert"
            if base_type is not None and chosen_type is not base_type:
                return (
                    None,
                    None,
                    f"konto {chosen_acct} har en annen kontotype enn "
                    f"kategorien «{entry_type.label}»",
                )
            acct_override = chosen_acct

    return entry_type, acct_override, None


def _resolve_tax_code(
    raw_vat: str,
    *,
    company: Company,
    occurred_on: date,
    entry_type: CashFlowType,
) -> tuple[str | None, str | None]:
    """Resolve and validate a row's SAF-T VAT code against company status and trade side."""
    registered = vatstatus.registered_on(company, occurred_on)
    allowed = vatstatus.allowed_tax_codes_on(company, occurred_on)

    cleaned = raw_vat.strip()
    if not cleaned:
        default_code = vatstatus.default_tax_code(entry_type.default_tax_code, registered)
        return default_code, None

    folded = _fold(cleaned)
    code: str | None = None

    if folded in {"0", "0%", "0,0%", "0.0%", "ingen", "uten", "none", "no vat", "fri", "unntatt"}:
        code = NO_VAT_CODE
    elif cleaned.endswith("%") or folded in {"25", "15", "12"}:
        # Map plain percentage rates onto the right side of the trade (books_as).
        pct = folded.rstrip("%").replace(",", ".").strip()
        if pct in {"25", "25.0", "25.00"}:
            code = "3" if entry_type.books_as is CashFlowDirection.INN else "1"
        elif pct in {"15", "15.0", "15.00"}:
            code = "31" if entry_type.books_as is CashFlowDirection.INN else "11"
        elif pct in {"12", "12.0", "12.00"}:
            code = "33" if entry_type.books_as is CashFlowDirection.INN else "13"
        elif pct in {"0", "0.0", "0.00"}:
            code = NO_VAT_CODE
    else:
        lead = _LEADING_CODE_RE.match(cleaned)
        if lead is not None and lead.group(1) in TAX_CODES_BY_CODE:
            code = lead.group(1)

    if code is None or code not in TAX_CODES_BY_CODE:
        return None, f"ugyldig mva-kode {cleaned!r} (se arket «MVA-koder»)"

    if allowed is not None and code not in allowed:
        return (
            None,
            f"mva-kode {code} kan ikke brukes når selskapet ikke er mva-registrert på denne datoen "
            "(bruk kode 0)",
        )

    code_kind = kind_of(code)
    if code_kind is not None:
        if entry_type.books_as is CashFlowDirection.INN and code_kind is not CodeKind.UTGAAENDE:
            return (
                None,
                f"mva-kode {code} gjelder kjøp, ikke salg (bruk f.eks. 3, 31, 33, 6 eller 0)",
            )
        if entry_type.books_as is CashFlowDirection.UT and code_kind is CodeKind.UTGAAENDE:
            return (
                None,
                f"mva-kode {code} gjelder salg, ikke kjøp (bruk f.eks. 1, 11, 13 eller 0)",
            )

    return code, None


async def _check_date_postable(db: AsyncSession, company: Company, on: date) -> str | None:
    """Read-only date guard mirroring ``record_cash_flow`` for accurate previews."""
    wound_up = company.wound_up_on
    if wound_up is not None and (on.year > wound_up.year or on > wound_up):
        return (
            f"selskapet er oppløst, og regnskapet sluttet {wound_up:%d.%m.%Y}; "
            "det går ikke an å føre etter det"
        )
    existing = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
    )
    if existing is not None:
        if existing.closed_at is not None:
            return f"regnskapsåret {on.year} er avsluttet"
    else:
        earliest = await db.scalar(
            select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
        )
        if earliest is not None and on.year < int(earliest):
            return (
                f"selskapets første regnskapsår i Myntos er {int(earliest)}; "
                f"det går ikke an å føre på {on.year}"
            )
    if await period_locks.is_period_locked(db, company=company, year=on.year, month=on.month):
        return (
            f"perioden {on.year:04d}-{on.month:02d} er låst. Lås den opp under Periodelås "
            "før du bokfører i denne måneden"
        )
    return None


async def _existing_cashflow_signatures(
    db: AsyncSession,
    *,
    company: Company,
    dates: set[date],
) -> set[tuple[date, CashFlowDirection, Decimal, str]]:
    """Return ``(date, direction, gross_amount, lowered_desc)`` for existing standing vouchers."""
    if not dates:
        return set()
    min_date, max_date = min(dates), max(dates)
    reversed_ids = set(
        await db.scalars(
            select(Transaction.reverses_transaction_pk)
            .join(Journal, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.is_not(None),
            )
        )
    )
    txs = list(
        await db.scalars(
            select(Transaction)
            .join(Journal, Transaction.journal_id == Journal.id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date >= min_date,
                Transaction.transaction_date <= max_date,
                Transaction.reverses_transaction_pk.is_(None),
            )
            .options(selectinload(Transaction.lines))
        )
    )
    bank_accounts = set(
        await db.scalars(
            select(Account.id).where(
                Account.company_id == company.id,
                Account.is_bank_account.is_(True) | Account.account_number.in_(("1900", "1920")),
            )
        )
    )
    card_account_ids = set(
        await db.scalars(
            select(Account.id).where(
                Account.company_id == company.id,
                Account.account_number == CREDIT_CARD_ACCOUNT,
            )
        )
    )
    sigs: set[tuple[date, CashFlowDirection, Decimal, str]] = set()
    for tx in txs:
        if tx.id in reversed_ids:
            continue
        cash_delta = ZERO
        has_cash_line = False
        for line in tx.lines:
            if line.account_id in bank_accounts:
                has_cash_line = True
                cash_delta += line.debit - line.credit
        if not has_cash_line and card_account_ids:
            for line in tx.lines:
                if line.account_id in card_account_ids:
                    has_cash_line = True
                    cash_delta += line.debit - line.credit
        if not has_cash_line or cash_delta == ZERO:
            continue
        direction = CashFlowDirection.INN if cash_delta > ZERO else CashFlowDirection.UT
        sigs.add(
            (
                tx.transaction_date,
                direction,
                quantize_money(abs(cash_delta)),
                _name_key(tx.description),
            )
        )
    return sigs


@dataclass(frozen=True)
class _RowCandidate:
    """Common pre-validation shape shared by spreadsheet rows and JSON review rows."""

    row_number: int
    occurred_on: date | None
    date_error: str | None
    direction: CashFlowDirection | None
    direction_error: str | None
    payment_method: PaymentMethod
    method_error: str | None
    raw_category: str
    raw_account: str
    raw_desc: str
    gross_input: Decimal | None
    net_input: Decimal | None
    amount_error: str | None
    raw_vat: str
    explicit_vat_input: Decimal | None
    explicit_vat_error: str | None
    raw_party: str
    raw_orgnr: str


def _candidate_from_spreadsheet_row(row_no: int, row: dict[str, str]) -> _RowCandidate:
    raw_date = _pick(
        row,
        "dato",
        "date",
        "betalingsdato",
        "bilagsdato",
        "transaksjonsdato",
        "payment_date",
        "occurred_on",
    )
    raw_direction = _pick(row, "retning", "direction", "inn_ut", "inn_eller_ut", "in_out")
    raw_category = _pick(
        row,
        "kategori",
        "category",
        "hva_gjaldt_det",
        "typekode",
        "type_code",
        "utgiftstype",
        "inntektstype",
        "type",
    )
    raw_account = _pick(
        row, "konto", "kontonr", "kontonummer", "account", "account_number", "account_no"
    )
    raw_desc = _pick(row, "beskrivelse", "description", "tekst", "forklaring", "notat", "memo")
    raw_gross = _pick(
        row,
        "belop_inkl_mva",
        "amount_incl_vat",
        "belop",
        "amount",
        "sum",
        "total",
        "brutto",
        "gross",
        "gross_amount",
    )
    raw_net = _pick(row, "belop_eks_mva", "netto", "net", "net_amount")
    raw_vat = _pick(row, "mva_kode", "vat_code", "mva", "vat", "mva_sats", "tax_code")
    raw_vat_amount = _pick(
        row,
        "mva_belop",
        "mva_belop_valgfritt",
        "vat_amount",
        "vat_amount_optional",
        "mva_kr",
        "vat_kr",
        "mva_sum",
        "vat_sum",
        "merverdiavgift",
    )
    raw_party = _pick(
        row,
        "motpart",
        "counterparty",
        "kunde_leverandor",
        "kunde",
        "leverandor",
        "customer",
        "supplier",
        "vendor",
        "party",
    )
    raw_orgnr = _pick(row, "orgnr", "org_nr", "organisasjonsnummer")
    raw_method = _pick(row, "betalt_via", "payment_method", "betalingsmate", "konto_kasse")

    occurred_on = parse_date(raw_date)
    date_error: str | None = None
    if occurred_on is None:
        date_error = (
            "dato mangler"
            if not raw_date
            else f"ugyldig dato {raw_date!r} (bruk ÅÅÅÅ-MM-DD eller DD.MM.ÅÅÅÅ)"
        )

    direction, dir_err = _parse_direction(raw_direction)
    payment_method, method_err = _parse_payment_method(raw_method)

    gross_input: Decimal | None = None
    net_input: Decimal | None = None
    amount_error: str | None = None
    if raw_gross:
        parsed_gross = _parse_money(raw_gross)
        if parsed_gross is None or parsed_gross == ZERO:
            amount_error = (
                f"ugyldig beløp {raw_gross!r} (må være et tall over 0 med høyst to desimaler)"
            )
        elif parsed_gross < ZERO:
            if direction is CashFlowDirection.INN:
                amount_error = (
                    "negativt beløp kan ikke kombineres med retning «Inn» "
                    "(skriv positivt beløp og velg riktig kategori)"
                )
            else:
                direction = CashFlowDirection.UT
                gross_input = abs(parsed_gross)
        else:
            gross_input = parsed_gross
    elif raw_net:
        parsed_net = _parse_money(raw_net)
        if parsed_net is None or parsed_net == ZERO:
            amount_error = f"ugyldig nettobeløp {raw_net!r}"
        elif parsed_net < ZERO:
            if direction is CashFlowDirection.INN:
                amount_error = "negativt beløp kan ikke kombineres med retning «Inn»"
            else:
                direction = CashFlowDirection.UT
                net_input = abs(parsed_net)
        else:
            net_input = parsed_net
    else:
        amount_error = "beløp mangler"

    explicit_vat_input: Decimal | None = None
    explicit_vat_error: str | None = None
    if raw_vat_amount:
        parsed_vat_amt = _parse_money(raw_vat_amount)
        if parsed_vat_amt is None or parsed_vat_amt < ZERO:
            explicit_vat_error = (
                f"ugyldig mva-beløp {raw_vat_amount!r} "
                "(må være et tall på 0 eller mer med høyst to desimaler)"
            )
        else:
            explicit_vat_input = parsed_vat_amt

    return _RowCandidate(
        row_number=row_no,
        occurred_on=occurred_on,
        date_error=date_error,
        direction=direction,
        direction_error=dir_err,
        payment_method=payment_method,
        method_error=method_err,
        raw_category=raw_category,
        raw_account=raw_account,
        raw_desc=raw_desc,
        gross_input=gross_input,
        net_input=net_input,
        amount_error=amount_error,
        raw_vat=raw_vat,
        explicit_vat_input=explicit_vat_input,
        explicit_vat_error=explicit_vat_error,
        raw_party=raw_party,
        raw_orgnr=raw_orgnr,
    )


def _candidate_from_input(item: CashFlowImportRowInput) -> _RowCandidate:
    date_error = "dato mangler" if item.occurred_on is None else None
    gross_input: Decimal | None = None
    amount_error: str | None = None
    if item.gross_amount is None:
        amount_error = "beløp mangler"
    else:
        exp = item.gross_amount.normalize().as_tuple().exponent
        if (
            not item.gross_amount.is_finite()
            or item.gross_amount <= ZERO
            or item.gross_amount > _MAX_AMOUNT
            or (isinstance(exp, int) and exp < -2)
        ):
            amount_error = (
                f"ugyldig beløp {item.gross_amount!r} "
                "(må være et tall over 0 med høyst to desimaler)"
            )
        else:
            gross_input = quantize_money(item.gross_amount)

    explicit_vat_input: Decimal | None = None
    explicit_vat_error: str | None = None
    if item.explicit_vat_amount is not None:
        vexp = item.explicit_vat_amount.normalize().as_tuple().exponent
        if (
            not item.explicit_vat_amount.is_finite()
            or item.explicit_vat_amount < ZERO
            or item.explicit_vat_amount > _MAX_AMOUNT
            or (isinstance(vexp, int) and vexp < -2)
        ):
            explicit_vat_error = (
                f"ugyldig mva-beløp {item.explicit_vat_amount!r} "
                "(må være et tall på 0 eller mer med høyst to desimaler)"
            )
        else:
            explicit_vat_input = quantize_money(item.explicit_vat_amount)

    return _RowCandidate(
        row_number=item.row_number,
        occurred_on=item.occurred_on,
        date_error=date_error,
        direction=item.direction,
        direction_error=None,
        payment_method=item.payment_method,
        method_error=None,
        raw_category=(item.type_code or "").strip(),
        raw_account=(item.account_number or "").strip(),
        raw_desc=(item.description or "").strip(),
        gross_input=gross_input,
        net_input=None,
        amount_error=amount_error,
        raw_vat=(item.tax_code or "").strip(),
        explicit_vat_input=explicit_vat_input,
        explicit_vat_error=explicit_vat_error,
        raw_party=(item.party_name or "").strip(),
        raw_orgnr=(item.orgnr or "").strip(),
    )


async def _evaluate_and_book_candidates(
    db: AsyncSession,
    *,
    company: Company,
    candidates: Sequence[_RowCandidate],
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> CashFlowImportResult:
    if not candidates:
        raise InvalidCashFlowImportError(
            "Filen inneholder ingen betalingsrader under kolonneoverskriftene"
        )
    if len(candidates) > MAX_IMPORT_ROWS:
        raise InvalidCashFlowImportError(
            f"Filen har {len(candidates)} rader, som er over grensen på {MAX_IMPORT_ROWS} rader "
            "per opplasting. Del filen opp og last inn i flere omganger."
        )

    on_today = today or date.today()
    segments = landbruk.segments_for(company)
    all_segment_types = list(types_for(segments=segments))
    (
        _reg_today,
        active_by_num,
        active_acct_types,
        _active_types_today,
        _allowed_today,
    ) = await _company_active_catalogue(db, company=company, on_date=on_today)
    active_types_all_dates = [t for t in all_segment_types if t.account_number in active_acct_types]

    # Load existing parties scoped strictly to this company.
    parties = list(await db.scalars(select(Party).where(Party.company_id == company.id)))
    party_by_orgnr: dict[str, Party] = {p.orgnr: p for p in parties if p.orgnr}
    party_by_name: dict[str, Party] = {_name_key(p.name): p for p in parties}

    # Pre-scan valid dates to check existing vouchers in one query.
    parsed_dates: set[date] = {c.occurred_on for c in candidates if c.occurred_on is not None}
    existing_sigs = await _existing_cashflow_signatures(db, company=company, dates=parsed_dates)

    outcomes: list[CashFlowImportRowOutcome] = []
    valid_count = 0
    booked_count = 0
    error_count = 0
    duplicate_warning_count = 0
    high_vat_warning_count = 0
    missing_bilag_count = 0
    total_in = ZERO
    total_out = ZERO
    total_vat = ZERO
    total_reverse_charge_vat = ZERO
    reverse_charge_count = 0
    total_credit_card = ZERO

    for cand in candidates:
        row_no = cand.row_number
        clean_desc = _XML_ILLEGAL_CTRL_RE.sub("", cand.raw_desc).strip()
        clean_party = _XML_ILLEGAL_CTRL_RE.sub("", cand.raw_party).strip()

        # Best-effort category resolution even on rows with date/amount errors so
        # the interactive browser preview keeps every valid field pre-filled.
        probe_date = cand.occurred_on or on_today
        registered_on_probe = vatstatus.registered_on(company, probe_date)
        active_for_probe = [
            t
            for t in active_types_all_dates
            if registered_on_probe or t.code not in vatstatus.REGISTERED_ONLY_TYPES
        ]
        best_entry, best_acct_override, cat_err = _resolve_category(
            cand.raw_category,
            cand.raw_account,
            direction=cand.direction,
            registered=registered_on_probe,
            active_types=active_for_probe,
            all_segment_types=all_segment_types,
            active_account_types=active_acct_types,
            segments=segments,
        )

        def _err(
            msg: str,
            *,
            rn: int = row_no,
            occ: date | None = cand.occurred_on,
            direction_val: CashFlowDirection | None = cand.direction,
            entry: CashFlowType | None = best_entry,
            acct: str | None = best_acct_override,
            t_code: str | None = None,
            desc: str = clean_desc[:_SAFT_LONG_TEXT_MAX],
            party: str | None = clean_party or None,
            method: PaymentMethod = cand.payment_method,
            gross: Decimal = cand.gross_input or ZERO,
            explicit_vat: Decimal | None = cand.explicit_vat_input,
        ) -> CashFlowImportRowOutcome:
            return CashFlowImportRowOutcome(
                row_number=rn,
                occurred_on=occ,
                direction=direction_val or (entry.direction if entry else None),
                type_code=entry.code if entry else None,
                type_label=entry.label if entry else None,
                account_number=acct or (entry.account_number if entry else None),
                tax_code=t_code,
                description=desc,
                party_name=party,
                party_action="error",
                payment_method=method,
                net_amount=ZERO,
                vat_amount=ZERO,
                gross_amount=gross,
                requires_bilag=cashflow_requires_bilag(entry.code) if entry else False,
                possible_duplicate=False,
                status="error",
                message=msg,
                explicit_vat_amount=explicit_vat,
                vat_free_amount=ZERO,
            )

        # 1. Date
        if cand.date_error is not None or cand.occurred_on is None:
            error_count += 1
            outcomes.append(_err(cand.date_error or "dato mangler"))
            continue
        occurred_on = cand.occurred_on

        # 2. Direction & payment method
        if cand.direction_error is not None:
            error_count += 1
            outcomes.append(_err(cand.direction_error))
            continue

        if cand.method_error is not None:
            error_count += 1
            outcomes.append(_err(cand.method_error))
            continue
        payment_method = cand.payment_method

        # 3. Amount
        if cand.amount_error is not None:
            error_count += 1
            outcomes.append(_err(cand.amount_error))
            continue

        # 4. Category
        if cat_err is not None or best_entry is None:
            error_count += 1
            outcomes.append(_err(cat_err or "ugyldig kategori"))
            continue
        entry_type = best_entry
        account_override = best_acct_override
        effective_account = account_override or entry_type.account_number
        resolved_direction = entry_type.direction

        # Credit card guard: paying a credit card bill cannot be paid by credit card,
        # and deactivated payment accounts (e.g. 2385 switched off) are refused.
        if payment_method is PaymentMethod.KREDITTKORT and effective_account == CREDIT_CARD_ACCOUNT:
            error_count += 1
            outcomes.append(
                _err(
                    "betaling av kredittkort må føres via bankkonto eller kontant, "
                    "ikke kredittkort",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue
        if payment_method.account_number not in active_by_num:
            error_count += 1
            outcomes.append(
                _err(
                    f"konto {payment_method.account_number} er deaktivert. Aktiver den i "
                    "kontoplanen, eller velg en annen betalingsmåte",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue

        # 5. VAT code
        tax_code, vat_err = _resolve_tax_code(
            cand.raw_vat,
            company=company,
            occurred_on=occurred_on,
            entry_type=entry_type,
        )
        if vat_err is not None or tax_code is None:
            error_count += 1
            outcomes.append(
                _err(
                    vat_err or "ugyldig mva-kode",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                )
            )
            continue

        # 6. Derive exact net / VAT / gross (honoring explicit partial VAT override)
        if cand.explicit_vat_error is not None:
            error_count += 1
            outcomes.append(
                _err(
                    cand.explicit_vat_error,
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                )
            )
            continue

        seed_tax = TAX_CODES_BY_CODE.get(tax_code)
        tax_rate = seed_tax.rate if seed_tax is not None else ZERO
        if cand.gross_input is not None:
            gross_amount = cand.gross_input
        else:
            assert cand.net_input is not None  # noqa: S101
            if seed_tax is not None and (seed_tax.reverse_charge or seed_tax.vat_only):
                gross_amount = cand.net_input
            else:
                gross_amount = quantize_money(
                    cand.net_input + posting.compute_tax(cand.net_input, tax_rate)
                )

        explicit_vat = cand.explicit_vat_input
        # Foreign invoices subject to reverse charge (e.g. code 86/87/88/89, 81-84,
        # 91-92) print 0 % / 0.00 VAT on the invoice itself, so users naturally enter
        # 0 in the optional VAT amount column. Treat 0 as no override so Myntos
        # calculates the statutory reverse-charge VAT automatically instead of
        # failing the row.
        if explicit_vat == ZERO and seed_tax is not None and seed_tax.reverse_charge:
            explicit_vat = None
        vat_free_amount = ZERO
        if explicit_vat is not None:
            try:
                taxable_net, preview_vat, vat_free_amount = ledger_service.resolve_explicit_vat(
                    gross_amount,
                    tax_rate,
                    tax_code=tax_code,
                    seed=seed_tax,
                    vat_amount=explicit_vat,
                )
            except LedgerError as err:
                error_count += 1
                outcomes.append(
                    _err(
                        str(err),
                        direction_val=resolved_direction,
                        entry=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        gross=gross_amount,
                        explicit_vat=explicit_vat,
                    )
                )
                continue
            if seed_tax is not None and seed_tax.vat_only:
                preview_net = ZERO
            else:
                preview_net = taxable_net + vat_free_amount
        elif seed_tax is not None and seed_tax.vat_only:
            preview_net, preview_vat = ZERO, gross_amount
        elif seed_tax is not None and seed_tax.reverse_charge:
            preview_net, preview_vat = gross_amount, posting.compute_tax(gross_amount, tax_rate)
        else:
            preview_net, preview_vat = posting.split_gross(gross_amount, tax_rate)

        # 7. Text safety & length (SAF-T XML 1.0 bounds)
        if len(clean_party) > _SAFT_LONG_TEXT_MAX:
            error_count += 1
            outcomes.append(
                _err(
                    f"motpartens navn er lengre enn {_SAFT_LONG_TEXT_MAX} tegn",
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    gross=gross_amount,
                    explicit_vat=explicit_vat,
                )
            )
            continue

        if clean_desc:
            voucher_desc = clean_desc[:_SAFT_LONG_TEXT_MAX]
        elif clean_party:
            voucher_desc = f"{clean_party}: {entry_type.label}"[:_SAFT_LONG_TEXT_MAX]
        else:
            voucher_desc = entry_type.label[:_SAFT_LONG_TEXT_MAX]

        # 8. Optional orgnr check & party match
        cleaned_orgnr: str | None = None
        if cand.raw_orgnr:
            digits = _NON_DIGITS_RE.sub("", cand.raw_orgnr)
            try:
                cleaned_orgnr = validate_orgnr(digits)
            except LedgerError:
                error_count += 1
                outcomes.append(
                    _err(
                        f"ugyldig organisasjonsnummer {cand.raw_orgnr!r}",
                        direction_val=resolved_direction,
                        entry=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        desc=voucher_desc,
                        party=clean_party or None,
                        gross=gross_amount,
                        explicit_vat=explicit_vat,
                    )
                )
                continue

        matched_party: Party | None = None
        if cleaned_orgnr is not None:
            matched_party = party_by_orgnr.get(cleaned_orgnr)
        if matched_party is None and clean_party:
            matched_party = party_by_name.get(_name_key(clean_party))

        # 9. Period lock / closed year / tax rate verification
        period_err = await _check_date_postable(db, company, occurred_on)
        if period_err is not None:
            error_count += 1
            outcomes.append(
                _err(
                    period_err,
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    desc=voucher_desc,
                    party=clean_party or None,
                    gross=gross_amount,
                    explicit_vat=explicit_vat,
                )
            )
            continue

        needs_bilag = cashflow_requires_bilag(entry_type.code)
        is_possible_dup = (
            occurred_on,
            resolved_direction,
            gross_amount,
            _name_key(voucher_desc),
        ) in existing_sigs

        is_rounding_vat = ledger_service.is_vat_rounding_adjustment(gross_amount, vat_free_amount)
        is_high_vat = vat_free_amount < ZERO and not is_rounding_vat
        # Deductible reverse-charge codes (81, 83, 86, 88, 91) post matching output
        # (+2700) and input (-2710) VAT so net VAT payable is 0 kr. Summing them
        # into total_vat made Excel previews look as if extra VAT was being owed on
        # foreign invoices, so they are accumulated separately instead.
        is_reverse_charge = seed_tax is not None and seed_tax.reverse_charge
        is_reverse_charge_deductible = (
            seed_tax is not None
            and seed_tax.reverse_charge
            and seed_tax.deductible
            and preview_vat > ZERO
        )

        if dry_run:
            try:
                db_tax = await ledger_service._resolve_tax_code(db, company, tax_code)
                posting.rate_on(db_tax, occurred_on)
            except (LedgerError, posting.PostingError) as err:
                error_count += 1
                outcomes.append(
                    _err(
                        str(err),
                        direction_val=resolved_direction,
                        entry=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        desc=voucher_desc,
                        party=clean_party or None,
                        gross=gross_amount,
                        explicit_vat=explicit_vat,
                    )
                )
                continue

            if matched_party is not None:
                party_action = "existing"
            elif clean_party and create_missing_parties:
                party_action = "will_create"
            else:
                party_action = "none"

            valid_count += 1
            if is_possible_dup:
                duplicate_warning_count += 1
            if is_high_vat:
                high_vat_warning_count += 1
            if needs_bilag:
                missing_bilag_count += 1
            if resolved_direction is CashFlowDirection.INN:
                total_in += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card -= gross_amount
            else:
                total_out += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card += gross_amount
            if is_reverse_charge_deductible:
                total_reverse_charge_vat += preview_vat
                reverse_charge_count += 1
            else:
                total_vat += preview_vat

            if is_possible_dup:
                preview_msg = "mulig duplikat av allerede bokført betaling"
            elif is_high_vat:
                preview_msg = (
                    "høy mva: overstiger vanlig sats for beløpet, avgiftsfritt fradrag "
                    "føres på egen linje. Sjekk mot fakturaen"
                )
            elif is_rounding_vat:
                preview_msg = "øresavrunding, justeres automatisk uten mva"
            elif vat_free_amount > ZERO:
                preview_msg = "delvis mva, splittes automatisk i to linjer"
            else:
                preview_msg = "klar for bokføring"

            outcomes.append(
                CashFlowImportRowOutcome(
                    row_number=row_no,
                    occurred_on=occurred_on,
                    direction=resolved_direction,
                    type_code=entry_type.code,
                    type_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    description=voucher_desc,
                    party_name=matched_party.name if matched_party else (clean_party or None),
                    party_action=party_action,
                    payment_method=payment_method,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    requires_bilag=needs_bilag,
                    possible_duplicate=is_possible_dup,
                    status="preview",
                    message=preview_msg,
                    explicit_vat_amount=explicit_vat,
                    vat_free_amount=vat_free_amount,
                    high_vat_warning=is_high_vat,
                    reverse_charge=is_reverse_charge,
                    reverse_charge_deductible=is_reverse_charge_deductible,
                )
            )
            continue

        # Book inside a per-row savepoint so one failing row never rolls back valid ones.
        created_party_in_sp: Party | None = None
        try:
            async with db.begin_nested():
                party = matched_party
                if party is None and clean_party and create_missing_parties:
                    party_type = (
                        PartyType.KUNDE
                        if entry_type.books_as is CashFlowDirection.INN
                        else PartyType.LEVERANDOR
                    )
                    party = await party_service.create_party(
                        db,
                        company=company,
                        party_type=party_type,
                        name=clean_party,
                        orgnr=cleaned_orgnr,
                    )
                    created_party_in_sp = party
                    party_action = "created"
                elif party is not None:
                    party_action = "existing"
                else:
                    party_action = "none"

                tx = await ledger_service.record_cash_flow(
                    db,
                    company=company,
                    type_code=entry_type.code,
                    occurred_on=occurred_on,
                    gross_amount=gross_amount,
                    description=voucher_desc,
                    tax_code=tax_code,
                    vat_amount=explicit_vat,
                    payment_method=payment_method,
                    party_pk=party.id if party is not None else None,
                    account_number=account_override,
                    created_by_user_id=created_by_user_id,
                )

            if created_party_in_sp is not None:
                if created_party_in_sp.orgnr:
                    party_by_orgnr[created_party_in_sp.orgnr] = created_party_in_sp
                party_by_name[_name_key(created_party_in_sp.name)] = created_party_in_sp

            valid_count += 1
            booked_count += 1
            if is_possible_dup:
                duplicate_warning_count += 1
            if is_high_vat:
                high_vat_warning_count += 1
            if needs_bilag:
                missing_bilag_count += 1
            if resolved_direction is CashFlowDirection.INN:
                total_in += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card -= gross_amount
            else:
                total_out += gross_amount
                if payment_method is PaymentMethod.KREDITTKORT:
                    total_credit_card += gross_amount
            if is_reverse_charge_deductible:
                total_reverse_charge_vat += preview_vat
                reverse_charge_count += 1
            else:
                total_vat += preview_vat

            outcomes.append(
                CashFlowImportRowOutcome(
                    row_number=row_no,
                    occurred_on=occurred_on,
                    direction=resolved_direction,
                    type_code=entry_type.code,
                    type_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    description=voucher_desc,
                    party_name=party.name if party is not None else (clean_party or None),
                    party_action=party_action,
                    payment_method=payment_method,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    requires_bilag=needs_bilag,
                    possible_duplicate=is_possible_dup,
                    status="booked",
                    message=f"bokført som bilag {tx.transaction_id}",
                    explicit_vat_amount=explicit_vat,
                    vat_free_amount=vat_free_amount,
                    high_vat_warning=is_high_vat,
                    reverse_charge=is_reverse_charge,
                    reverse_charge_deductible=is_reverse_charge_deductible,
                    voucher_id=tx.id,
                    voucher_no=tx.transaction_id,
                )
            )
        except (LedgerError, posting.PostingError) as err:
            error_count += 1
            outcomes.append(
                _err(
                    str(err),
                    direction_val=resolved_direction,
                    entry=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    desc=voucher_desc,
                    party=clean_party or None,
                    gross=gross_amount,
                    explicit_vat=explicit_vat,
                )
            )

    return CashFlowImportResult(
        dry_run=dry_run,
        total_rows=len(candidates),
        valid_count=valid_count,
        booked_count=booked_count,
        error_count=error_count,
        duplicate_warning_count=duplicate_warning_count,
        missing_bilag_count=missing_bilag_count,
        total_in=total_in,
        total_out=total_out,
        net=total_in - total_out,
        total_vat=total_vat,
        rows=tuple(outcomes),
        total_credit_card=total_credit_card,
        high_vat_warning_count=high_vat_warning_count,
        total_reverse_charge_vat=total_reverse_charge_vat,
        reverse_charge_count=reverse_charge_count,
    )


async def import_cashflow_spreadsheet(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> CashFlowImportResult:
    """Preview or post payments in and out from an Excel (``.xlsx``) or CSV file."""
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidCashFlowImportError("Filen er tom")
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise InvalidCashFlowImportError("Filen er større enn 5 MB")

    _headers, indexed_rows = _extract_rows_with_numbers(raw_bytes)
    candidates = [_candidate_from_spreadsheet_row(row_no, row) for row_no, row in indexed_rows]
    return await _evaluate_and_book_candidates(
        db,
        company=company,
        candidates=candidates,
        create_missing_parties=create_missing_parties,
        dry_run=dry_run,
        created_by_user_id=created_by_user_id,
        today=today,
    )


async def import_cashflow_rows(
    db: AsyncSession,
    *,
    company: Company,
    rows: Sequence[CashFlowImportRowInput],
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> CashFlowImportResult:
    """Preview or post reviewed/adjusted cash-flow import rows submitted as JSON."""
    if not rows:
        raise InvalidCashFlowImportError("Listen inneholder ingen betalingsrader å importere")
    candidates = [_candidate_from_input(item) for item in rows]
    return await _evaluate_and_book_candidates(
        db,
        company=company,
        candidates=candidates,
        create_missing_parties=create_missing_parties,
        dry_run=dry_run,
        created_by_user_id=created_by_user_id,
        today=today,
    )

"""Plain-language CSV and Excel (``.xlsx``) importers for sales invoices and expenses.

Designed for founders and small businesses migrating from spreadsheets or simple
invoicing lists without having to construct double-entry debit/credit journals:

1. **Sales invoices** (:func:`import_sales_invoices_spreadsheet`):
   - Supports single-row-per-invoice and multi-row-per-invoice spreadsheets
     (rows sharing an invoice reference are grouped onto one invoice).
   - Accepts either net unit price / net total or gross amount incl. VAT
     (deriving exact ``Decimal`` net unit prices so net + VAT matches gross to
     the øre).
   - Defaults to ``mode="utkast"`` (editable drafts in ``/faktura/``); supports
     optional ``mode="utstedt"`` (issues compliant invoices with gapless
     numbering, PDF archive, and optional customer payment receipt booking when
     a payment date column is populated).
2. **Expenses & supplier bills** (:func:`import_expenses_spreadsheet`):
   - Maps plain-language Norwegian and English categories (or 4-digit NS 4102
     account numbers) directly onto Myntos's :data:`~myntos.domain.ledger.cashflow.CASH_FLOW_TYPES`.
   - Books paid expenses via :func:`~myntos.domain.ledger.service.record_cash_flow`
     (bank ``1920`` or cash ``1900``) and registers unpaid supplier bills onto
     ``2400`` via :func:`~myntos.domain.leverandor.service.register_supplier_invoice`.

Every monetary figure uses exact :class:`~decimal.Decimal`, every query is
scoped to ``company.id``, nothing commits inside these functions (the request
owns the transaction), and every invoice/expense row executes inside its own
savepoint (``db.begin_nested()``) so one invalid row never aborts valid rows.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura import compliance
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura import service as faktura_service
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE
from myntos.domain.faktura.errors import FakturaError, InvoiceNotCompliantError
from myntos.domain.faktura.models import (
    DEFAULT_PAYMENT_TERM_DAYS,
    DEFAULT_UNIT_CODE,
    SUPPORTED_CURRENCIES,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
    SalesDocumentLine,
)
from myntos.domain.faktura.service import LineInput
from myntos.domain.faktura.totals import line_net, totals
from myntos.domain.ledger import cashflow, kontoplan, landbruk, period_locks, posting, vatstatus
from myntos.domain.ledger import parties as party_service
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CASH_FLOW_TYPES, CashFlowDirection, CashFlowType
from myntos.domain.ledger.chart import NO_VAT_CODE, TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import InvalidOrgnrError, LedgerError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    FinancialYear,
    Party,
    PartyType,
)
from myntos.domain.ledger.orgnr import validate_orgnr
from myntos.domain.ledger.posting import ORE, ZERO, quantize_money
from myntos.domain.ledger.service import PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import LeverandorError
from myntos.domain.leverandor.service import SupplierInvoiceLineInput
from myntos.domain.skatt_ekstra._common import parse_tabular_rows
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.domain.skatt_ekstra.migrering import _clean_orgnr_input, _normalize_sales_tax_code
from myntos.saft import codes as saft_codes
from myntos.saft.formats.common import parse_amount, parse_date
from myntos.storage.base import DocumentStorage

# SAF-T Financial XSD length limits (SAFmiddle1textType=35, SAFmiddle2textType=70,
# SAFlongtextType=256) and XML 1.0 forbidden control characters. Enforcing these
# at spreadsheet import prevents dirty CSV/Excel rows from blocking a later
# Skatteetaten SAF-T audit export.
_SAFT_SOURCE_DOC_MAX = 35
_SAFT_POSTAL_CODE_MAX = 70
_SAFT_LONG_TEXT_MAX = 255
_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")

_COUNTRY_NAME_TO_ISO: dict[str, str] = {
    "norge": "NO",
    "norway": "NO",
    "nor": "NO",
    "sverige": "SE",
    "sweden": "SE",
    "swe": "SE",
    "danmark": "DK",
    "denmark": "DK",
    "dnk": "DK",
    "finland": "FI",
    "fin": "FI",
    "island": "IS",
    "iceland": "IS",
    "isl": "IS",
    "tyskland": "DE",
    "germany": "DE",
    "deu": "DE",
    "storbritannia": "GB",
    "united kingdom": "GB",
    "uk": "GB",
    "great britain": "GB",
    "england": "GB",
    "gbr": "GB",
    "usa": "US",
    "united states": "US",
    "united states of america": "US",
    "nederland": "NL",
    "netherlands": "NL",
    "holland": "NL",
    "frankrike": "FR",
    "france": "FR",
    "spania": "ES",
    "spain": "ES",
    "italia": "IT",
    "italy": "IT",
    "polen": "PL",
    "poland": "PL",
    "irland": "IE",
    "ireland": "IE",
    "sveits": "CH",
    "switzerland": "CH",
    "belgia": "BE",
    "belgium": "BE",
    "osterrike": "AT",
    "austria": "AT",
    "portugal": "PT",
    "estland": "EE",
    "estonia": "EE",
    "latvia": "LV",
    "litauen": "LT",
    "lithuania": "LT",
    "tsjekkia": "CZ",
    "czechia": "CZ",
    "czech republic": "CZ",
    "canada": "CA",
    "australia": "AU",
    "japan": "JP",
    "kina": "CN",
    "china": "CN",
    "india": "IN",
    "singapore": "SG",
}

logger = logging.getLogger(__name__)

MAX_SPREADSHEET_BYTES = 5 * 1024 * 1024  # 5 MiB ceiling
MAX_SPREADSHEET_ROWS = 500
_PRICE_QUANT = Decimal("0.0001")
_RATE_QUANT = Decimal("0.000001")
_FOUR_DIGIT_ACCOUNT_RE = re.compile(r"^([1-8]\d{3})(?:\b|\s|$)")
_CLEAN_KEY_RE = re.compile(r"[()%:]")
_SPACE_COLLAPSE_RE = re.compile(r"\s+")

_SALES_INVOICE_HEADERS = frozenset(
    {
        "fakturanr",
        "fakturanummer",
        "faktura_nr",
        "invoice_no",
        "invoice_number",
        "invoice",
        "kunde",
        "kundenavn",
        "customer",
        "customer_name",
        "kjoper",
        "buyer",
        "fakturadato",
        "invoice_date",
        "forfallsdato",
        "due_date",
        "enhetspris",
        "unit_price",
        "belop",
        "belop_inkl_mva",
        "belop_eks_mva",
        "amount",
        "total",
        "beskrivelse",
        "description",
    }
)

_EXPENSE_HEADERS = frozenset(
    {
        "dato",
        "fakturadato",
        "bilagsdato",
        "utgiftsdato",
        "date",
        "expense_date",
        "invoice_date",
        "leverandor",
        "leverandornavn",
        "supplier",
        "supplier_name",
        "vendor",
        "vendor_name",
        "motpart",
        "butikk",
        "merchant",
        "kategori",
        "utgiftstype",
        "category",
        "type",
        "beskrivelse",
        "description",
        "belop",
        "belop_inkl_mva",
        "belop_eks_mva",
        "netto",
        "sum",
        "total",
        "amount",
    }
)

_UNIT_ALIASES: dict[str, str] = {
    "stk": "EA",
    "st": "EA",
    "ea": "EA",
    "pcs": "EA",
    "piece": "EA",
    "enhet": "EA",
    "unit": "EA",
    "time": "HUR",
    "timer": "HUR",
    "t": "HUR",
    "hr": "HUR",
    "hrs": "HUR",
    "hour": "HUR",
    "hours": "HUR",
    "hur": "HUR",
    "dag": "DAY",
    "dager": "DAY",
    "day": "DAY",
    "days": "DAY",
    "uke": "WEE",
    "uker": "WEE",
    "week": "WEE",
    "weeks": "WEE",
    "wee": "WEE",
    "mnd": "MON",
    "maned": "MON",
    "måned": "MON",
    "maneder": "MON",
    "måneder": "MON",
    "month": "MON",
    "months": "MON",
    "mon": "MON",
    "ar": "ANN",
    "år": "ANN",
    "year": "ANN",
    "years": "ANN",
    "ann": "ANN",
    "kg": "KGM",
    "kgm": "KGM",
    "tonn": "TNE",
    "tne": "TNE",
    "l": "LTR",
    "liter": "LTR",
    "ltr": "LTR",
    "m": "MTR",
    "meter": "MTR",
    "mtr": "MTR",
    "m2": "MTK",
    "kvm": "MTK",
    "mtk": "MTK",
    "m3": "MTQ",
    "mtq": "MTQ",
    "km": "KMT",
    "kmt": "KMT",
    "sett": "SET",
    "set": "SET",
    "par": "PR",
    "pr": "PR",
}

#: Ordered plain-language keyword rules mapping to valid outgoing CASH_FLOW_TYPES codes.
_EXPENSE_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "datakostnad",
        (
            "programvare",
            "software",
            "saas",
            "datakostnad",
            "lisens",
            "license",
            "hosting",
            "skytjeneste",
            "cloud",
            "server",
            "domene",
            "domain",
            "abonnement",
            "subscription",
            "github",
            "aws",
            "azure",
            "cloudflare",
            "google workspace",
            "microsoft 365",
            "figma",
            "slack",
            "notion",
            "it-tjeneste",
            "it tjeneste",
            "it-kostnad",
            "datautgift",
        ),
    ),
    (
        "telefon_internett",
        (
            "telefon",
            "mobil",
            "internett",
            "internet",
            "bredband",
            "bredbånd",
            "fiber",
            "phone",
            "telecom",
            "telekom",
            "telenor",
            "telia",
            "ice mobil",
            "ice.no",
        ),
    ),
    (
        "kontorrekvisita",
        (
            "kontorrekvisita",
            "kontor",
            "office",
            "rekvisita",
            "supplies",
            "papir",
            "skrivesaker",
            "stationery",
            "blekk",
            "toner",
            "porto",
        ),
    ),
    (
        "husleie",
        (
            "husleie",
            "kontorleie",
            "leie av lokaler",
            "lokale",
            "lokaler",
            "rent",
            "coworking",
            "felleskostnad",
        ),
    ),
    (
        "strom",
        (
            "strøm",
            "strom",
            "elektrisitet",
            "electricity",
            "oppvarming",
            "heating",
            "energi",
            "nettleie",
        ),
    ),
    (
        "reise",
        (
            "reise",
            "travel",
            "fly",
            "flight",
            "hotell",
            "hotel",
            "overnatting",
            "tog",
            "train",
            "taxi",
            "drosje",
            "billett",
            "kollektiv",
            "diett",
            "sas",
            "vy",
            "ruter",
        ),
    ),
    (
        "bilkostnad",
        (
            "bilkostnad",
            "drivstoff",
            "bensin",
            "diesel",
            "elbil",
            "lading",
            "bompenger",
            "parkering",
            "parking",
            "fuel",
            "car",
            "verksted",
            "dekk",
            "bil",
        ),
    ),
    (
        "markedsforing",
        (
            "markedsføring",
            "markedsforing",
            "reklame",
            "annonse",
            "annonser",
            "annonsering",
            "marketing",
            "advertising",
            "ads",
            "google ads",
            "meta ads",
            "facebook",
            "linkedin",
            "profilering",
            "messe",
            "trykksaker",
        ),
    ),
    (
        "fremmed_tjeneste",
        (
            "regnskap",
            "regnskapsfører",
            "regnskapsforer",
            "revisor",
            "revisjon",
            "advokat",
            "juridisk",
            "konsulent",
            "accounting",
            "audit",
            "legal",
            "lawyer",
            "consulting",
            "fremmed tjeneste",
            "fremmedtjeneste",
            "honorar",
        ),
    ),
    (
        "varekjop",
        (
            "varekjøp",
            "varekjop",
            "varer",
            "innkjøp",
            "innkjop",
            "goods",
            "inventory",
            "materials",
            "råvarer",
            "ravarer",
            "materiell",
            "materialer",
            "videresalg",
            "frakt",
            "shipping",
        ),
    ),
    (
        "driftsmiddel",
        (
            "driftsmiddel",
            "anleggsmiddel",
            "fixed asset",
            "capex",
            "maskin",
            "investering",
        ),
    ),
    (
        "inventar",
        (
            "inventar",
            "verktøy",
            "verktoy",
            "utstyr",
            "equipment",
            "tools",
            "møbler",
            "mobler",
            "furniture",
            "laptop",
            "skjerm",
            "monitor",
            "pc",
            "mac",
        ),
    ),
    (
        "forsikring",
        ("forsikring", "insurance", "yrkesskade", "ansvarsforsikring"),
    ),
    (
        "bankgebyr",
        (
            "bankgebyr",
            "kortgebyr",
            "gebyr",
            "bank fee",
            "fee",
            "stripe",
            "vipps",
            "transaksjonsgebyr",
        ),
    ),
    (
        "rentekostnad",
        ("rentekostnad", "renter", "rente", "interest", "lånekostnad", "lanekostnad"),
    ),
    ("arbeidsgiveravgift", ("arbeidsgiveravgift", "aga")),
    ("forskuddstrekk", ("forskuddstrekk", "skattetrekk")),
    ("lonn", ("lønn", "lonn", "salary", "wages", "payroll")),
    ("mva_oppgjor", ("mva-oppgjør", "mva-oppgjor", "mva oppgjor", "mva-melding")),
    ("avdrag_lan", ("avdrag", "loan repayment", "nedbetaling")),
    ("privatuttak", ("privatuttak", "eieruttak", "uttak", "owner draw")),
    (
        "annen_kostnad",
        (
            "annen driftskostnad",
            "annen kostnad",
            "annet kjøp",
            "annet kjop",
            "annet",
            "diverse",
            "other",
            "misc",
            "driftskostnad",
        ),
    ),
)

_PAID_TOKENS = frozenset(
    {"betalt", "paid", "ja", "yes", "true", "1", "ok", "oppgjort", "bokfort", "bokført"}
)
_UNPAID_TOKENS = frozenset(
    {
        "ubetalt",
        "unpaid",
        "nei",
        "no",
        "false",
        "0",
        "apen",
        "åpen",
        "open",
        "forfalt",
        "overdue",
        "faktura",
        "leverandorfaktura",
        "leverandørfaktura",
    }
)
_CASH_METHOD_TOKENS = frozenset({"kontant", "cash", "kasse", "1900"})


# --- Shared helpers -------------------------------------------------------------


def _normalize_row(row: dict[str, str]) -> dict[str, str]:
    """Keep original normalized keys plus punctuation-stripped aliases (e.g. ``belop_inkl_mva``)."""
    out = dict(row)
    for key, val in row.items():
        cleaned = re.sub(r"_+", "_", _CLEAN_KEY_RE.sub("", key)).strip("_")
        if cleaned and (cleaned not in out or not out[cleaned]):
            out[cleaned] = val
    return out


def _pick(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        val = row.get(key)
        if val:
            cleaned = _XML_ILLEGAL_CTRL_RE.sub("", val).strip()
            if cleaned:
                return cleaned
    return ""


def _fold_text(text: str) -> str:
    folded = text.strip().lower()
    folded = folded.replace("æ", "ae").replace("ø", "o").replace("å", "a")
    return _SPACE_COLLAPSE_RE.sub(" ", folded)


def _name_key(name: str) -> str:
    return _SPACE_COLLAPSE_RE.sub(" ", name.strip().lower())


def _parse_checked_decimal(
    raw: str, *, max_decimals: int, allow_zero: bool = False
) -> Decimal | None:
    parsed = parse_amount(raw)
    if parsed is None or not parsed.is_finite():
        return None
    if allow_zero:
        if parsed < ZERO:
            return None
    elif parsed <= ZERO:
        return None
    exponent = parsed.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -max_decimals:
        return None
    return parsed


def _parse_discount_rate(raw: str, *, header_is_fraction: bool = False) -> Decimal | None:
    cleaned = raw.strip()
    if not cleaned:
        return ZERO
    has_pct = "%" in cleaned
    numeric_text = cleaned.replace("%", "").strip()
    parsed = parse_amount(numeric_text)
    if parsed is None or parsed < ZERO:
        return None
    if header_is_fraction and not has_pct and parsed <= Decimal("1"):
        rate = parsed
    else:
        if parsed > Decimal("100"):
            return None
        rate = parsed / Decimal("100")
    if rate > Decimal("1"):
        return None
    return rate.quantize(_RATE_QUANT, rounding=ROUND_HALF_UP)


def _parse_unit_code(raw: str) -> str:
    if not raw.strip():
        return DEFAULT_UNIT_CODE
    return _UNIT_ALIASES.get(raw.strip().lower(), DEFAULT_UNIT_CODE)


def _parse_payment_method(raw: str) -> PaymentMethod:
    if raw.strip().lower() in _CASH_METHOD_TOKENS:
        return PaymentMethod.KONTANT
    return PaymentMethod.BANK


def _parse_country_code(raw: str) -> tuple[str | None, str | None]:
    """Validate and normalize a country cell to an ISO 3166-1 alpha-2 code.

    Refuses unrecognized non-empty values instead of slicing the first two letters
    (which would turn ``Danmark`` into invalid ``DA`` or ``Sverige`` into ``SV``,
    breaking Skatteetaten's SAF-T ``ISOCountryCode`` check).
    """
    cleaned = raw.strip()
    if not cleaned:
        return "NO", None
    upper = cleaned.upper()
    if len(upper) == 2 and upper in saft_codes.ISO_COUNTRY_CODES:
        return upper, None
    folded = _fold_text(cleaned)
    mapped = _COUNTRY_NAME_TO_ISO.get(folded)
    if mapped is not None:
        return mapped, None
    return (
        None,
        f"ugyldig landkode {cleaned!r} (bruk to-bokstavs ISO-kode som NO, SE, DK, GB eller US)",
    )


def _derive_unit_price_from_gross(
    *,
    gross_total: Decimal,
    quantity: Decimal,
    discount_rate: Decimal,
    vat_rate: Decimal,
) -> Decimal:
    """Derive exact net ``unit_price`` (up to 4 decimals) from a line's gross amount incl. VAT.

    Chooses the whole-øre net total minimizing ``|(net + round(net * vat_rate)) - gross_total|``
    so ``net + vat == gross_total`` to the exact øre whenever mathematically possible.
    """
    gross = quantize_money(gross_total)
    if gross == ZERO or discount_rate >= Decimal("1"):
        return ZERO
    if vat_rate == ZERO:
        target_net = gross
    else:
        base_net, _ = posting.split_gross(gross, vat_rate)
        candidates = [c for c in (base_net, base_net - ORE, base_net + ORE) if c >= ZERO]
        target_net = min(
            candidates,
            key=lambda cand: (
                abs((cand + quantize_money(cand * vat_rate)) - gross),
                abs(cand - base_net),
            ),
        )
    denom = quantity * (Decimal("1") - discount_rate)
    if denom <= ZERO:
        return ZERO
    unit_price = (target_net / denom).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
    computed_net = line_net(quantity=quantity, unit_price=unit_price, discount_rate=discount_rate)
    if computed_net != target_net:
        step = _PRICE_QUANT
        for delta in (-step, step, -step * 2, step * 2):
            cand_price = unit_price + delta
            if cand_price >= ZERO and (
                line_net(quantity=quantity, unit_price=cand_price, discount_rate=discount_rate)
                == target_net
            ):
                return cand_price
    return unit_price


async def _check_date_postable_readonly(db: AsyncSession, company: Company, on: date) -> str | None:
    """Read-only check mirroring ``ensure_financial_year`` for accurate ``dry_run`` previews."""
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


def _validate_raw_spreadsheet(raw_bytes: bytes) -> None:
    if not raw_bytes or not raw_bytes.strip():
        raise InvalidMigrationDataError("Filen er tom")
    if len(raw_bytes) > MAX_SPREADSHEET_BYTES:
        raise InvalidMigrationDataError("Filen er større enn 5 MB")


# --- 1. Sales Invoices CSV / Excel Import ---------------------------------------


@dataclass(frozen=True)
class SalesInvoiceImportOutcome:
    row_numbers: tuple[int, ...]
    invoice_ref: str
    customer_name: str
    customer_orgnr: str | None
    party_action: str  # "existing" | "will_create" | "created" | "inline" | "error"
    invoice_date: date | None
    due_date: date | None
    currency: str
    line_count: int
    net_total: Decimal
    vat_total: Decimal
    gross_total: Decimal
    paid_date: date | None
    status: str  # "preview" | "draft_created" | "issued" | "issued_and_paid" | "error"
    message: str
    document_id: int | None = None
    document_number: str | None = None
    payment_voucher_id: int | None = None
    payment_voucher_no: str | None = None


@dataclass(frozen=True)
class SalesInvoiceSpreadsheetImportResult:
    dry_run: bool
    mode: Literal["utkast", "utstedt"]
    total_rows: int
    total_invoices: int
    valid_count: int
    created_count: int
    issued_count: int
    payments_recorded_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    invoices: tuple[SalesInvoiceImportOutcome, ...]


@dataclass
class _RawInvoiceGroup:
    ref_label: str
    has_explicit_ref: bool
    rows: list[tuple[int, dict[str, str]]]


def _group_invoice_rows(rows: list[dict[str, str]]) -> list[_RawInvoiceGroup]:
    """Group spreadsheet rows by explicit invoice reference, or one row per invoice when absent."""
    groups: list[_RawInvoiceGroup] = []
    by_ref: dict[str, _RawInvoiceGroup] = {}
    for idx, raw_row in enumerate(rows, start=1):
        row = _normalize_row(raw_row)
        ref = _pick(
            row,
            "fakturanr",
            "fakturanummer",
            "faktura_nr",
            "invoice_no",
            "invoice_number",
            "invoice",
            "nr",
            "bilagsnr",
            "bilagsnummer",
            "referanse",
            "ref",
        )
        if ref:
            key = ref.strip().lower()
            existing = by_ref.get(key)
            if existing is None:
                group = _RawInvoiceGroup(ref_label=ref.strip(), has_explicit_ref=True, rows=[])
                by_ref[key] = group
                groups.append(group)
            else:
                group = existing
            group.rows.append((idx, row))
        else:
            groups.append(
                _RawInvoiceGroup(
                    ref_label=f"Rad {idx}",
                    has_explicit_ref=False,
                    rows=[(idx, row)],
                )
            )
    return groups


def _sales_vat_code_for_company(
    raw_tax: str, *, company: Company, effective_date: date
) -> tuple[str | None, str | None]:
    """Resolve a sales VAT code respecting ``company`` VAT registration on ``effective_date``."""
    registered = vatstatus.registered_on(company, effective_date)
    if not registered:
        return "0", None
    code = _normalize_sales_tax_code(raw_tax, vat_registered=True)
    if code not in SALES_TAX_OPTIONS_BY_CODE:
        return None, f"ugyldig mva-kode eller sats: {raw_tax!r}"
    return code, None


async def import_sales_invoices_spreadsheet(
    db: AsyncSession,
    storage: DocumentStorage | None,
    *,
    company: Company,
    raw_bytes: bytes,
    mode: Literal["utkast", "utstedt"] = "utkast",
    create_missing_parties: bool = True,
    register_payments: bool = False,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
    today: date | None = None,
) -> SalesInvoiceSpreadsheetImportResult:
    """Import sales invoices from CSV or Excel (``.xlsx``) as drafts or issued invoices."""
    if mode not in ("utkast", "utstedt"):
        raise InvalidMigrationDataError("mode må være 'utkast' eller 'utstedt'")
    if mode == "utstedt" and not dry_run and storage is None:
        raise InvalidMigrationDataError("dokumentlagring mangler for utstedelse av fakturaer")
    _validate_raw_spreadsheet(raw_bytes)

    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=("faktura", "salgsfaktura", "invoices", "sales"),
        expected_headers=_SALES_INVOICE_HEADERS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")
    if len(rows) > MAX_SPREADSHEET_ROWS:
        raise InvalidMigrationDataError(
            f"Filen har {len(rows)} rader, som overstiger grensen på "
            f"{MAX_SPREADSHEET_ROWS} rader per import"
        )

    existing_customers = list(
        await db.scalars(
            select(Party).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.KUNDE,
            )
        )
    )
    cust_by_orgnr: dict[str, Party] = {p.orgnr: p for p in existing_customers if p.orgnr}
    cust_by_name: dict[str, Party] = {_name_key(p.name): p for p in existing_customers}
    planned_orgnrs: set[str] = set()
    planned_names: set[str] = set()

    groups = _group_invoice_rows(rows)
    outcomes: list[SalesInvoiceImportOutcome] = []
    valid_count = 0
    created_count = 0
    issued_count = 0
    payments_recorded_count = 0
    error_count = 0
    grand_net = ZERO
    grand_vat = ZERO
    grand_gross = ZERO

    for group in groups:
        row_nums = tuple(idx for idx, _ in group.rows)
        first_error: str | None = None

        # Collect invoice-level metadata from the first row specifying each field.
        customer_names_seen: list[str] = []
        raw_orgnr = ""
        address = ""
        postal_code = ""
        city = ""
        raw_country = ""
        raw_is_business = ""
        raw_is_private = ""
        raw_invoice_date = ""
        raw_delivery_date = ""
        raw_delivery_place = ""
        raw_due_date = ""
        raw_currency = ""
        raw_exchange_rate = ""
        raw_paid_date = ""
        raw_payment_method = ""
        raw_note = ""

        for _, row in group.rows:
            cname = _pick(
                row,
                "kunde",
                "kundenavn",
                "customer",
                "customer_name",
                "kjoper",
                "kjopernavn",
                "buyer",
                "buyer_name",
                "navn",
                "name",
            )
            if cname and _name_key(cname) not in {_name_key(c) for c in customer_names_seen}:
                customer_names_seen.append(cname)
            if not raw_orgnr:
                raw_orgnr = _pick(
                    row,
                    "orgnr",
                    "org_nr",
                    "organisasjonsnummer",
                    "organisasjonsnr",
                    "kunde_orgnr",
                    "kunde_organisasjonsnummer",
                    "customer_orgnr",
                    "buyer_orgnr",
                )
            if not address:
                address = _pick(
                    row,
                    "adresse",
                    "gateadresse",
                    "postadresse",
                    "fakturaadresse",
                    "kunde_adresse",
                    "address",
                    "address_line",
                    "street_address",
                )
            if not postal_code:
                postal_code = _pick(row, "postnr", "postnummer", "postal_code", "zip", "zip_code")
            if not city:
                city = _pick(row, "poststed", "sted", "by", "city")
            if not raw_country:
                raw_country = _pick(row, "land", "landkode", "country")
            if not raw_is_business:
                raw_is_business = _pick(row, "bedrift", "er_bedrift", "buyer_is_business")
            if not raw_is_private:
                raw_is_private = _pick(row, "privat", "privatperson", "forbruker")
            if not raw_invoice_date:
                raw_invoice_date = _pick(
                    row, "fakturadato", "dato", "invoice_date", "date", "utstedelsesdato"
                )
            if not raw_delivery_date:
                raw_delivery_date = _pick(row, "leveringsdato", "delivery_date")
            if not raw_delivery_place:
                raw_delivery_place = _pick(row, "leveringssted", "delivery_place")
            if not raw_due_date:
                raw_due_date = _pick(row, "forfallsdato", "forfall", "due_date")
            if not raw_currency:
                raw_currency = _pick(row, "valuta", "currency", "currency_code")
            if not raw_exchange_rate:
                raw_exchange_rate = _pick(row, "valutakurs", "kurs", "exchange_rate")
            if not raw_paid_date:
                raw_paid_date = _pick(
                    row,
                    "betalt_dato",
                    "betalingsdato",
                    "innbetalt_dato",
                    "paid_date",
                    "paid_on",
                    "payment_date",
                )
            if not raw_payment_method:
                raw_payment_method = _pick(
                    row, "betalt_via", "betalingsmate", "betalingsmetode", "payment_method"
                )
            if not raw_note:
                raw_note = _pick(row, "notat", "merknad", "note")

        customer_name = customer_names_seen[0] if customer_names_seen else ""
        currency = (raw_currency or "NOK").strip().upper()

        if len(customer_names_seen) > 1:
            first_error = (
                f"fakturanummer {group.ref_label} har ulike kundenavn på ulike rader "
                f"({customer_names_seen[0]} / {customer_names_seen[1]})"
            )
        elif not customer_name:
            first_error = "kundenavn mangler"

        cleaned_orgnr: str | None = None
        if first_error is None and raw_orgnr:
            digits = _clean_orgnr_input(raw_orgnr)
            if digits is None:
                first_error = f"ugyldig organisasjonsnummer: {raw_orgnr!r}"
            else:
                try:
                    cleaned_orgnr = validate_orgnr(digits)
                except InvalidOrgnrError as err:
                    first_error = str(err)

        invoice_date = parse_date(raw_invoice_date) if raw_invoice_date else None
        if first_error is None and invoice_date is None:
            first_error = (
                f"ugyldig fakturadato: {raw_invoice_date!r}"
                if raw_invoice_date
                else "fakturadato mangler"
            )

        delivery_date: date | None = None
        if first_error is None:
            if raw_delivery_date:
                delivery_date = parse_date(raw_delivery_date)
                if delivery_date is None:
                    first_error = f"ugyldig leveringsdato: {raw_delivery_date!r}"
            else:
                delivery_date = invoice_date

        due_date: date | None = None
        if first_error is None and invoice_date is not None:
            if raw_due_date:
                due_date = parse_date(raw_due_date)
                if due_date is None:
                    first_error = f"ugyldig forfallsdato: {raw_due_date!r}"
            else:
                due_date = invoice_date + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS)

        paid_date: date | None = None
        if first_error is None and raw_paid_date:
            paid_date = parse_date(raw_paid_date)
            if paid_date is None:
                first_error = f"ugyldig betalingsdato: {raw_paid_date!r}"

        if first_error is None and currency not in SUPPORTED_CURRENCIES:
            first_error = f"valutaen {currency!r} støttes ikke"

        exchange_rate: Decimal | None = None
        if first_error is None and currency != "NOK" and raw_exchange_rate:
            exchange_rate = _parse_checked_decimal(raw_exchange_rate, max_decimals=8)
            if exchange_rate is None:
                first_error = f"ugyldig valutakurs: {raw_exchange_rate!r}"

        country, country_err = _parse_country_code(raw_country)
        if first_error is None and country_err is not None:
            first_error = country_err
        if first_error is None and len(customer_name) > _SAFT_LONG_TEXT_MAX:
            first_error = f"kundenavnet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
        if first_error is None and len(address) > _SAFT_LONG_TEXT_MAX:
            first_error = f"adressen er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
        if first_error is None and len(city) > _SAFT_LONG_TEXT_MAX:
            first_error = f"poststedet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)"
        if first_error is None and len(postal_code) > _SAFT_POSTAL_CODE_MAX:
            first_error = f"postnummeret er lengre enn {_SAFT_POSTAL_CODE_MAX} tegn (SAF-T-grense)"

        if first_error is not None or invoice_date is None or country is None:
            error_count += 1
            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=customer_name,
                    customer_orgnr=cleaned_orgnr,
                    party_action="error",
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(group.rows),
                    net_total=ZERO,
                    vat_total=ZERO,
                    gross_total=ZERO,
                    paid_date=paid_date,
                    status="error",
                    message=first_error or "ugyldig fakturarad",
                )
            )
            continue

        effective_date = delivery_date or invoice_date
        buyer_is_business = True
        if raw_is_business:
            low_biz = raw_is_business.strip().lower()
            if low_biz in {"nei", "no", "false", "0", "privat", "privatperson", "forbruker"}:
                buyer_is_business = False
        elif raw_is_private:
            low_priv = raw_is_private.strip().lower()
            if low_priv in {"ja", "yes", "true", "1", "privat", "privatperson", "forbruker"}:
                buyer_is_business = False

        # Parse every invoice line in the group.
        line_inputs: list[LineInput] = []
        preview_lines: list[SalesDocumentLine] = []
        for line_no, (row_idx, row) in enumerate(group.rows, start=1):
            desc = _pick(
                row,
                "beskrivelse",
                "vare",
                "varenavn",
                "tekst",
                "produkt",
                "produktnavn",
                "description",
                "line_description",
                "item",
                "linjetekst",
                "tjeneste",
            )
            if not desc:
                desc = f"Faktura {group.ref_label}" if group.has_explicit_ref else "Salg"

            raw_qty = _pick(row, "antall", "qty", "quantity", "mengde")
            if raw_qty:
                qty = _parse_checked_decimal(raw_qty, max_decimals=6)
                if qty is None:
                    first_error = f"rad {row_idx}: ugyldig antall ({raw_qty!r})"
                    break
            else:
                qty = Decimal("1")

            raw_discount = _pick(
                row, "rabatt", "rabatt_prosent", "discount", "discount_percent", "discount_rate"
            )
            is_fraction_col = bool(row.get("discount_rate")) and not bool(
                row.get("rabatt") or row.get("discount_percent")
            )
            discount_rate = _parse_discount_rate(raw_discount, header_is_fraction=is_fraction_col)
            if discount_rate is None:
                first_error = f"rad {row_idx}: ugyldig rabatt ({raw_discount!r})"
                break

            raw_tax = _pick(
                row,
                "mva",
                "mva_kode",
                "mvakode",
                "mva_sats",
                "mvasats",
                "vat",
                "vat_code",
                "vat_rate",
                "tax_code",
                "tax_rate",
            )
            tax_code, tax_err = _sales_vat_code_for_company(
                raw_tax, company=company, effective_date=effective_date
            )
            if tax_err is not None or tax_code is None:
                first_error = f"rad {row_idx}: {tax_err}"
                break

            try:
                tax_rate = await faktura_service._rate_for(db, company, tax_code, effective_date)
            except LedgerError as err:
                first_error = f"rad {row_idx}: {err}"
                break

            raw_unit_price = _pick(row, "enhetspris", "pris", "pris_eks_mva", "unit_price")
            raw_net_total = _pick(
                row, "netto", "nettobelop", "net_amount", "belop_eks_mva", "eks_mva", "net"
            )
            raw_gross = _pick(
                row,
                "belop",
                "belop_inkl_mva",
                "total",
                "totalbelop",
                "sum",
                "amount",
                "gross_amount",
                "gross",
                "inkl_mva",
                "brutto",
                "bruttobelop",
            )

            if raw_unit_price:
                unit_price = _parse_checked_decimal(raw_unit_price, max_decimals=4, allow_zero=True)
                if unit_price is None:
                    first_error = f"rad {row_idx}: ugyldig enhetspris ({raw_unit_price!r})"
                    break
            elif raw_net_total:
                net_val = _parse_checked_decimal(raw_net_total, max_decimals=2, allow_zero=True)
                if net_val is None:
                    first_error = f"rad {row_idx}: ugyldig nettobeløp ({raw_net_total!r})"
                    break
                denom = qty * (Decimal("1") - discount_rate)
                unit_price = (
                    (net_val / denom).quantize(_PRICE_QUANT, rounding=ROUND_HALF_UP)
                    if denom > ZERO
                    else ZERO
                )
            elif raw_gross:
                gross_val = _parse_checked_decimal(raw_gross, max_decimals=2, allow_zero=True)
                if gross_val is None:
                    first_error = f"rad {row_idx}: ugyldig beløp ({raw_gross!r})"
                    break
                unit_price = _derive_unit_price_from_gross(
                    gross_total=gross_val,
                    quantity=qty,
                    discount_rate=discount_rate,
                    vat_rate=tax_rate,
                )
            else:
                first_error = f"rad {row_idx}: beløp eller enhetspris mangler"
                break

            unit_code = _parse_unit_code(_pick(row, "enhet", "unit", "unit_code"))
            line_inputs.append(
                LineInput(
                    description=desc[:500],
                    quantity=qty,
                    unit_price=unit_price,
                    tax_code=tax_code,
                    unit_code=unit_code,
                    discount_rate=discount_rate,
                )
            )
            net_amt = line_net(quantity=qty, unit_price=unit_price, discount_rate=discount_rate)
            option = SALES_TAX_OPTIONS_BY_CODE[tax_code]
            preview_lines.append(
                SalesDocumentLine(
                    line_no=line_no,
                    description=desc[:500],
                    quantity=qty,
                    unit_code=unit_code,
                    unit_price=unit_price,
                    discount_rate=discount_rate,
                    tax_code=tax_code,
                    tax_rate=tax_rate,
                    income_account_number=option.income_account,
                    net_amount=net_amt,
                    vat_amount=posting.compute_tax(net_amt, tax_rate),
                )
            )

        if first_error is not None:
            error_count += 1
            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=customer_name,
                    customer_orgnr=cleaned_orgnr,
                    party_action="error",
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(group.rows),
                    net_total=ZERO,
                    vat_total=ZERO,
                    gross_total=ZERO,
                    paid_date=paid_date,
                    status="error",
                    message=first_error,
                )
            )
            continue

        # Match existing customer by orgnr first, then case-insensitive name.
        matched_party: Party | None = None
        if cleaned_orgnr is not None:
            matched_party = cust_by_orgnr.get(cleaned_orgnr)
        if matched_party is None:
            matched_party = cust_by_name.get(_name_key(customer_name))

        # Build in-memory preview document to compute exact § 5-1-5 totals and compliance.
        resolved_delivery_place = (
            raw_delivery_place
            or (matched_party.city if matched_party and matched_party.city else None)
            or city
            or company.city
            or None
        )
        preview_doc = SalesDocument(
            company_id=company.id,
            document_type=DocumentType.FAKTURA,
            status=InvoiceStatus.UTKAST,
            buyer_name=matched_party.name if matched_party else customer_name,
            buyer_orgnr=(
                (matched_party.orgnr or cleaned_orgnr) if matched_party else cleaned_orgnr
            ),
            buyer_address_line=(
                (matched_party.address_line or address or None)
                if matched_party
                else (address or None)
            ),
            buyer_postal_code=(
                (matched_party.postal_code or postal_code or None)
                if matched_party
                else (postal_code or None)
            ),
            buyer_city=((matched_party.city or city or None) if matched_party else (city or None)),
            buyer_country=matched_party.country if matched_party else country,
            buyer_is_business=buyer_is_business,
            delivery_date=delivery_date,
            delivery_place=resolved_delivery_place,
            due_date=due_date,
            currency_code=currency,
            exchange_rate=Decimal("1") if currency == "NOK" else exchange_rate,
            payment_reference_auto=bool(
                company.primary_bank_account is not None
                and getattr(company.primary_bank_account, "ocr_enabled", False)
            ),
            reverse_charge=False,
            seller_name=company.name,
            seller_orgnr=company.orgnr,
        )
        faktura_service._snapshot_seller(preview_doc, company, on=effective_date)
        computed_preview = totals(preview_doc, preview_lines)

        if computed_preview.payable <= ZERO:
            error_count += 1
            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=customer_name,
                    customer_orgnr=cleaned_orgnr,
                    party_action="error",
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(line_inputs),
                    net_total=computed_preview.tax_exclusive,
                    vat_total=computed_preview.tax_total,
                    gross_total=computed_preview.payable,
                    paid_date=paid_date,
                    status="error",
                    message="fakturaen har samlet beløp på 0,00 kr",
                )
            )
            continue

        if dry_run:
            if mode == "utstedt":
                # Check period open + § 5-1 compliance in dry-run without writing.
                period_err = await _check_date_postable_readonly(db, company, invoice_date)
                if period_err is not None:
                    error_count += 1
                    outcomes.append(
                        SalesInvoiceImportOutcome(
                            row_numbers=row_nums,
                            invoice_ref=group.ref_label,
                            customer_name=customer_name,
                            customer_orgnr=cleaned_orgnr,
                            party_action="error",
                            invoice_date=invoice_date,
                            due_date=due_date,
                            currency=currency,
                            line_count=len(line_inputs),
                            net_total=computed_preview.tax_exclusive,
                            vat_total=computed_preview.tax_total,
                            gross_total=computed_preview.payable,
                            paid_date=paid_date,
                            status="error",
                            message=period_err,
                        )
                    )
                    continue
                violations = compliance.blocking(
                    compliance.check(preview_doc, preview_lines, today=invoice_date)
                )
                if violations:
                    error_count += 1
                    outcomes.append(
                        SalesInvoiceImportOutcome(
                            row_numbers=row_nums,
                            invoice_ref=group.ref_label,
                            customer_name=customer_name,
                            customer_orgnr=cleaned_orgnr,
                            party_action="error",
                            invoice_date=invoice_date,
                            due_date=due_date,
                            currency=currency,
                            line_count=len(line_inputs),
                            net_total=computed_preview.tax_exclusive,
                            vat_total=computed_preview.tax_total,
                            gross_total=computed_preview.payable,
                            paid_date=paid_date,
                            status="error",
                            message="; ".join(v.message for v in violations),
                        )
                    )
                    continue
                if register_payments and paid_date is not None:
                    as_of = today or faktura_payments.today_in_norway()
                    if paid_date > as_of:
                        error_count += 1
                        outcomes.append(
                            SalesInvoiceImportOutcome(
                                row_numbers=row_nums,
                                invoice_ref=group.ref_label,
                                customer_name=customer_name,
                                customer_orgnr=cleaned_orgnr,
                                party_action="error",
                                invoice_date=invoice_date,
                                due_date=due_date,
                                currency=currency,
                                line_count=len(line_inputs),
                                net_total=computed_preview.tax_exclusive,
                                vat_total=computed_preview.tax_total,
                                gross_total=computed_preview.payable,
                                paid_date=paid_date,
                                status="error",
                                message=f"betalingsdato {paid_date:%d.%m.%Y} er fram i tid",
                            )
                        )
                        continue
                    pay_period_err = await _check_date_postable_readonly(db, company, paid_date)
                    if pay_period_err is not None:
                        error_count += 1
                        outcomes.append(
                            SalesInvoiceImportOutcome(
                                row_numbers=row_nums,
                                invoice_ref=group.ref_label,
                                customer_name=customer_name,
                                customer_orgnr=cleaned_orgnr,
                                party_action="error",
                                invoice_date=invoice_date,
                                due_date=due_date,
                                currency=currency,
                                line_count=len(line_inputs),
                                net_total=computed_preview.tax_exclusive,
                                vat_total=computed_preview.tax_total,
                                gross_total=computed_preview.payable,
                                paid_date=paid_date,
                                status="error",
                                message=pay_period_err,
                            )
                        )
                        continue

            if matched_party is not None:
                party_action = "existing"
            elif create_missing_parties:
                is_planned = (cleaned_orgnr is not None and cleaned_orgnr in planned_orgnrs) or (
                    _name_key(customer_name) in planned_names
                )
                party_action = "will_create"
                if not is_planned:
                    if cleaned_orgnr:
                        planned_orgnrs.add(cleaned_orgnr)
                    planned_names.add(_name_key(customer_name))
            else:
                party_action = "inline"

            msg = (
                "klar for utkast"
                if mode == "utkast"
                else (
                    "klar for utstedelse og innbetaling"
                    if register_payments and paid_date is not None
                    else "klar for utstedelse"
                )
            )
            valid_count += 1
            grand_net += computed_preview.tax_exclusive
            grand_vat += computed_preview.tax_total
            grand_gross += computed_preview.payable
            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=matched_party.name if matched_party else customer_name,
                    customer_orgnr=matched_party.orgnr if matched_party else cleaned_orgnr,
                    party_action=party_action,
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(line_inputs),
                    net_total=computed_preview.tax_exclusive,
                    vat_total=computed_preview.tax_total,
                    gross_total=computed_preview.payable,
                    paid_date=paid_date,
                    status="preview",
                    message=msg,
                )
            )
            continue

        # Execute inside a per-invoice savepoint so one compliance/period error never
        # aborts valid invoices in the same spreadsheet.
        created_party_in_sp: Party | None = None
        try:
            async with db.begin_nested():
                party = matched_party
                if party is None and create_missing_parties:
                    party = await party_service.create_party(
                        db,
                        company=company,
                        party_type=PartyType.KUNDE,
                        name=customer_name,
                        orgnr=cleaned_orgnr,
                        address_line=address or None,
                        postal_code=postal_code or None,
                        city=city or None,
                        country=country,
                    )
                    created_party_in_sp = party
                    party_action = "created"
                elif party is not None:
                    party_action = "existing"
                else:
                    party_action = "inline"

                draft = await faktura_service.create_draft(
                    db,
                    company=company,
                    party_pk=party.id if party is not None else None,
                    buyer_name=None if party is not None else customer_name,
                    buyer_orgnr=None if party is not None else cleaned_orgnr,
                    buyer_address_line=None if party is not None else (address or None),
                    buyer_postal_code=None if party is not None else (postal_code or None),
                    buyer_city=None if party is not None else (city or None),
                    buyer_country=None if party is not None else country,
                    buyer_is_business=buyer_is_business,
                    delivery_date=delivery_date,
                    delivery_place=resolved_delivery_place,
                    due_date=due_date,
                    order_reference=group.ref_label[:64] if group.has_explicit_ref else None,
                    note=raw_note[:500] if raw_note else None,
                    currency_code=currency,
                    exchange_rate=exchange_rate,
                    lines=line_inputs,
                    today=invoice_date,
                )

                if party is not None:
                    # Fill missing buyer snapshot fields from the spreadsheet without mutating
                    # the stored Party record.
                    updated_snapshot = False
                    if not draft.buyer_orgnr and cleaned_orgnr:
                        draft.buyer_orgnr = cleaned_orgnr
                        updated_snapshot = True
                    if not draft.buyer_address_line and address:
                        draft.buyer_address_line = address
                        updated_snapshot = True
                    if not draft.buyer_postal_code and postal_code:
                        draft.buyer_postal_code = postal_code
                        updated_snapshot = True
                    if not draft.buyer_city and city:
                        draft.buyer_city = city
                        updated_snapshot = True
                    if updated_snapshot:
                        await db.flush()

                doc_totals = totals(draft)
                doc_number: str | None = None
                pay_voucher_id: int | None = None
                pay_voucher_no: str | None = None
                outcome_status = "draft_created"
                outcome_msg = "opprettet som utkast"

                if mode == "utstedt":
                    assert storage is not None  # noqa: S101 - verified above
                    issued = await faktura_service.issue(
                        db,
                        storage,
                        company=company,
                        document_pk=draft.id,
                        user_id=created_by_user_id,
                        today=invoice_date,
                    )
                    doc_number = issued.document_number
                    doc_totals = totals(issued)
                    outcome_status = "issued"
                    outcome_msg = f"utstedt som faktura {doc_number}"

                    if register_payments and paid_date is not None:
                        _, pay_tx = await faktura_payments.register_payment(
                            db,
                            company=company,
                            document_pk=issued.id,
                            paid_on=paid_date,
                            amount=doc_totals.payable,
                            payment_method=_parse_payment_method(raw_payment_method),
                            created_by_user_id=created_by_user_id,
                            today=today,
                        )
                        pay_voucher_id = pay_tx.id
                        pay_voucher_no = pay_tx.transaction_id
                        outcome_status = "issued_and_paid"
                        outcome_msg = (
                            f"utstedt som faktura {doc_number} og betalt (bilag {pay_voucher_no})"
                        )

            # Update in-memory party lookup ONLY after savepoint succeeded.
            if created_party_in_sp is not None:
                if created_party_in_sp.orgnr:
                    cust_by_orgnr[created_party_in_sp.orgnr] = created_party_in_sp
                cust_by_name[_name_key(created_party_in_sp.name)] = created_party_in_sp

            valid_count += 1
            created_count += 1
            if mode == "utstedt":
                issued_count += 1
            if pay_voucher_id is not None:
                payments_recorded_count += 1
            grand_net += doc_totals.tax_exclusive
            grand_vat += doc_totals.tax_total
            grand_gross += doc_totals.payable

            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=draft.buyer_name,
                    customer_orgnr=draft.buyer_orgnr,
                    party_action=party_action,
                    invoice_date=invoice_date,
                    due_date=draft.due_date,
                    currency=draft.currency_code,
                    line_count=len(draft.lines),
                    net_total=doc_totals.tax_exclusive,
                    vat_total=doc_totals.tax_total,
                    gross_total=doc_totals.payable,
                    paid_date=paid_date,
                    status=outcome_status,
                    message=outcome_msg,
                    document_id=draft.id,
                    document_number=doc_number,
                    payment_voucher_id=pay_voucher_id,
                    payment_voucher_no=pay_voucher_no,
                )
            )
        except InvoiceNotCompliantError as err:
            error_count += 1
            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=customer_name,
                    customer_orgnr=cleaned_orgnr,
                    party_action="error",
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(line_inputs),
                    net_total=computed_preview.tax_exclusive,
                    vat_total=computed_preview.tax_total,
                    gross_total=computed_preview.payable,
                    paid_date=paid_date,
                    status="error",
                    message="; ".join(v.message for v in err.violations),
                )
            )
        except (FakturaError, LedgerError, posting.PostingError) as err:
            error_count += 1
            outcomes.append(
                SalesInvoiceImportOutcome(
                    row_numbers=row_nums,
                    invoice_ref=group.ref_label,
                    customer_name=customer_name,
                    customer_orgnr=cleaned_orgnr,
                    party_action="error",
                    invoice_date=invoice_date,
                    due_date=due_date,
                    currency=currency,
                    line_count=len(line_inputs),
                    net_total=computed_preview.tax_exclusive,
                    vat_total=computed_preview.tax_total,
                    gross_total=computed_preview.payable,
                    paid_date=paid_date,
                    status="error",
                    message=str(err),
                )
            )

    return SalesInvoiceSpreadsheetImportResult(
        dry_run=dry_run,
        mode=mode,
        total_rows=len(rows),
        total_invoices=len(groups),
        valid_count=valid_count,
        created_count=created_count,
        issued_count=issued_count,
        payments_recorded_count=payments_recorded_count,
        error_count=error_count,
        total_net=grand_net,
        total_vat=grand_vat,
        total_gross=grand_gross,
        invoices=tuple(outcomes),
    )


# --- 2. Expenses & Supplier Bills CSV / Excel Import ----------------------------


@dataclass(frozen=True)
class ExpenseImportOutcome:
    row_number: int
    expense_date: date | None
    due_date: date | None
    invoice_number: str | None
    supplier_name: str
    party_action: str  # "existing" | "will_create" | "created" | "none" | "error"
    description: str
    category_code: str
    category_label: str
    account_number: str
    tax_code: str
    currency: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    payment_mode: Literal["betalt", "ubetalt"]
    status: str  # "preview" | "booked_paid" | "registered_unpaid" | "error"
    message: str
    voucher_id: int | None = None
    voucher_no: str | None = None
    supplier_invoice_id: int | None = None


@dataclass(frozen=True)
class ExpenseSpreadsheetImportResult:
    dry_run: bool
    default_status: Literal["betalt", "ubetalt"]
    total_rows: int
    valid_count: int
    booked_paid_count: int
    registered_unpaid_count: int
    error_count: int
    total_net: Decimal
    total_vat: Decimal
    total_gross: Decimal
    rows: tuple[ExpenseImportOutcome, ...]


def _available_expense_types(company: Company) -> list[CashFlowType]:
    """Outgoing non-refund purchase/expense categories available to ``company``."""
    segments = landbruk.segments_for(company)
    return [
        t
        for t in cashflow.types_for(CashFlowDirection.UT, segments=segments)
        if t.books_as is CashFlowDirection.UT and not t.is_refund and not t.deducts_from_sale
    ]


def _resolve_expense_category(
    raw_category: str,
    *,
    available: list[CashFlowType],
    by_code: dict[str, CashFlowType],
    by_label_folded: dict[str, CashFlowType],
    by_account: dict[str, CashFlowType],
    company_accounts: dict[str, Account],
    fallback: CashFlowType,
) -> tuple[CashFlowType, str | None, str | None]:
    """Resolve ``raw_category`` to ``(CashFlowType, account_override, error_message)``."""
    cleaned = raw_category.strip()
    if not cleaned:
        return fallback, None, None

    folded = _fold_text(cleaned)
    code_key = folded.replace(" ", "_").replace("-", "_")

    # 1. Exact cashflow code
    if code_key in by_code:
        return by_code[code_key], None, None

    # 2. Exact Norwegian label
    if folded in by_label_folded:
        return by_label_folded[folded], None, None

    # 3. Leading 4-digit NS 4102 account number (e.g. "6810" or "6810 Programvare")
    acct_match = _FOUR_DIGIT_ACCOUNT_RE.match(cleaned)
    if acct_match is not None:
        acct_no = acct_match.group(1)
        if acct_no in by_account:
            return by_account[acct_no], None, None
        account = company_accounts.get(acct_no)
        if account is None:
            return fallback, None, f"konto {acct_no} finnes ikke i selskapets kontoplan"
        if not account.is_active:
            return fallback, None, f"konto {acct_no} er deaktivert i kontoplanen"
        if acct_no in kontoplan.LOCKED_ACCOUNTS:
            return (
                fallback,
                None,
                f"konto {acct_no} brukes av Myntos selv og kan ikke velges for en utgift",
            )
        if account.account_type is AccountType.KOSTNAD and "annen_kostnad" in by_code:
            return by_code["annen_kostnad"], acct_no, None
        if account.account_type is AccountType.EIENDEL and "driftsmiddel" in by_code:
            return by_code["driftsmiddel"], acct_no, None
        return (
            fallback,
            None,
            f"konto {acct_no} er en {account.account_type.value}skonto og passer ikke som utgift",
        )

    # 4. Plain-language Norwegian / English keyword aliases
    for target_code, keywords in _EXPENSE_CATEGORY_KEYWORDS:
        if target_code not in by_code:
            continue
        for kw in keywords:
            kw_folded = _fold_text(kw)
            if len(kw_folded) < 5:
                if re.search(rf"\b{re.escape(kw_folded)}\b", folded):
                    return by_code[target_code], None, None
            elif kw_folded in folded:
                return by_code[target_code], None, None

    # 5. Substring match against any available category label (including landbruk)
    for entry in available:
        if folded in _fold_text(entry.label):
            return entry, None, None

    # Plain-language unrecognised text falls back gracefully to default category.
    return fallback, None, None


def _map_explicit_input_vat_code(raw_vat: str) -> str | None:
    """Map an explicit VAT code/rate string to its nominal SAF-T input VAT code."""
    cleaned = raw_vat.strip().replace("%", "").replace(",", ".")
    if not cleaned:
        return None
    lowered = cleaned.lower()
    if lowered in {"1", "3", "25", "25.0", "25.00", "0.25", "hoy", "høy", "high", "standard"}:
        return "1"
    if lowered in {"11", "31", "15", "15.0", "15.00", "0.15", "middels", "mat"}:
        return "11"
    if lowered in {"13", "33", "12", "12.0", "12.00", "0.12", "lav", "low"}:
        return "13"
    if lowered in {"12_fisk", "11.11", "0.1111"}:
        return "12"
    if lowered in {
        "0",
        "0.0",
        "0.00",
        "5",
        "6",
        "ingen",
        "ingen mva",
        "fritatt",
        "unntatt",
        "none",
        "no vat",
        "exempt",
        "nei",
    }:
        return NO_VAT_CODE
    if cleaned in TAX_CODES_BY_CODE and cleaned not in {
        "3",
        "31",
        "32",
        "33",
        "5",
        "6",
        "51",
        "52",
    }:
        return cleaned
    return None


def _normalize_input_vat_code(
    raw_vat: str,
    *,
    company: Company,
    expense_date: date,
    entry_type: CashFlowType,
    inferred_from_amounts: Decimal | None = None,
) -> tuple[str | None, str | None]:
    """Resolve input VAT code respecting ``company`` VAT registration on ``expense_date``."""
    registered = vatstatus.registered_on(company, expense_date)
    cleaned = raw_vat.strip().replace("%", "").replace(",", ".")

    if not cleaned:
        if not registered:
            return NO_VAT_CODE, None
        if inferred_from_amounts is not None:
            if inferred_from_amounts == ZERO:
                return NO_VAT_CODE, None
            if Decimal("0.22") <= inferred_from_amounts <= Decimal("0.28"):
                return "1", None
            if Decimal("0.135") <= inferred_from_amounts <= Decimal("0.165"):
                return "11", None
            if Decimal("0.10") <= inferred_from_amounts <= Decimal("0.134"):
                return "13", None
        return vatstatus.default_tax_code(entry_type.default_tax_code, True), None

    mapped = _map_explicit_input_vat_code(raw_vat)
    if mapped is None:
        return None, f"ugyldig mva-kode eller sats: {raw_vat!r}"

    if not registered:
        allowed = vatstatus.allowed_tax_codes_on(company, expense_date)
        if allowed is not None and mapped not in allowed:
            return NO_VAT_CODE, None
    return mapped, None


def _parse_expense_status(
    raw_status: str, default_status: Literal["betalt", "ubetalt"]
) -> Literal["betalt", "ubetalt"] | None:
    cleaned = raw_status.strip().lower()
    if not cleaned:
        return default_status
    if cleaned in _PAID_TOKENS:
        return "betalt"
    if cleaned in _UNPAID_TOKENS:
        return "ubetalt"
    return None


def _expense_error_outcome(
    *,
    row_number: int,
    invoice_number: str,
    supplier_name: str,
    description: str,
    currency: str,
    message: str,
    expense_date: date | None = None,
    due_date: date | None = None,
    category: CashFlowType,
    account_number: str | None = None,
    tax_code: str = NO_VAT_CODE,
    payment_mode: Literal["betalt", "ubetalt"],
) -> ExpenseImportOutcome:
    return ExpenseImportOutcome(
        row_number=row_number,
        expense_date=expense_date,
        due_date=due_date,
        invoice_number=invoice_number or None,
        supplier_name=supplier_name,
        party_action="error",
        description=description or supplier_name or category.label,
        category_code=category.code,
        category_label=category.label,
        account_number=account_number or category.account_number,
        tax_code=tax_code,
        currency=currency,
        net_amount=ZERO,
        vat_amount=ZERO,
        gross_amount=ZERO,
        payment_mode=payment_mode,
        status="error",
        message=message,
    )


async def import_expenses_spreadsheet(
    db: AsyncSession,
    *,
    company: Company,
    raw_bytes: bytes,
    default_status: Literal["betalt", "ubetalt"] = "betalt",
    default_category: str | None = None,
    create_missing_parties: bool = True,
    dry_run: bool = False,
    created_by_user_id: int | None = None,
) -> ExpenseSpreadsheetImportResult:
    """Import plain-language expenses (paid) and supplier bills (unpaid on 2400) from CSV/Excel."""
    if default_status not in ("betalt", "ubetalt"):
        raise InvalidMigrationDataError("default_status må være 'betalt' eller 'ubetalt'")
    _validate_raw_spreadsheet(raw_bytes)

    available = _available_expense_types(company)
    by_code = {t.code: t for t in available}
    by_label_folded = {_fold_text(t.label): t for t in available}
    by_account: dict[str, CashFlowType] = {}
    for entry in available:
        by_account.setdefault(entry.account_number, entry)

    chosen_default_code = (default_category or "annen_kostnad").strip()
    if chosen_default_code not in by_code:
        if chosen_default_code in CASH_FLOW_TYPES:
            raise InvalidMigrationDataError(
                f"kategorien {chosen_default_code!r} kan ikke brukes som utgiftskategori"
            )
        raise InvalidMigrationDataError(f"ukjent standardkategori: {chosen_default_code!r}")
    fallback_type = by_code[chosen_default_code]

    headers, rows = parse_tabular_rows(
        raw_bytes,
        preferred_sheets=("utgifter", "kostnader", "expenses", "leverandor", "bills"),
        expected_headers=_EXPENSE_HEADERS,
    )
    if not headers or not rows:
        raise InvalidMigrationDataError("Filen mangler overskrifter eller datarader")
    if len(rows) > MAX_SPREADSHEET_ROWS:
        raise InvalidMigrationDataError(
            f"Filen har {len(rows)} rader, som overstiger grensen på "
            f"{MAX_SPREADSHEET_ROWS} rader per import"
        )

    company_accounts = {
        a.account_number: a
        for a in await db.scalars(select(Account).where(Account.company_id == company.id))
    }
    existing_suppliers = list(
        await db.scalars(
            select(Party).where(
                Party.company_id == company.id,
                Party.party_type == PartyType.LEVERANDOR,
            )
        )
    )
    supp_by_orgnr: dict[str, Party] = {p.orgnr: p for p in existing_suppliers if p.orgnr}
    supp_by_name: dict[str, Party] = {_name_key(p.name): p for p in existing_suppliers}

    outcomes: list[ExpenseImportOutcome] = []
    valid_count = 0
    booked_paid_count = 0
    registered_unpaid_count = 0
    error_count = 0
    grand_net = ZERO
    grand_vat = ZERO
    grand_gross = ZERO

    for idx, raw_row in enumerate(rows, start=1):
        row = _normalize_row(raw_row)
        raw_date = _pick(
            row,
            "dato",
            "fakturadato",
            "bilagsdato",
            "utgiftsdato",
            "kjopsdato",
            "date",
            "expense_date",
            "invoice_date",
            "bill_date",
            "transaksjonsdato",
        )
        raw_due = _pick(row, "forfallsdato", "forfall", "due_date")
        inv_no = _pick(
            row,
            "fakturanr",
            "fakturanummer",
            "faktura_nr",
            "bilagsnr",
            "bilagsnummer",
            "kvitteringsnr",
            "invoice_no",
            "invoice_number",
            "bill_no",
            "ref",
            "referanse",
            "reference",
        )
        supplier_name = _pick(
            row,
            "leverandor",
            "leverandornavn",
            "supplier",
            "supplier_name",
            "vendor",
            "vendor_name",
            "motpart",
            "butikk",
            "merchant",
            "selger",
            "navn",
        )
        raw_orgnr = _pick(
            row,
            "orgnr",
            "org_nr",
            "organisasjonsnummer",
            "organisasjonsnr",
            "leverandor_orgnr",
            "supplier_orgnr",
        )
        description = _pick(
            row,
            "beskrivelse",
            "tekst",
            "formal",
            "description",
            "memo",
            "notat",
            "vare",
            "tjeneste",
            "item",
        )
        raw_cat = _pick(
            row,
            "kategori",
            "type",
            "utgiftstype",
            "kostnadstype",
            "category",
            "expense_type",
            "konto",
            "kontonr",
            "account",
            "account_number",
        )
        raw_gross = _pick(
            row,
            "belop",
            "belop_inkl_mva",
            "inkl_mva",
            "brutto",
            "bruttobelop",
            "sum",
            "total",
            "totalbelop",
            "amount",
            "gross_amount",
            "gross",
        )
        raw_net = _pick(
            row, "netto", "nettobelop", "belop_eks_mva", "eks_mva", "net_amount", "net", "grunnlag"
        )
        raw_vat_amt = _pick(row, "mva_belop", "mvabelop", "vat_amount", "tax_amount")
        raw_vat = _pick(
            row,
            "mva",
            "mva_kode",
            "mvakode",
            "mva_sats",
            "mvasats",
            "vat",
            "vat_code",
            "vat_rate",
            "tax_code",
            "tax_rate",
        )
        raw_status = _pick(row, "status", "betalt", "paid", "betalingsstatus")
        raw_method = _pick(row, "betalt_via", "betalingsmate", "betalingsmetode", "payment_method")
        currency = (_pick(row, "valuta", "currency", "currency_code") or "NOK").strip().upper()

        def _make_error(
            msg: str,
            *,
            row_idx: int = idx,
            inv: str = inv_no,
            supp: str = supplier_name,
            desc_text: str = description,
            curr: str = currency,
            exp_date: date | None = None,
            d_date: date | None = None,
            cat: CashFlowType = fallback_type,
            acct: str | None = None,
            t_code: str = NO_VAT_CODE,
            mode_val: Literal["betalt", "ubetalt"] = default_status,
        ) -> ExpenseImportOutcome:
            return _expense_error_outcome(
                row_number=row_idx,
                invoice_number=inv,
                supplier_name=supp,
                description=desc_text,
                currency=curr,
                message=msg,
                expense_date=exp_date,
                due_date=d_date,
                category=cat,
                account_number=acct,
                tax_code=t_code,
                payment_mode=mode_val,
            )

        expense_date = parse_date(raw_date) if raw_date else None
        if expense_date is None:
            error_count += 1
            outcomes.append(
                _make_error(f"ugyldig dato: {raw_date!r}" if raw_date else "dato mangler")
            )
            continue

        payment_mode = _parse_expense_status(raw_status, default_status)
        if payment_mode is None:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"ugyldig status: {raw_status!r} (bruk betalt eller ubetalt)",
                    exp_date=expense_date,
                )
            )
            continue

        due_date: date | None = None
        if raw_due:
            due_date = parse_date(raw_due)
            if due_date is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig forfallsdato: {raw_due!r}",
                        exp_date=expense_date,
                        mode_val=payment_mode,
                    )
                )
                continue
        elif payment_mode == "ubetalt":
            due_date = expense_date + timedelta(days=DEFAULT_PAYMENT_TERM_DAYS)

        if payment_mode == "ubetalt" and due_date is not None and due_date < expense_date:
            error_count += 1
            outcomes.append(
                _make_error(
                    "forfallsdato kan ikke være før fakturadato",
                    exp_date=expense_date,
                    d_date=due_date,
                    mode_val=payment_mode,
                )
            )
            continue

        if currency not in SUPPORTED_CURRENCIES:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"valutaen {currency!r} støttes ikke",
                    exp_date=expense_date,
                    d_date=due_date,
                    mode_val=payment_mode,
                )
            )
            continue
        if payment_mode == "betalt" and currency != "NOK":
            error_count += 1
            outcomes.append(
                _make_error(
                    "betalte utgifter må oppgis i NOK "
                    "(eller registreres som ubetalt leverandørfaktura)",
                    exp_date=expense_date,
                    d_date=due_date,
                    mode_val=payment_mode,
                )
            )
            continue

        entry_type, account_override, cat_err = _resolve_expense_category(
            raw_cat,
            available=available,
            by_code=by_code,
            by_label_folded=by_label_folded,
            by_account=by_account,
            company_accounts=company_accounts,
            fallback=fallback_type,
        )
        if cat_err is not None:
            error_count += 1
            outcomes.append(
                _make_error(
                    cat_err,
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    mode_val=payment_mode,
                )
            )
            continue
        effective_account = account_override or entry_type.account_number

        cleaned_orgnr: str | None = None
        if raw_orgnr:
            digits = _clean_orgnr_input(raw_orgnr)
            if digits is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig organisasjonsnummer: {raw_orgnr!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            try:
                cleaned_orgnr = validate_orgnr(digits)
            except InvalidOrgnrError as err:
                error_count += 1
                outcomes.append(
                    _make_error(
                        str(err),
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue

        # Parse amounts (gross, or net + optional vat_amount / vat rate)
        gross_amount: Decimal | None = None
        net_input: Decimal | None = None
        vat_input: Decimal | None = None

        if raw_gross:
            gross_amount = _parse_checked_decimal(raw_gross, max_decimals=2)
            if gross_amount is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig beløp: {raw_gross!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            gross_amount = quantize_money(gross_amount)
        elif raw_net:
            net_input = _parse_checked_decimal(raw_net, max_decimals=2)
            if net_input is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig nettobeløp: {raw_net!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            net_input = quantize_money(net_input)
        else:
            error_count += 1
            outcomes.append(
                _make_error(
                    "beløp mangler",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    mode_val=payment_mode,
                )
            )
            continue

        if raw_vat_amt:
            vat_input = _parse_checked_decimal(raw_vat_amt, max_decimals=2, allow_zero=True)
            if vat_input is None:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"ugyldig mva-beløp: {raw_vat_amt!r}",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        mode_val=payment_mode,
                    )
                )
                continue
            vat_input = quantize_money(vat_input)

        inferred_ratio: Decimal | None = None
        if vat_input is not None:
            if vat_input == ZERO:
                inferred_ratio = ZERO
            elif net_input is not None and net_input > ZERO:
                inferred_ratio = vat_input / net_input
            elif gross_amount is not None and gross_amount > vat_input:
                inferred_ratio = vat_input / (gross_amount - vat_input)

        tax_code, vat_err = _normalize_input_vat_code(
            raw_vat,
            company=company,
            expense_date=expense_date,
            entry_type=entry_type,
            inferred_from_amounts=inferred_ratio,
        )
        if vat_err is not None or tax_code is None:
            error_count += 1
            outcomes.append(
                _make_error(
                    vat_err or "ugyldig mva-kode",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    mode_val=payment_mode,
                )
            )
            continue

        # Derive gross_amount when only net was provided.
        seed_tax = TAX_CODES_BY_CODE.get(tax_code)
        tax_rate = seed_tax.rate if seed_tax is not None else ZERO
        if gross_amount is None and net_input is not None:
            if seed_tax is not None and (seed_tax.reverse_charge or seed_tax.vat_only):
                # Reverse-charge (86/87) and VAT-only (14/15) entries carry the
                # invoice/tax base directly; never add vat_input on top of net_input.
                gross_amount = net_input
            elif vat_input is not None:
                gross_amount = quantize_money(net_input + vat_input)
            elif tax_code == NO_VAT_CODE and raw_vat.strip():
                # Unregistered company wrote netto + explicit supplier VAT code/rate
                # (e.g. "25%" or SAF-T code "1"): include the non-deductible VAT paid
                # to the supplier so total cost matches actual bank outflow.
                nominal_code = _map_explicit_input_vat_code(raw_vat)
                nominal_tax = TAX_CODES_BY_CODE.get(nominal_code) if nominal_code else None
                if (
                    nominal_tax is not None
                    and nominal_tax.rate > ZERO
                    and not nominal_tax.reverse_charge
                    and not nominal_tax.vat_only
                ):
                    gross_amount = quantize_money(
                        net_input + posting.compute_tax(net_input, nominal_tax.rate)
                    )
                else:
                    gross_amount = net_input
            else:
                gross_amount = quantize_money(net_input + posting.compute_tax(net_input, tax_rate))

        assert gross_amount is not None  # noqa: S101 - checked above
        if seed_tax is not None and seed_tax.vat_only:
            preview_net, preview_vat = ZERO, gross_amount
        elif seed_tax is not None and seed_tax.reverse_charge:
            preview_net, preview_vat = gross_amount, posting.compute_tax(gross_amount, tax_rate)
        else:
            preview_net, preview_vat = posting.split_gross(gross_amount, tax_rate)

        # Match supplier party
        matched_supplier: Party | None = None
        if cleaned_orgnr is not None:
            matched_supplier = supp_by_orgnr.get(cleaned_orgnr)
        if matched_supplier is None and supplier_name:
            matched_supplier = supp_by_name.get(_name_key(supplier_name))

        if payment_mode == "ubetalt":
            if not supplier_name:
                error_count += 1
                outcomes.append(
                    _make_error(
                        "leverandørnavn mangler (påkrevd for ubetalt leverandørfaktura)",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        mode_val=payment_mode,
                    )
                )
                continue
            if matched_supplier is None and not create_missing_parties:
                error_count += 1
                outcomes.append(
                    _make_error(
                        f"leverandøren «{supplier_name}» finnes ikke i kontaktregisteret",
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        mode_val=payment_mode,
                    )
                )
                continue

        # Validate period & tax rate in dry_run too so users never get surprised at import time.
        period_err = await _check_date_postable_readonly(db, company, expense_date)
        if period_err is not None:
            error_count += 1
            outcomes.append(
                _make_error(
                    period_err,
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue

        resolved_inv_no = inv_no or (
            f"IMP-{expense_date:%Y%m%d}-{idx}" if payment_mode == "ubetalt" else None
        )
        if resolved_inv_no is not None and len(resolved_inv_no) > _SAFT_SOURCE_DOC_MAX:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"fakturanummeret er lengre enn {_SAFT_SOURCE_DOC_MAX} tegn "
                    "(maksgrense for SourceDocumentID i SAF-T Financial)",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue
        if len(supplier_name) > _SAFT_LONG_TEXT_MAX:
            error_count += 1
            outcomes.append(
                _make_error(
                    f"leverandørnavnet er lengre enn {_SAFT_LONG_TEXT_MAX} tegn (SAF-T-grense)",
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )
            continue
        row_desc = description or (
            f"{supplier_name}, {entry_type.label}" if supplier_name else entry_type.label
        )
        if (
            supplier_name
            and supplier_name.lower() not in row_desc.lower()
            and payment_mode == "betalt"
        ):
            voucher_desc = f"{supplier_name}: {row_desc}"[:255]
        else:
            voucher_desc = row_desc[:255]

        if dry_run:
            # Verify company has rate for tax_code on expense_date.
            try:
                db_tax = await ledger_service._resolve_tax_code(db, company, tax_code)
                posting.rate_on(db_tax, expense_date)
            except (LedgerError, posting.PostingError) as err:
                error_count += 1
                outcomes.append(
                    _make_error(
                        str(err),
                        exp_date=expense_date,
                        d_date=due_date,
                        cat=entry_type,
                        acct=effective_account,
                        t_code=tax_code,
                        mode_val=payment_mode,
                    )
                )
                continue

            if matched_supplier is not None:
                party_action = "existing"
            elif supplier_name and create_missing_parties:
                party_action = "will_create"
            else:
                party_action = "none"

            valid_count += 1
            grand_net += preview_net
            grand_vat += preview_vat
            grand_gross += gross_amount
            outcomes.append(
                ExpenseImportOutcome(
                    row_number=idx,
                    expense_date=expense_date,
                    due_date=due_date,
                    invoice_number=resolved_inv_no,
                    supplier_name=matched_supplier.name if matched_supplier else supplier_name,
                    party_action=party_action,
                    description=row_desc[:255],
                    category_code=entry_type.code,
                    category_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    currency=currency,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    payment_mode=payment_mode,
                    status="preview",
                    message=(
                        "klar for bokføring (betalt)"
                        if payment_mode == "betalt"
                        else "klar for leverandørfaktura (2400)"
                    ),
                )
            )
            continue

        # Book inside a per-row savepoint.
        created_supplier_in_sp: Party | None = None
        try:
            async with db.begin_nested():
                supplier = matched_supplier
                if supplier is None and supplier_name and create_missing_parties:
                    supplier = await party_service.create_party(
                        db,
                        company=company,
                        party_type=PartyType.LEVERANDOR,
                        name=supplier_name,
                        orgnr=cleaned_orgnr,
                    )
                    created_supplier_in_sp = supplier
                    party_action = "created"
                elif supplier is not None:
                    party_action = "existing"
                else:
                    party_action = "none"

                if payment_mode == "betalt":
                    tx = await ledger_service.record_cash_flow(
                        db,
                        company=company,
                        type_code=entry_type.code,
                        occurred_on=expense_date,
                        gross_amount=gross_amount,
                        description=voucher_desc,
                        tax_code=tax_code,
                        payment_method=_parse_payment_method(raw_method),
                        party_pk=supplier.id if supplier is not None else None,
                        created_by_user_id=created_by_user_id,
                        account_number=account_override,
                    )
                    voucher_id = tx.id
                    voucher_no = tx.transaction_id
                    sup_inv_id: int | None = None
                    outcome_status = "booked_paid"
                    outcome_msg = f"bokført som betalt (bilag {voucher_no})"
                else:
                    assert supplier is not None  # noqa: S101 - enforced above
                    assert due_date is not None  # noqa: S101 - defaulted above
                    assert resolved_inv_no is not None  # noqa: S101 - defaulted above
                    sup_inv = await leverandor_service.register_supplier_invoice(
                        db,
                        company=company,
                        party_id=supplier.id,
                        invoice_number=resolved_inv_no,
                        invoice_date=expense_date,
                        due_date=due_date,
                        lines=[
                            SupplierInvoiceLineInput(
                                type_code=entry_type.code,
                                gross_amount=gross_amount,
                                tax_code=tax_code,
                                account_number=account_override,
                                description=row_desc[:255],
                            )
                        ],
                        description=voucher_desc,
                        currency=currency,
                        created_by_user_id=created_by_user_id,
                    )
                    voucher_id = sup_inv.transaction_pk
                    voucher_no = sup_inv.transaction.transaction_id
                    sup_inv_id = sup_inv.id
                    outcome_status = "registered_unpaid"
                    outcome_msg = f"registrert ubetalt på 2400 (bilag {voucher_no})"

            if created_supplier_in_sp is not None:
                if created_supplier_in_sp.orgnr:
                    supp_by_orgnr[created_supplier_in_sp.orgnr] = created_supplier_in_sp
                supp_by_name[_name_key(created_supplier_in_sp.name)] = created_supplier_in_sp

            valid_count += 1
            if payment_mode == "betalt":
                booked_paid_count += 1
            else:
                registered_unpaid_count += 1
            grand_net += preview_net
            grand_vat += preview_vat
            grand_gross += gross_amount

            outcomes.append(
                ExpenseImportOutcome(
                    row_number=idx,
                    expense_date=expense_date,
                    due_date=due_date,
                    invoice_number=resolved_inv_no,
                    supplier_name=supplier.name if supplier is not None else supplier_name,
                    party_action=party_action,
                    description=row_desc[:255],
                    category_code=entry_type.code,
                    category_label=entry_type.label,
                    account_number=effective_account,
                    tax_code=tax_code,
                    currency=currency,
                    net_amount=preview_net,
                    vat_amount=preview_vat,
                    gross_amount=gross_amount,
                    payment_mode=payment_mode,
                    status=outcome_status,
                    message=outcome_msg,
                    voucher_id=voucher_id,
                    voucher_no=voucher_no,
                    supplier_invoice_id=sup_inv_id,
                )
            )
        except (LeverandorError, FakturaError, LedgerError, posting.PostingError) as err:
            error_count += 1
            outcomes.append(
                _make_error(
                    str(err),
                    exp_date=expense_date,
                    d_date=due_date,
                    cat=entry_type,
                    acct=effective_account,
                    t_code=tax_code,
                    mode_val=payment_mode,
                )
            )

    return ExpenseSpreadsheetImportResult(
        dry_run=dry_run,
        default_status=default_status,
        total_rows=len(rows),
        valid_count=valid_count,
        booked_paid_count=booked_paid_count,
        registered_unpaid_count=registered_unpaid_count,
        error_count=error_count,
        total_net=grand_net,
        total_vat=grand_vat,
        total_gross=grand_gross,
        rows=tuple(outcomes),
    )


# --- 3. Downloadable CSV Templates ----------------------------------------------


def sales_invoices_template_csv(*, vat_registered: bool = True, year: int = 2026) -> bytes:
    """Return a clean UTF-8 BOM semicolon CSV template with Norwegian headers and 2 example rows."""
    mva = "25%" if vat_registered else "0%"
    lines = [
        "Fakturanr;Kunde;Orgnr;Adresse;Postnr;Poststed;Fakturadato;Forfallsdato;"
        "Beskrivelse;Antall;Enhetspris;MVA;Betalt_dato",
        f"1001;Eksempel Kunde AS;;Storgata 1;0150;Oslo;{year}-01-15;{year}-01-29;"
        f"Rådgivning og oppsett;5;1200,00;{mva};{year}-01-25",
        f"1002;Nordlys Design AS;;Bryggen 10;5003;Bergen;{year}-02-01;{year}-02-15;"
        f"Månedlig oppfølging;1;4500,00;{mva};",
    ]
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")


def expenses_template_csv(*, vat_registered: bool = True, year: int = 2026) -> bytes:
    """Return a clean UTF-8 BOM semicolon CSV template for expenses & unpaid supplier bills."""
    mva = "25%" if vat_registered else "0%"
    lines = [
        "Dato;Forfallsdato;Fakturanr;Leverandør;Kategori;Beskrivelse;Beløp;MVA;Status",
        f"{year}-01-15;;KV-101;Skyhost AS;Programvare;Månedlig serverleie;1250,00;{mva};betalt",
        f"{year}-01-20;{year}-02-03;F-8821;Kontorrekvisita AS;Kontorrekvisita;"
        f"Papir og rekvisita;625,00;{mva};ubetalt",
    ]
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")

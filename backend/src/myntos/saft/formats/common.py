"""Shared primitives for multi-program accounting export parsers and auto-detection.

Every accounting program in Norway and abroad formats dates, decimal amounts,
headers, account numbers, and software identifiers slightly differently. Keeping
those normalizers and the canonical accounting-program catalogue in one module
means the auto-detector (:mod:`myntos.saft.detect`), the format converters
(:mod:`myntos.saft.formats`), the saldobalanse reader, and the bulk migration
endpoints all agree on program names, date formats, and exact ``Decimal`` money.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.saft.errors import InvalidSaftFileError

ZERO = Decimal("0.00")
ORE = Decimal("0.01")
MAX_CSV_ROWS = 300_000
_MIN_YEAR = 1900
_MAX_YEAR = 2100
_MAX_AMOUNT_EXPONENT = 15

_SPACES_RE = re.compile(r"[\s\u00a0\u2009\u202f]+")
_DIGITS_RE = re.compile(r"\D")
_ISO_DATE_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s].*)?$")
_COMPACT_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_NO_DATE_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})$")
_SLASH_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")
_TEXT_MONTH_RE = re.compile(r"^(\d{1,2})[\s.-]+([A-Za-zæøåÆØÅ]{3,12})[\s.,-]+(\d{2,4})$")

_MONTH_NAMES: dict[str, int] = {
    "jan": 1,
    "januar": 1,
    "january": 1,
    "feb": 2,
    "februar": 2,
    "february": 2,
    "mar": 3,
    "mars": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "mai": 5,
    "may": 5,
    "jun": 6,
    "juni": 6,
    "june": 6,
    "jul": 7,
    "juli": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "okt": 10,
    "oct": 10,
    "oktober": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "des": 12,
    "dec": 12,
    "desember": 12,
    "december": 12,
}


@dataclass(frozen=True)
class AccountingProgram:
    """Canonical metadata for a supported accounting program."""

    slug: str
    name: str
    region: str  # "NO" | "NORDIC" | "INTL"
    #: Supported export format codes (ordered by recommendation).
    supported_formats: tuple[str, ...]
    #: Lowercase substrings matched against SAF-T SoftwareID / SoftwareCompanyName / SIE #PROGRAM.
    software_tokens: tuple[str, ...]
    #: Lowercase substrings matched against filenames (only when unambiguous).
    filename_tokens: tuple[str, ...] = ()
    #: How to export from this program, in Norwegian bokmål.
    export_hint: str = ""


#: Canonical registry of normal Norwegian, Nordic, and international accounting programs.
#: Ordered specifically so product-specific tokens (e.g. "visma eaccounting", "dnb regnskap")
#: match before broad vendor tokens ("visma", "unimicro").
PROGRAMS: tuple[AccountingProgram, ...] = (
    AccountingProgram(
        slug="kronel",
        name="Kronel",
        region="NO",
        supported_formats=(
            "kronel_dump",
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_csv",
            "saldobalanse_csv",
            "parties_csv",
            "products_csv",
        ),
        software_tokens=("kronel",),
        filename_tokens=("kronel-dump", "kronel_arkiv", "kronel-"),
        export_hint=(
            "Eksport og SAF-T → Last ned full regnskapsdump (kronel-dump-*.zip) med alle bilag, "
            "PDF-er, bilder, fakturaer og hovedbok."
        ),
    ),
    AccountingProgram(
        slug="myntos-dump",
        name="Myntos (regnskapsdump)",
        region="NO",
        supported_formats=(
            "myntos_dump",
            "complete_export_zip",
            "saft_zip",
            "saft_xml",
        ),
        software_tokens=("myntos",),
        filename_tokens=("myntos-dump", "myntos-eksport"),
        export_hint=(
            "SAF-T og eksport → Last ned regnskapsdump (myntos-dump-*.zip) med alle bilag, "
            "PDF-er, bilder, fakturaer og hovedbok."
        ),
    ),
    AccountingProgram(
        slug="tripletex",
        name="Tripletex",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "tripletex_csv_dump",
            "voucher_printout_pdf",
            "gbat10",
            "journal_csv",
            "journal_xlsx",
            "saldobalanse_csv",
            "saldobalanse_xlsx",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
            "bilag_zip",
        ),
        software_tokens=("tripletex",),
        filename_tokens=("tripletex",),
        export_hint=(
            "Regnskap → Kontoplan → Regnskapseksport (SAF-T), Regnskap → Årsregnskap (ZIP), "
            "eller Bilag → Bilagsoversikt → Skriv ut valgte bilag (PDF)."
        ),
    ),
    AccountingProgram(
        slug="fiken",
        name="Fiken",
        region="NO",
        supported_formats=(
            "complete_export_zip",
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("fiken",),
        filename_tokens=(
            "fiken-komplett",
            "fiken-bilag",
            "fiken-dokumenter",
            "fiken-regnskap",
            "fiken-",
        ),
        export_hint=(
            "Foretak → Eksport av regnskap: Komplett eksport (fiken-komplett-*.zip) eller "
            "SAF-T per regnskapsår."
        ),
    ),
    AccountingProgram(
        slug="poweroffice-go",
        name="PowerOffice Go",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_xlsx",
            "parties_csv",
            "products_xlsx",
            "products_csv",
        ),
        software_tokens=("poweroffice",),
        filename_tokens=("poweroffice",),
        export_hint=(
            "Innstillinger → Regnskap → Eksport (SAF-T Regnskap og bilags-PDF ZIP), eller "
            "Del-knappen på Hovedbok, Saldobalanse, Kunder og Produkter."
        ),
    ),
    AccountingProgram(
        slug="conta",
        name="Conta",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("conta",),
        filename_tokens=("conta-", "conta_"),
        export_hint=(
            "Regnskapsrapporter → Til Skatteetaten → Eksporter regnskapsdata (SAF-T), "
            "samt bilagsarkiv."
        ),
    ),
    AccountingProgram(
        slug="visma-eaccounting",
        name="Visma eAccounting (Spiris)",
        region="NO",
        supported_formats=(
            "complete_export_zip",
            "saft_zip",
            "saft_xml",
            "sie4",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("eaccounting", "spiris", "visma eaccounting"),
        filename_tokens=("eaccounting", "spiris"),
        export_hint=(
            "Innstillinger → Import og eksport: «Eksport av firma og regnskapsdata» (ZIP med "
            "SAF-T og vedlegg), «Eksporter SAF-T-fil», eller SIE4."
        ),
    ),
    AccountingProgram(
        slug="visma-business",
        name="Visma Business / Global / .net / Mamut",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "gbat10",
            "sie4",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=(
            "visma business",
            "visma global",
            "visma.net",
            "vismanet",
            "mamut",
            "visma finale",
            "visma software",
        ),
        filename_tokens=("visma-business", "visma_business", "mamut", "gbat10"),
        export_hint=(
            "SAF-T Regnskap (XML/ZIP), GBAT10-fil, SIE4, eller hovedbok/saldobalanse som CSV/Excel."
        ),
    ),
    AccountingProgram(
        slug="dnb-regnskap",
        name="DNB Regnskap",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("dnb regnskap", "dnb_regnskap", "dnb"),
        filename_tokens=("dnb-regnskap", "dnb_regnskap"),
        export_hint=(
            "Innstillinger → Importsentral → SAF-T eksport (Unimicro-plattformen), "
            "samt bilag/CSV/Excel."
        ),
    ),
    AccountingProgram(
        slug="sparebank1-regnskap",
        name="SpareBank 1 Regnskap",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("sparebank 1", "sparebank1", "sb1 regnskap"),
        filename_tokens=("sparebank1", "sb1-regnskap"),
        export_hint=(
            "Innstillinger → Importsentral → SAF-T eksport (Unimicro-plattformen), "
            "samt bilag/CSV/Excel."
        ),
    ),
    AccountingProgram(
        slug="uni-economy",
        name="Uni Economy (Unimicro)",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("unimicro", "uni economy", "uni v3", "soft rig"),
        filename_tokens=("unimicro", "uni-economy", "unieconomy"),
        export_hint=(
            "Innstillinger → Importsentral → Eksport SAF-T, samt bilag og rapporter som Excel/CSV."
        ),
    ),
    AccountingProgram(
        slug="24sevenoffice",
        name="24SevenOffice / Finago",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "sie4",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("24sevenoffice", "finago", "accountor", "procountor"),
        filename_tokens=("24sevenoffice", "finago"),
        export_hint=(
            "Administrasjon → Import/Eksport → Eksporter SAF-T, SIE4 eller CSV/Excel-rådata."
        ),
    ),
    AccountingProgram(
        slug="duett",
        name="Duett",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "gbat10",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("duett",),
        filename_tokens=("duett",),
        export_hint=(
            "Meny → Regnskap og årsoppgjør → SAF-T eksport, GBAT10 eller eksport av bilagsbilder."
        ),
    ),
    AccountingProgram(
        slug="xledger",
        name="Xledger",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "bilag_zip",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("xledger",),
        filename_tokens=("xledger",),
        export_hint=(
            "Økonomi → Serverjobber → SAF-T eksport, eller hovedbok/saldobalanse i Excel/CSV."
        ),
    ),
    AccountingProgram(
        slug="luca-regnskap",
        name="Luca Regnskap",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "bilag_zip",
            "parties_xlsx",
            "parties_csv",
            "products_xlsx",
            "products_csv",
        ),
        software_tokens=("luca",),
        filename_tokens=("luca-", "luca_"),
        export_hint=(
            "Innstillinger → Eksporter data: SAF-T, fullstendig Excel-fil eller bilagsarkiv (ZIP)."
        ),
    ),
    AccountingProgram(
        slug="systima",
        name="Systima",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "gbat10",
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "bilag_zip",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("systima",),
        filename_tokens=("systima",),
        export_hint="Hovedbok → Rapporter → Hovedbok → Last ned SAF-T, GBAT10 eller Excel/CSV.",
    ),
    AccountingProgram(
        slug="agro-okonomi",
        name="Agro Økonomi / Matrix / Centiga",
        region="NO",
        supported_formats=(
            "saft_zip",
            "saft_xml",
            "gbat10",
            "journal_csv",
            "journal_xlsx",
            "saldobalanse_csv",
            "saldobalanse_xlsx",
            "bilag_zip",
            "parties_csv",
            "products_csv",
        ),
        software_tokens=("agro", "matrix", "centiga", "datax", "sendregning"),
        filename_tokens=("agro", "matrix", "centiga"),
        export_hint="SAF-T Regnskap, GBAT10-eksport, eller saldobalanse/hovedbok i CSV/Excel.",
    ),
    AccountingProgram(
        slug="fortnox",
        name="Fortnox / Bokio / Björn Lundén (SIE4)",
        region="NORDIC",
        supported_formats=(
            "sie4",
            "journal_csv",
            "journal_xlsx",
            "saldobalanse_csv",
            "saldobalanse_xlsx",
            "parties_csv",
            "products_csv",
        ),
        software_tokens=(
            "fortnox",
            "bokio",
            "björn lundén",
            "bl administration",
            "hogia",
            "pe accounting",
        ),
        filename_tokens=("fortnox", "bokio"),
        export_hint="Eksporter SIE4-fil (.se) for hvert regnskapsår, samt kunde- og produktlister.",
    ),
    AccountingProgram(
        slug="xero",
        name="Xero",
        region="INTL",
        supported_formats=(
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("xero",),
        filename_tokens=("xero",),
        export_hint=(
            "Accounting → Reports → Account Transactions / Trial Balance (Excel/CSV), "
            "Contacts → Export, Products and services → Export."
        ),
    ),
    AccountingProgram(
        slug="quickbooks",
        name="QuickBooks Online / Desktop",
        region="INTL",
        supported_formats=(
            "journal_xlsx",
            "journal_csv",
            "saldobalanse_xlsx",
            "saldobalanse_csv",
            "parties_csv",
            "parties_xlsx",
            "products_csv",
            "products_xlsx",
        ),
        software_tokens=("quickbooks", "intuit"),
        filename_tokens=("quickbooks", "qbo_"),
        export_hint=(
            "Reports → General Ledger / Trial Balance (Export to Excel/CSV), "
            "Customers/Vendors og Products & Services som Excel/CSV."
        ),
    ),
)

PROGRAMS_BY_SLUG: dict[str, AccountingProgram] = {p.slug: p for p in PROGRAMS}


def identify_program(
    *,
    software: str | None = None,
    software_id: str | None = None,
    filename: str | None = None,
) -> AccountingProgram | None:
    """Identify the canonical accounting program from metadata strings or filename.

    Checks ``software_id`` before ``software`` so product-level identifiers
    (e.g. ``SoftwareID="Visma eAccounting"`` or ``"DNB Regnskap"``) win over
    shared vendor names (``"Visma Software AS"``, ``"Unimicro AS"``).
    """
    candidates = [
        (software_id or "").strip().lower(),
        (software or "").strip().lower(),
    ]
    for text in candidates:
        if not text:
            continue
        for prog in PROGRAMS:
            if any(token in text for token in prog.software_tokens):
                return prog
    if filename:
        lower = filename.rsplit("/", 1)[-1].lower()
        for prog in PROGRAMS:
            if any(token in lower for token in prog.filename_tokens):
                return prog
    return None


def decode_text_bytes(raw: bytes, *, prefer_cp437: bool = False) -> str:
    """Decode uploaded accounting text bytes without silent mojibake."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    encodings = ("cp437", "utf-8", "cp1252") if prefer_cp437 else ("utf-8-sig", "cp1252", "latin-1")
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def detect_delimiter(text: str) -> str:
    """Pick the CSV delimiter from the first non-empty lines (preferring ``;``)."""
    lines = [line for line in text.splitlines()[:25] if line.strip()]
    if not lines:
        return ";"
    # Score delimiters across the candidate lines; header rows have consistent column counts.
    best_delim = ";"
    best_score = -1
    for delim in (";", "\t", ","):
        counts = [line.count(delim) for line in lines[:10]]
        non_zero = [c for c in counts if c > 0]
        if not non_zero:
            continue
        # Prefer delimiters that appear multiple times consistently; give ';' a slight edge
        # over ',' because Norwegian amounts contain decimal commas.
        max_c = max(non_zero)
        score = max_c * 10 + len(non_zero) * 3 + (2 if delim == ";" else 1 if delim == "\t" else 0)
        if score > best_score:
            best_score = score
            best_delim = delim
    return best_delim


def parse_csv_matrix(raw: bytes) -> list[list[str]]:
    """Parse raw CSV bytes into a list of non-empty stripped cell rows."""
    text = decode_text_bytes(raw)
    delimiter = detect_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[list[str]] = []
    try:
        for row in reader:
            cleaned = [cell.strip() for cell in row]
            if any(cleaned):
                if len(rows) >= MAX_CSV_ROWS:
                    raise InvalidSaftFileError(
                        f"CSV-filen har mer enn {MAX_CSV_ROWS} rader og kan ikke leses her"
                    )
                rows.append(cleaned)
    except csv.Error as error:
        raise InvalidSaftFileError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error
    return rows


def normalize_header(header: str) -> str:
    """Normalize a column header to ASCII-safe lowercase snake_case."""
    cleaned = header.strip().lower().lstrip("\ufeff")
    cleaned = (
        cleaned.replace("æ", "ae")
        .replace("ø", "o")
        .replace("å", "a")
        .replace("ä", "a")
        .replace("ö", "o")
        .replace("-", "_")
        .replace("/", "_")
        .replace(" ", "_")
        .replace(".", "")
        .replace("*", "")
        .replace("(", "")
        .replace(")", "")
    )
    return re.sub(r"_+", "_", cleaned).strip("_")


def parse_amount(raw: str) -> Decimal | None:
    """Parse Norwegian, Nordic, or English accounting amounts into exact ``Decimal``.

    Handles ``1 234,56``, ``-1.234,56``, ``(1,234.56)``, ``1234.56-``, non-breaking
    and thin spaces, and Unicode minus signs. Returns ``None`` for empty or
    unparseable values; never touches float.
    """
    text = _SPACES_RE.sub("", raw.strip()).replace("\u2212", "-")
    # Strip trailing/leading currency symbols/codes like "kr", "NOK", "$", "£", "€"
    text = re.sub(r"^(?:NOK|SEK|DKK|EUR|USD|GBP|kr\.?|[€$£])", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:NOK|SEK|DKK|EUR|USD|GBP|kr\.?|[€$£])$", "", text, flags=re.IGNORECASE)
    text = text.strip()
    if not text or text in {"-", "\u2014", "\u2013"}:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    if text.endswith("-"):
        negative, text = True, text[:-1].strip()
    if text.startswith("-"):
        negative, text = not negative, text[1:].strip()
    elif text.startswith("+"):
        text = text[1:].strip()
    if not text:
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        if text.count(",") > 1:
            # Multiple commas with 3-digit groups -> thousands separators (e.g. 1,234,567)
            if re.fullmatch(r"\d{1,3}(?:,\d{3})+", text):
                text = text.replace(",", "")
            else:
                return None
        else:
            text = text.replace(",", ".")
    elif text.count(".") > 1:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
            text = text.replace(".", "")
        else:
            return None
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > _MAX_AMOUNT_EXPONENT:
        return None
    return -value if negative else value


def _checked_date(year: int, month: int, day: int) -> date | None:
    if not (_MIN_YEAR <= year <= _MAX_YEAR):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date(raw: str, *, prefer_day_first: bool = True) -> date | None:
    """Parse ISO, Norwegian (DD.MM.YYYY), compact (YYYYMMDD), slash, or text-month dates."""
    text = raw.strip()
    if not text:
        return None
    m = _ISO_DATE_RE.match(text)
    if m is not None:
        return _checked_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _COMPACT_DATE_RE.match(text)
    if m is not None:
        return _checked_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _NO_DATE_RE.match(text)
    if m is not None:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000 if year < 70 else 1900
        return _checked_date(year, month, day)
    m = _SLASH_DATE_RE.match(text)
    if m is not None:
        a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000 if year < 70 else 1900
        if a > 12:
            day, month = a, b
        elif b > 12:
            month, day = a, b
        elif prefer_day_first:
            day, month = a, b
        else:
            month, day = a, b
        return _checked_date(year, month, day)
    m = _TEXT_MONTH_RE.match(text)
    if m is not None:
        day = int(m.group(1))
        month_opt = _MONTH_NAMES.get(m.group(2).lower())
        year = int(m.group(3))
        if year < 100:
            year += 2000 if year < 70 else 1900
        if month_opt is not None:
            return _checked_date(year, month_opt, day)
    return None


def clean_orgnr(raw: str | None) -> str | None:
    """Extract a 9-digit Norwegian organisasjonsnummer or return None."""
    if not raw:
        return None
    digits = _DIGITS_RE.sub("", raw)
    return digits if len(digits) == 9 else None


def normalize_account_id(raw: str) -> str:
    """Normalize an account id like ``1570.10`` or ``1920 Bankinnskudd`` to digits."""
    text = raw.strip()
    if not text:
        return ""
    token = text.split(" ", 1)[0].strip()
    # Dotted sub-accounts like Tripletex's 1570.10 or 3041.20.512 -> 157010 / 304120512
    if re.fullmatch(r"\d{4}(?:\.\d+)+", token):
        return token.replace(".", "")
    # Dashed sub-accounts like 1920-01 -> 192001
    if re.fullmatch(r"\d{4}(?:-\d+)+", token):
        return token.replace("-", "")
    # Zero-padded 5+ digit Norwegian accounts like 01920 -> 1920
    if re.fullmatch(r"0+[1-8]\d{3}", token):
        return token.lstrip("0")
    return token


def normalize_vat_code(raw: str | None) -> str:
    """Normalize a standard Norwegian MVA code, stripping leading zeros on numeric codes."""
    if not raw:
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    # Strip prefixes like "MVA 3" or "Kode 1" -> "3" / "1"
    m = re.fullmatch(r"(?:mva|kode|vat)?[\s:-]*0*(\d{1,2})", cleaned, re.IGNORECASE)
    if m is not None:
        return m.group(1)
    # Strip leading zeros on pure numeric strings ("03" -> "3", "00" -> "0")
    if cleaned.isdigit():
        return cleaned.lstrip("0") or "0"
    return cleaned


def vat_rate_for_code(code: str) -> Decimal:
    """Standard percentage rate (e.g. ``Decimal('25.00')``) for a Norwegian standard VAT code."""
    norm = normalize_vat_code(code)
    known = TAX_CODES_BY_CODE.get(norm)
    if known is not None:
        return (known.rate * Decimal("100")).quantize(ORE)
    return ZERO


def infer_vat_code_from_rate(
    *, account_number: str, amount: Decimal, vat_amount: Decimal
) -> tuple[str, Decimal] | None:
    """Infer standard Norwegian VAT code and rate when only net amount and VAT amount exist."""
    if amount == ZERO or vat_amount == ZERO:
        return None
    ratio = (abs(vat_amount) / abs(amount) * Decimal("100")).quantize(Decimal("0.1"))
    is_sale = account_number.startswith("3") or (
        not account_number.startswith(("4", "5", "6", "7")) and amount < ZERO
    )
    if Decimal("24.5") <= ratio <= Decimal("25.5"):
        return ("3" if is_sale else "1"), Decimal("25.00")
    if Decimal("14.5") <= ratio <= Decimal("15.5"):
        return ("31" if is_sale else "11"), Decimal("15.00")
    if Decimal("11.5") <= ratio <= Decimal("12.5"):
        return ("33" if is_sale else "13"), Decimal("12.00")
    if Decimal("10.8") <= ratio <= Decimal("11.4"):
        return ("32" if is_sale else "12"), Decimal("11.11")
    return None


__all__ = [
    "ORE",
    "PROGRAMS",
    "PROGRAMS_BY_SLUG",
    "ZERO",
    "AccountingProgram",
    "clean_orgnr",
    "decode_text_bytes",
    "detect_delimiter",
    "identify_program",
    "infer_vat_code_from_rate",
    "normalize_account_id",
    "normalize_header",
    "normalize_vat_code",
    "parse_amount",
    "parse_csv_matrix",
    "parse_date",
    "vat_rate_for_code",
]

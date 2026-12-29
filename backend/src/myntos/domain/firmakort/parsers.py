"""Deterministic CSV parser for Norwegian & international corporate card statements.

Auto-detects exports from Eurocard, Mastercard, Visa, Pleo, Mynt, and generic
Norwegian bank/credit card CSV statements using pure Python standard library
modules (``csv``, ``decimal``, ``datetime``, ``hashlib``):

- Decodes UTF-8 (with or without BOM), Windows-1252, and Latin-1 cleanly.
- Auto-detects ``;``, ``,``, or tab delimiters and skips leading metadata lines.
- Parses both Norwegian (``1 234,50``, ``1.234,50``, Unicode minus U+2212) and
  English (``1234.50``, ``1,234.50``) decimal numbers into exact :class:`Decimal`.
- Parses ISO (``2026-03-14``, ISO timestamps) and Norwegian (``14.03.2026``,
  ``14/03/2026``) dates.
- Computes deterministic SHA-256 ``dedup_hash`` values with intra-statement
  occurrence indexing so two identical real purchases on the same day both
  import cleanly while re-uploading the same statement skips duplicates 100 %.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from myntos.domain.firmakort.errors import InvalidCardStatementError
from myntos.domain.firmakort.models import CardIssuer

ZERO = Decimal("0.00")
ORE = Decimal("0.01")
MAX_CARD_CSV_BYTES = 5 * 1024 * 1024
MAX_CARD_CSV_ROWS = 10_000
MAX_CARD_CSV_COLUMNS = 200

_SPACE_CHARS = re.compile(r"[\s\u00a0\u2009\u202f]+")
_LINE_BREAK_OR_TAB = re.compile(r"\r\n|[\n\r\t\x0b\x0c\u0085\u2028\u2029]")
_CTRL_AND_BIDI_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_FORMULA_PREFIXES = ("=", "+", "-", "@")
_MAX_AMOUNT_TEXT_LEN = 64
_CURRENCY_PREFIX = re.compile(
    r"^(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF|PLN|CAD|AUD|JPY|ISK|[€$£])\s*",
    re.IGNORECASE,
)
_CURRENCY_SUFFIX = re.compile(
    r"(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF|PLN|CAD|AUD|JPY|ISK|[€$£])$",
    re.IGNORECASE,
)
_INLINE_CURRENCY_PREFIX = re.compile(
    r"^\s*(?:([€$£])|(KR\.?|NOK|EUR|USD|GBP|SEK|DKK|CHF|PLN|CAD|AUD|JPY|ISK)(?=\s|\d))",
    re.IGNORECASE,
)
_INLINE_CURRENCY_SUFFIX = re.compile(
    r"(?:([€$£])|(?:\b|(?<=\d))(KR\.?|NOK|EUR|USD|GBP|SEK|DKK|CHF|PLN|CAD|AUD|JPY|ISK))\s*$",
    re.IGNORECASE,
)
_SYMBOL_TO_CURRENCY: dict[str, str] = {"€": "EUR", "$": "USD", "£": "GBP"}
_NOK_HEADER_TOKENS = frozenset({"nok", "kr", "kroner"})
_SETTLED_AMOUNT_HEADERS = frozenset(
    {"billing_amount", "settled_amount", "accounting_amount", "belastet"}
)
_ORIGINAL_CURRENCY_HEADERS = frozenset(
    {"original_currency", "orig_currency", "opprinnelig_valuta", "transaksjonsvaluta"}
)
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$")
_NO_DATE = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?:\s.*)?$")
_ISO_CURRENCY = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class ParsedCardRow:
    """One normalized transaction row extracted from a corporate card CSV."""

    row_number: int
    tx_date: date
    merchant: str
    description: str
    amount: Decimal
    currency: str
    foreign_amount: Decimal | None
    receipt_missing: bool
    dedup_hash: str
    amount_is_nok: bool = True


@dataclass(frozen=True)
class ParsedCardStatement:
    """Result of parsing a corporate card CSV statement."""

    detected_issuer: CardIssuer
    rows: tuple[ParsedCardRow, ...]
    warnings: tuple[str, ...]


# --- Header normalization & column candidates -----------------------------------


def _normalise_header(name: str) -> str:
    cleaned = name.strip().lstrip("\ufeff").lower()
    cleaned = (
        cleaned.replace("ø", "o")
        .replace("æ", "ae")
        .replace("å", "aa")
        .replace("ö", "o")
        .replace("ä", "a")
        .replace("-", "_")
        .replace("/", "_")
        .replace(".", "_")
        .replace("(", "")
        .replace(")", "")
    )
    cleaned = re.sub(r"\s+", "_", cleaned)
    return re.sub(r"_+", "_", cleaned).strip("_")


_DATE_HEADERS = (
    "kjopsdato",
    "kjoepdato",
    "transaksjonsdato",
    "transaction_date",
    "purchased_at",
    "purchase_date",
    "bokforingsdato",
    "bokforing_dato",
    "posting_date",
    "rentedato",
    "dato",
    "date",
)

_MERCHANT_HEADERS = (
    "brukersted",
    "merchant",
    "merchant_name",
    "supplier",
    "leverandor",
    "salgssted",
    "utsalgssted",
    "sted",
    "spesifikasjon",
    "beskrivelse",
    "forklaring",
    "tekst",
    "description",
    "name",
)

_DESC_HEADERS = (
    "beskrivelse",
    "forklaring",
    "tekst",
    "description",
    "note",
    "notes",
    "kommentar",
    "spesifikasjon",
    "category",
    "kategori",
    "melding",
    "detaljer",
)

_EXPLICIT_NOK_AMOUNT_HEADERS = frozenset(
    {
        "belop_nok",
        "belop_i_nok",
        "belop_kr",
        "amount_nok",
        "nok",
    }
)

_AMOUNT_HEADERS = (
    "belop_nok",
    "belop_i_nok",
    "belop_kr",
    "amount_nok",
    "billing_amount",
    "settled_amount",
    "accounting_amount",
    "belop",
    "amount",
    "sum",
    "belastet",
    "nok",
)

_BILLING_CURRENCY_HEADERS = (
    "billing_currency",
    "settled_currency",
    "accounting_currency",
    "kontovaluta",
    "fakturavaluta",
)

_DEBIT_HEADERS = (
    "ut_fra_konto",
    "ut",
    "debet",
    "debit",
    "belastet",
    "utgift",
    "kjop",
)

_CREDIT_HEADERS = (
    "inn_pa_konto",
    "inn_paa_konto",
    "inn",
    "kredit",
    "credit",
    "kreditert",
    "refusjon",
)

_FOREIGN_AMOUNT_HEADERS = (
    "utenlandsk_belop",
    "originalt_belop",
    "original_amount",
    "foreign_amount",
    "valutabelop",
    "belop_i_valuta",
    "transaksjonsbelop",
)

_CURRENCY_HEADERS = (
    "valuta",
    "currency",
    "original_currency",
    "valutakode",
    "currency_code",
    "orig_currency",
)

_RECEIPT_HEADERS = (
    "kvittering",
    "receipt",
    "has_receipt",
    "receipt_attached",
    "vedlegg",
)

_CARD_NO_HEADERS = (
    "kortnummer",
    "card_number",
    "card",
    "kort",
)


def _decode_bytes(content: bytes) -> str:
    if not content or not content.strip():
        raise InvalidCardStatementError("CSV-filen er tom")
    if len(content) > MAX_CARD_CSV_BYTES:
        raise InvalidCardStatementError("CSV-filen er for stor (maks 5 MB)")
    if b"\x00" in content:
        raise InvalidCardStatementError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise InvalidCardStatementError("Kunne ikke lese tegnsettet i CSV-filen (bruk UTF-8 eller CSV)")


def detect_csv_delimiter(line: str) -> str:
    """Pick the most frequent CSV delimiter among ``;``, ``,``, and ``\\t`` (default ``;``)."""
    candidates = [";", ",", "\t"]
    counts = {sep: line.count(sep) for sep in candidates}
    best = max(candidates, key=lambda sep: counts[sep])
    return best if counts[best] > 0 else ";"


def _looks_like_header(cells: list[str]) -> bool:
    norm = {_normalise_header(c) for c in cells if c.strip()}
    has_date = any(h in norm for h in _DATE_HEADERS)
    has_money = any(h in norm for h in (*_AMOUNT_HEADERS, *_DEBIT_HEADERS, *_CREDIT_HEADERS))
    return has_date and has_money


def _find_header_and_rows(text: str) -> tuple[list[str], list[list[str]]]:
    if "\x00" in text:
        raise InvalidCardStatementError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    # Inspect only single candidate header lines (up to the first 12 non-empty
    # lines) before streaming the body so malformed or large files are never
    # materialized 12 times in memory before MAX_CARD_CSV_ROWS enforcement.
    stream = io.StringIO(text)
    header: list[str] | None = None
    chosen_sep = ";"
    non_empty_seen = 0
    while non_empty_seen < 12:
        raw_line = stream.readline()
        if not raw_line:
            break
        if not raw_line.strip():
            continue
        non_empty_seen += 1
        sep = detect_csv_delimiter(raw_line)
        try:
            candidate = next(csv.reader([raw_line], delimiter=sep), [])
        except csv.Error as error:
            raise InvalidCardStatementError(
                "CSV-filen er skadet eller har ugyldige anførselstegn"
            ) from error
        if len(candidate) > MAX_CARD_CSV_COLUMNS:
            raise InvalidCardStatementError(
                f"CSV-filen har for mange kolonner (maks {MAX_CARD_CSV_COLUMNS})"
            )
        if candidate and _looks_like_header(candidate):
            header = candidate
            chosen_sep = sep
            break

    if non_empty_seen == 0:
        raise InvalidCardStatementError(
            "CSV-filen må inneholde overskriftsrad og minst en transaksjonslinje"
        )
    if header is None:
        if non_empty_seen < 2:
            raise InvalidCardStatementError(
                "CSV-filen må inneholde overskriftsrad og minst en transaksjonslinje"
            )
        raise InvalidCardStatementError(
            "Fant ikke gjenkjennbare kolonner for dato og beløp i CSV-filen. "
            "Støtter blant annet Eurocard, Mastercard, Visa, Pleo, Mynt og norske kortutskrifter."
        )

    rows: list[list[str]] = []
    try:
        for row in csv.reader(stream, delimiter=chosen_sep):
            if not row or not any(cell.strip() for cell in row):
                continue
            if len(rows) >= MAX_CARD_CSV_ROWS:
                raise InvalidCardStatementError(
                    f"CSV-filen inneholder mer enn {MAX_CARD_CSV_ROWS} rader. Del opp filen i "
                    "mindre perioder før import"
                )
            rows.append(row)
    except csv.Error as error:
        raise InvalidCardStatementError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error

    if not rows:
        raise InvalidCardStatementError(
            "CSV-filen må inneholde overskriftsrad og minst en transaksjonslinje"
        )
    return header, rows


def _detect_issuer(norm_headers: set[str], raw_text_head: str) -> CardIssuer:
    head_lower = raw_text_head.lower()
    if "pleo" in head_lower or (
        {"purchased_at", "supplier"} <= norm_headers
        or {"merchant", "receipt", "note"} <= norm_headers
    ):
        return CardIssuer.PLEO
    if "mynt" in head_lower or {"transaction_date", "billing_amount"} <= norm_headers:
        return CardIssuer.MYNT
    if "eurocard" in head_lower or (
        "kjopsdato" in norm_headers
        and ("brukersted" in norm_headers or "spesifikasjon" in norm_headers)
    ):
        return CardIssuer.EUROCARD
    if "mastercard" in head_lower:
        return CardIssuer.MASTERCARD
    if "visa" in head_lower:
        return CardIssuer.VISA
    if "ut_fra_konto" in norm_headers or "bokforingsdato" in norm_headers:
        return CardIssuer.VISA
    return CardIssuer.ANNET


def _parse_date(raw: str) -> date | None:
    text = raw.strip()
    if not text:
        return None
    m_iso = _ISO_DATE.match(text)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            return None
    m_no = _NO_DATE.match(text)
    if m_no:
        day = int(m_no.group(1))
        month = int(m_no.group(2))
        year = int(m_no.group(3))
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            return None
    for fmt in ("%d %b %Y", "%b %d, %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_decimal_amount(raw: str) -> Decimal | None:
    """Parse Norwegian or English formatted decimal string into quantized :class:`Decimal`."""
    text = raw.strip()
    if not text or len(text) > _MAX_AMOUNT_TEXT_LEN or text in ("-", "--", "N/A", "null"):
        return None
    text = text.replace("\u2212", "-").replace("\u2013", "-")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    text = _CURRENCY_PREFIX.sub("", text).strip()
    text = _CURRENCY_SUFFIX.sub("", text).strip()
    text = _SPACE_CHARS.sub("", text)
    if not text:
        return None
    if text.startswith("-"):
        negative = not negative
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]

    # Determine decimal separator:
    # - Both ',' and '.' present: whichever comes last is the decimal separator.
    # - Only ',' present: comma is decimal separator (Norwegian standard) unless
    #   it's clearly a 3-digit English thousands separator like "1,250" with >1 commas
    #   or exactly 3 trailing digits after single comma when no decimals? In Norwegian
    #   CSV "1,50" / "100,00" has 1-2 digits after comma; "1,234" could be English 1234.
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        if re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+", text):
            # Strict English thousands grouping without decimals (e.g. "1,250", "1,234,567").
            text = text.replace(",", "")
        elif text.count(",") == 1:
            parts = text.split(",")
            if parts[0].isdigit() and parts[1].isdigit() and len(parts[1]) >= 1:
                text = f"{parts[0]}.{parts[1]}"
            else:
                return None
        else:
            return None
    elif text.count(".") > 1:
        # European thousands grouping without decimals, e.g. "1.234.567".
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
            text = text.replace(".", "")
        else:
            return None

    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > 15:
        return None
    if negative:
        value = -value
    try:
        return value.quantize(ORE, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def _extract_inline_currency(raw: str) -> str | None:
    """Extract an ISO currency code from inline prefixes/suffixes (e.g. ``€ 100``, ``429 kr``)."""
    text = raw.strip()
    if not text or len(text) > _MAX_AMOUNT_TEXT_LEN:
        return None
    for pattern in (_INLINE_CURRENCY_PREFIX, _INLINE_CURRENCY_SUFFIX):
        match = pattern.search(text)
        if match is not None:
            sym, code = match.group(1), match.group(2)
            if sym:
                return _SYMBOL_TO_CURRENCY.get(sym)
            if code:
                upper = code.rstrip(".").upper()
                return "NOK" if upper == "KR" else upper
    return None


def _header_is_explicit_nok(norm_header: str) -> bool:
    """Return True when a normalized CSV column header explicitly designates NOK."""
    if norm_header in _EXPLICIT_NOK_AMOUNT_HEADERS:
        return True
    return bool(set(norm_header.split("_")) & _NOK_HEADER_TOKENS)


def pick_csv_col(header_index: dict[str, int], candidates: tuple[str, ...]) -> int | None:
    for name in candidates:
        if name in header_index:
            return header_index[name]
    return None


def csv_cell(row: list[str], idx: int | None) -> str:
    if idx is None or idx >= len(row):
        return ""
    return row[idx].strip()


def _clean_csv_text(raw: str, *, neutralize_formula: bool = True) -> str:
    """Strip XML-illegal control/bidi chars, collapse newlines, and neutralize CSV formulas."""
    cleaned = _LINE_BREAK_OR_TAB.sub(" ", raw)
    cleaned = _CTRL_AND_BIDI_RE.sub("", cleaned)
    cleaned = _SPACE_CHARS.sub(" ", cleaned).strip()
    if neutralize_formula and cleaned.startswith(_FORMULA_PREFIXES):
        cleaned = f"'{cleaned}"
    return cleaned


def _mask_card_hint(raw: str) -> str:
    """Never persist more than the last four digits of a card number column into descriptions."""
    cleaned = _clean_csv_text(raw, neutralize_formula=False)
    if not cleaned:
        return ""
    digits = "".join(ch for ch in cleaned if ch.isascii() and ch.isdigit())
    if len(digits) > 4:
        return f"*{digits[-4:]}"
    return cleaned


def _parse_receipt_present(raw: str) -> bool:
    val = raw.strip().lower()
    if not val:
        return False
    if val in ("ja", "yes", "true", "1", "ok", "attached", "vedlagt", "mottatt", "uploaded"):
        return True
    return val.startswith(("http://", "https://")) or val.endswith(
        (".pdf", ".jpg", ".jpeg", ".png")
    )


def compute_dedup_hash(
    *,
    tx_date: date,
    merchant: str,
    description: str,
    amount: Decimal,
    currency: str,
    occurrence: int = 1,
) -> str:
    """Compute a stable SHA-256 deduplication digest for one card transaction."""
    key = "|".join(
        (
            tx_date.isoformat(),
            _SPACE_CHARS.sub(" ", merchant.strip().lower()),
            _SPACE_CHARS.sub(" ", description.strip().lower()),
            f"{amount.quantize(ORE):.2f}",
            currency.strip().upper(),
            str(occurrence),
        )
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def parse_card_csv(
    content: bytes,
    *,
    invert_signs: bool = False,
    issuer_hint: CardIssuer | None = None,
) -> ParsedCardStatement:
    """Parse a corporate credit card CSV export into normalized transactions.

    Sign convention for returned ``amount``:
    - Positive (``> 0``) = purchase / charge on the card (increases card liability).
    - Negative (``< 0``) = refund / credit memo on the card (reduces card liability).

    Pass ``invert_signs=True`` when uploading a bank-style card CSV where
    purchases are exported as negative numbers.
    """
    text = _decode_bytes(content)
    header, raw_rows = _find_header_and_rows(text)
    header_index: dict[str, int] = {}
    for idx, raw_col in enumerate(header):
        norm = _normalise_header(raw_col)
        if norm and norm not in header_index:
            header_index[norm] = idx

    detected = issuer_hint or _detect_issuer(set(header_index), text[:1000])

    date_idx = pick_csv_col(header_index, _DATE_HEADERS)
    merchant_idx = pick_csv_col(header_index, _MERCHANT_HEADERS)
    desc_idx = pick_csv_col(header_index, _DESC_HEADERS)
    amount_idx = pick_csv_col(header_index, _AMOUNT_HEADERS)
    debit_idx = pick_csv_col(header_index, _DEBIT_HEADERS)
    credit_idx = pick_csv_col(header_index, _CREDIT_HEADERS)
    fx_amount_idx = pick_csv_col(header_index, _FOREIGN_AMOUNT_HEADERS)
    currency_idx = pick_csv_col(header_index, _CURRENCY_HEADERS)
    billing_currency_idx = pick_csv_col(header_index, _BILLING_CURRENCY_HEADERS)
    receipt_idx = pick_csv_col(header_index, _RECEIPT_HEADERS)
    # Keep _CARD_NO_HEADERS referenced for diagnostic enrichment if needed
    card_no_idx = pick_csv_col(header_index, _CARD_NO_HEADERS)
    amount_col_norm = (
        _normalise_header(header[amount_idx])
        if amount_idx is not None and amount_idx < len(header)
        else ""
    )
    debit_col_norm = (
        _normalise_header(header[debit_idx])
        if debit_idx is not None and debit_idx < len(header)
        else ""
    )
    credit_col_norm = (
        _normalise_header(header[credit_idx])
        if credit_idx is not None and credit_idx < len(header)
        else ""
    )
    currency_col_norm = (
        _normalise_header(header[currency_idx])
        if currency_idx is not None and currency_idx < len(header)
        else ""
    )
    currency_col_is_original = currency_col_norm in _ORIGINAL_CURRENCY_HEADERS

    if date_idx is None or (amount_idx is None and debit_idx is None and credit_idx is None):
        raise InvalidCardStatementError("CSV-filen mangler påkrevde kolonner for dato og beløp")

    warnings: list[str] = []
    parsed_pre: list[tuple[int, date, str, str, Decimal, str, Decimal | None, bool, bool]] = []
    non_empty_rows = 0

    for row_no, row in enumerate(raw_rows, start=2):
        if not row or not any(cell.strip() for cell in row):
            continue
        non_empty_rows += 1
        if non_empty_rows > MAX_CARD_CSV_ROWS:
            raise InvalidCardStatementError(
                f"CSV-filen inneholder mer enn {MAX_CARD_CSV_ROWS} rader. Del opp filen i mindre "
                "perioder før import"
            )
        raw_date = csv_cell(row, date_idx)
        tx_date = _parse_date(raw_date)
        if tx_date is None:
            safe_raw_date = _clean_csv_text(raw_date, neutralize_formula=False)[:32]
            warnings.append(f"Linje {row_no}: hoppet over (ugyldig dato «{safe_raw_date}»)")
            continue

        amount: Decimal | None = None
        amount_cell_raw = ""
        used_col_norm = ""
        if debit_idx is not None and credit_idx is not None:
            raw_ut = csv_cell(row, debit_idx)
            raw_inn = csv_cell(row, credit_idx)
            ut_val = parse_decimal_amount(raw_ut)
            inn_val = parse_decimal_amount(raw_inn)
            if ut_val is not None and ut_val != ZERO:
                amount = abs(ut_val)
                amount_cell_raw = raw_ut
                used_col_norm = debit_col_norm
            elif inn_val is not None and inn_val != ZERO:
                amount = -abs(inn_val)
                amount_cell_raw = raw_inn
                used_col_norm = credit_col_norm
            elif amount_idx is not None:
                amount_cell_raw = csv_cell(row, amount_idx)
                amount = parse_decimal_amount(amount_cell_raw)
                used_col_norm = amount_col_norm
        elif amount_idx is not None:
            amount_cell_raw = csv_cell(row, amount_idx)
            amount = parse_decimal_amount(amount_cell_raw)
            used_col_norm = amount_col_norm
        elif debit_idx is not None:
            amount_cell_raw = csv_cell(row, debit_idx)
            amount = parse_decimal_amount(amount_cell_raw)
            used_col_norm = debit_col_norm
        elif credit_idx is not None:
            amount_cell_raw = csv_cell(row, credit_idx)
            inn_val = parse_decimal_amount(amount_cell_raw)
            if inn_val is not None and inn_val != ZERO:
                amount = -abs(inn_val)
                used_col_norm = credit_col_norm

        if amount is None or amount == ZERO:
            warnings.append(f"Linje {row_no}: hoppet over (beløp mangler eller er 0,00)")
            continue

        if invert_signs:
            amount = -amount

        merchant = _clean_csv_text(csv_cell(row, merchant_idx))
        description = _clean_csv_text(csv_cell(row, desc_idx))
        if not merchant and description:
            merchant = description
        if not merchant:
            merchant = "Ukjent brukersted"
        if not description:
            description = merchant
        if card_no_idx is not None:
            card_hint = _mask_card_hint(csv_cell(row, card_no_idx))
            if card_hint and card_hint not in description:
                description = f"{description} ({card_hint})"

        raw_currency = csv_cell(row, currency_idx).upper()
        inline_currency = _extract_inline_currency(amount_cell_raw)
        raw_billing_ccy = csv_cell(row, billing_currency_idx).upper()
        billing_currency = raw_billing_ccy if _ISO_CURRENCY.match(raw_billing_ccy) else None
        if _ISO_CURRENCY.match(raw_currency):
            currency = raw_currency
        elif inline_currency is not None:
            currency = inline_currency
        elif billing_currency is not None:
            currency = billing_currency
        else:
            currency = "NOK"

        foreign_amount: Decimal | None = None
        if fx_amount_idx is not None:
            fx_raw = parse_decimal_amount(csv_cell(row, fx_amount_idx))
            if fx_raw is not None and fx_raw != ZERO and currency != "NOK":
                foreign_amount = abs(fx_raw) if amount > ZERO else -abs(fx_raw)

        quantized_amount = amount.quantize(ORE)
        # Decide whether ``amount`` is already in NOK or still denominated in a foreign currency.
        # Explicit NOK signals (``billing_currency == "NOK"``, inline ``kr``/``NOK`` on the
        # amount cell, NOK-labelled amount column, or a billed/settled amount column paired
        # with an ``Original Currency`` info column) prevent multiplying a NOK figure by FX.
        amount_is_nok = True
        explicit_nok_signal = (
            billing_currency == "NOK"
            or inline_currency == "NOK"
            or _header_is_explicit_nok(used_col_norm)
            or (used_col_norm in _SETTLED_AMOUNT_HEADERS and currency_col_is_original)
        )
        if billing_currency is not None and billing_currency != "NOK":
            amount_is_nok = False
            currency = billing_currency
            foreign_amount = quantized_amount
        elif inline_currency is not None and inline_currency != "NOK":
            amount_is_nok = False
            currency = inline_currency
            foreign_amount = quantized_amount
        elif currency != "NOK" and not explicit_nok_signal and foreign_amount is None:
            amount_is_nok = False
            foreign_amount = quantized_amount
        elif amount_is_nok and currency != "NOK" and foreign_amount is None:
            # The amount is confirmed to be in NOK while the currency column only carried
            # the merchant's original currency without a foreign amount; store as NOK so
            # downstream booking never blocks it as an unconverted foreign-currency line.
            orig_label = currency
            currency = "NOK"
            warnings.append(
                f"Linje {row_no}: beløpet er oppgitt i NOK selv om valutakolonnen viser "
                f"{orig_label}; importert som NOK uten valutaomregning."
            )

        receipt_present = _parse_receipt_present(csv_cell(row, receipt_idx))
        parsed_pre.append(
            (
                row_no,
                tx_date,
                merchant[:255],
                description[:500],
                quantized_amount,
                currency,
                foreign_amount,
                not receipt_present,
                amount_is_nok,
            )
        )

    if not parsed_pre:
        raise InvalidCardStatementError(
            "Fant ingen gyldige transaksjoner med dato og beløp i CSV-filen"
        )

    # Occurrence counter keeps duplicate-looking legitimate lines within the same
    # statement distinct while guaranteeing identical re-uploads deduplicate 100 %.
    seen_counts: Counter[tuple[date, str, str, Decimal, str]] = Counter()
    final_rows: list[ParsedCardRow] = []
    for (
        row_no,
        tx_date,
        merchant,
        description,
        amount,
        currency,
        foreign_amount,
        receipt_missing,
        amount_is_nok,
    ) in parsed_pre:
        base_key = (
            tx_date,
            _SPACE_CHARS.sub(" ", merchant.strip().lower()),
            _SPACE_CHARS.sub(" ", description.strip().lower()),
            amount,
            currency,
        )
        seen_counts[base_key] += 1
        dedup_hash = compute_dedup_hash(
            tx_date=tx_date,
            merchant=merchant,
            description=description,
            amount=amount,
            currency=currency,
            occurrence=seen_counts[base_key],
        )
        final_rows.append(
            ParsedCardRow(
                row_number=row_no,
                tx_date=tx_date,
                merchant=merchant,
                description=description,
                amount=amount,
                currency=currency,
                foreign_amount=foreign_amount,
                receipt_missing=receipt_missing,
                dedup_hash=dedup_hash,
                amount_is_nok=amount_is_nok,
            )
        )

    return ParsedCardStatement(
        detected_issuer=detected,
        rows=tuple(final_rows),
        warnings=tuple(warnings),
    )

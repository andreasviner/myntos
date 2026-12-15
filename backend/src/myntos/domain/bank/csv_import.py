"""Deterministic CSV bank statement parser for Norwegian and international banks.

Reads raw bank CSV exports (DNB, SpareBank 1, Nordea, Sbanken, Bulder,
Handelsbanken, Folio, Danske Bank, Eika, Revolut, Wise, and generic CSVs)
into the same :class:`~myntos.domain.bank.camt.ParsedEntry` structure used by
``camt.053`` and PSD2 sync, using only the Python standard library.

Design invariants:
- **Pure functions over bytes:** nothing touches the database, so preview and
  import share the exact same parser and every malformed file is refused before
  any storage or DB row is written.
- **Exact ``Decimal`` end to end:** no float ever touches an amount or balance.
- **Honest balances:** when a running ``Saldo`` column is present and verifies
  arithmetically across every booked row to the exact øre (whether exported
  oldest-first or newest-first), ``opening_balance`` and ``closing_balance``
  are derived and ``has_verified_balance`` is ``True``. When no balance column
  exists or the running balance does not add up (for instance a filtered export),
  ``has_verified_balance`` is ``False`` with an explicit warning so ``/avstemming/``
  never mistakes ``0.00`` for the bank's closing balance.
- **User-overridable column mapping:** auto-detection covers common Norwegian
  and English headers out of the box, while callers may pass an explicit
  :class:`CsvColumnMapping` for unusual bank exports without waiting for a code
  change.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from myntos.domain.bank import camt
from myntos.domain.bank.errors import (
    InvalidBankStatementError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import InvalidBankAccountError

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
MAX_CSV_ROWS = 25_000

_SPACE_CHARS = re.compile(r"[\s\u00a0\u2009\u202f]+")
_CURRENCY_WRAP = re.compile(
    r"^(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF)\s*|\s*(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF)$",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s].*)?$")
_SLASH_ISO_DATE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})(?:[T\s].*)?$")
_NO_DATE = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?:[T\s].*)?$")
_ISO_CURRENCY = re.compile(r"^[A-Z]{3}$")
_EXPLICIT_KID_RE = re.compile(r"\bKID[:\s#-]+(\d{2,25})\b", re.IGNORECASE)
_DIGITS_ONLY_KID_RE = re.compile(r"^\d{2,25}$")
_ACCOUNT_CANDIDATE_RE = re.compile(
    r"\b(?:NO\d{2}[\s.]?\d{4}[\s.]?\d{2}[\s.]?\d{5}|\d{4}[\s.]\d{2}[\s.]\d{5}|\d{11})\b",
    re.IGNORECASE,
)

# Binary / non-CSV magic headers refused with actionable Norwegian guidance.
_BINARY_PREFIXES: tuple[tuple[bytes, str], ...] = (
    (
        b"%PDF-",
        "filen er en PDF, ikke en CSV-fil. Last ned CSV eller camt.053 (XML) fra nettbanken",
    ),
    (
        b"PK\x03\x04",
        "filen er en Excel- eller ZIP-fil, ikke en CSV-fil. Eksporter som CSV (.csv) eller "
        "camt.053 (.xml) fra nettbanken",
    ),
    (
        b"\xd0\xcf\x11\xe0",
        "filen er en gammel Excel-fil (.xls), ikke en CSV-fil. Lagre som CSV (.csv) eller "
        "last ned camt.053 (.xml)",
    ),
    (b"\x89PNG\r\n\x1a\n", "filen er et bilde, ikke en CSV-fil"),
    (b"\xff\xd8\xff", "filen er et bilde, ikke en CSV-fil"),
)

# Status tokens indicating a transaction is not yet booked or did not settle.
_UNBOOKED_STATUS_TOKENS: frozenset[str] = frozenset(
    {
        "reservert",
        "reserved",
        "pending",
        "ikke bokført",
        "ikke bokfort",
        "ubokført",
        "ubokfort",
        "ventende",
        "avvist",
        "kansellert",
        "cancelled",
        "canceled",
        "declined",
        "failed",
        "reverted",
    }
)

_UNBOOKED_TEXT_HINTS: tuple[str, ...] = (
    "reservert",
    "ikke bokført",
    "ikke bokfort",
    "pending",
)

# Normalized column-name aliases for automatic header detection.
_DATE_HEADERS: tuple[str, ...] = (
    "bokføringsdato",
    "bokforingsdato",
    "bokført dato",
    "bokfort dato",
    "bokført",
    "bokfort",
    "dato",
    "transaksjonsdato",
    "utført dato",
    "utfort dato",
    "utførelsesdato",
    "utforelsesdato",
    "reskontrodato",
    "booking date",
    "booked date",
    "posted date",
    "completed date",
    "transaction date",
    "date",
    "started date",
)

_VALUE_DATE_HEADERS: tuple[str, ...] = (
    "rentedato",
    "valuteringsdato",
    "valutadato",
    "value date",
    "settlement date",
)

_AMOUNT_HEADERS: tuple[str, ...] = (
    "beløp",
    "belop",
    "beløp nok",
    "belop nok",
    "beløp i nok",
    "belop i nok",
    "beløp i kontovaluta",
    "belop i kontovaluta",
    "transaksjonsbeløp",
    "transaksjonsbelop",
    "nettobeløp",
    "nettobelop",
    "sum",
    "amount",
    "amount nok",
)

_OUT_HEADERS: tuple[str, ...] = (
    "ut fra konto",
    "ut av konto",
    "ut",
    "utbetaling",
    "utbetalt",
    "debet",
    "belastet",
    "debit",
    "withdrawal",
    "paid out",
    "money out",
)

_IN_HEADERS: tuple[str, ...] = (
    "inn på konto",
    "inn pa konto",
    "inn",
    "innbetaling",
    "innbetalt",
    "kredit",
    "kreditert",
    "credit",
    "deposit",
    "paid in",
    "money in",
)

_DESCRIPTION_HEADERS: tuple[str, ...] = (
    "forklaring",
    "beskrivelse",
    "tekst",
    "melding",
    "betalingsinformasjon",
    "spesifikasjon",
    "tittel",
    "transaksjonstekst",
    "melding/kid",
    "beskrivelse/tekst",
    "description",
    "narrative",
    "details",
    "memo",
    "title",
    "payment reference",
)

_COUNTERPARTY_HEADERS: tuple[str, ...] = (
    "motpart",
    "motpart navn",
    "navn",
    "mottaker/betaler",
    "betaler/mottaker",
    "mottaker",
    "betaler",
    "avsender",
    "brukersted",
    "fra/til",
    "til/fra",
    "counterparty",
    "merchant",
    "payee",
    "payer",
    "recipient",
    "sender",
    "name",
)

_KID_HEADERS: tuple[str, ...] = (
    "kid",
    "kid-nummer",
    "kidnummer",
    "kid nummer",
    "kid/referanse",
    "betalingsreferanse",
    "structured reference",
)

_REFERENCE_HEADERS: tuple[str, ...] = (
    "arkivreferanse",
    "arkivref",
    "bankreferanse",
    "referanse",
    "transaksjons-id",
    "transaksjonsid",
    "transaksjonsnummer",
    "bilagsnummer",
    "løpenummer",
    "lopenummer",
    "transferwise id",
    "transaction id",
    "bank reference",
    "reference",
)

_BALANCE_HEADERS: tuple[str, ...] = (
    "saldo",
    "bokført saldo",
    "bokfort saldo",
    "ny saldo",
    "disponibel saldo etter",
    "running balance",
    "closing balance",
    "balance",
)

_CURRENCY_HEADERS: tuple[str, ...] = (
    "valuta",
    "valutakode",
    "currency",
    "ccy",
)

_TYPE_HEADERS: tuple[str, ...] = (
    "type",
    "transaksjonstype",
    "bevegelsestype",
    "kategori",
    "transaction type",
)

_STATUS_HEADERS: tuple[str, ...] = (
    "status",
    "tilstand",
    "state",
)

_ACCOUNT_HEADERS: tuple[str, ...] = (
    "kontonummer",
    "konto",
    "egen konto",
    "account",
    "account number",
    "iban",
)

_VALID_DELIMITERS = frozenset({";", ",", "\t"})


@dataclass(frozen=True)
class CsvColumnMapping:
    """Column-name mapping for a bank CSV file (header text as written in the CSV)."""

    date_column: str | None = None
    value_date_column: str | None = None
    amount_column: str | None = None
    in_column: str | None = None
    out_column: str | None = None
    description_column: str | None = None
    counterparty_column: str | None = None
    kid_column: str | None = None
    reference_column: str | None = None
    balance_column: str | None = None
    currency_column: str | None = None
    type_column: str | None = None
    status_column: str | None = None
    delimiter: str | None = None
    invert_amount_sign: bool = False
    skip_rows: int | None = None


@dataclass(frozen=True)
class ParsedCsvStatement:
    """Result of parsing a bank CSV file before database matching or storage."""

    detected_bank: str
    delimiter: str
    encoding: str
    headers: tuple[str, ...]
    mapping: CsvColumnMapping
    detected_account_number: str | None
    from_date: date
    to_date: date
    currency: str
    opening_balance: Decimal
    closing_balance: Decimal
    has_verified_balance: bool
    entries: tuple[camt.ParsedEntry, ...]
    skipped_unbooked: int
    warnings: tuple[str, ...]


def _norm_header(raw: str) -> str:
    return _SPACE_CHARS.sub(" ", raw.strip().strip('"').strip("'")).lower()


def _decode_csv_bytes(content: bytes) -> tuple[str, str]:
    """Decode raw CSV bytes into ``(text, encoding_name)``, refusing binaries and XML."""
    if not content or not content.strip():
        raise InvalidBankStatementError("filen er tom")

    for prefix, reason in _BINARY_PREFIXES:
        if content.startswith(prefix):
            raise InvalidBankStatementError(reason)

    if b"\x00" in content[:4096]:
        raise InvalidBankStatementError(
            "filen ser ut til å være en binærfil, ikke en tekstbasert CSV-fil"
        )

    stripped = content.lstrip()
    if stripped.startswith(
        (b"<?xml", b"<Document", b"\xef\xbb\xbf<?xml", b"\xef\xbb\xbf<Document")
    ):
        raise InvalidBankStatementError(
            "filen er en XML-fil (camt.053), ikke en CSV-fil. Importer den som camt.053 i stedet"
        )

    if content.startswith(b"\xef\xbb\xbf"):
        try:
            return content.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError:
            pass

    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return content.decode(enc), enc
        except UnicodeDecodeError:
            continue

    raise InvalidBankStatementError(
        "kunne ikke lese tegnkodingen i CSV-filen. Eksporter som UTF-8 eller Windows-1252"
    )


def _match_header(headers: list[str], aliases: tuple[str, ...]) -> str | None:
    """Return the first original header matching an alias (exact match before substring)."""
    normalized = [(_norm_header(h), h) for h in headers]
    for alias in aliases:
        for norm, orig in normalized:
            if norm == alias:
                return orig
    for alias in aliases:
        if len(alias) < 4:
            continue
        for norm, orig in normalized:
            if alias in norm:
                return orig
    return None


def _row_looks_like_data(cells: list[str]) -> bool:
    """True when a CSV row contains both a date value and a decimal amount."""
    has_date_val = False
    has_num_val = False
    for cell in cells:
        val = cell.strip()
        if not val:
            continue
        if not has_date_val and _parse_date(val) is not None:
            has_date_val = True
            continue
        if not has_num_val and _parse_decimal(val) is not None:
            has_num_val = True
    return has_date_val and has_num_val


def _detect_delimiter_and_header(
    lines: list[str],
    *,
    forced_delimiter: str | None = None,
    forced_skip_rows: int | None = None,
    explicit_columns: set[str] | None = None,
) -> tuple[str, int, list[str]]:
    """Find ``(delimiter, header_line_index, headers)`` skipping bank preamble lines."""
    delimiters = [forced_delimiter] if forced_delimiter in _VALID_DELIMITERS else [";", ",", "\t"]

    if forced_skip_rows is not None:
        if forced_skip_rows < 0 or forced_skip_rows >= len(lines):
            raise InvalidBankStatementError(
                f"skip_rows ({forced_skip_rows}) er utenfor antall linjer i filen"
            )
        best_delim = delimiters[0]
        best_headers: list[str] = []
        for delim in delimiters:
            row = next(csv.reader([lines[forced_skip_rows]], delimiter=delim), [])
            if len(row) > len(best_headers):
                best_delim = delim
                best_headers = [c.strip() for c in row]
        if len(best_headers) < 2:
            raise InvalidBankStatementError(
                "fant færre enn to kolonner i CSV-filen. Sjekk skilletegn (semikolon, komma "
                "eller tab)"
            )
        return best_delim, forced_skip_rows, best_headers

    best_score = -1
    best_choice: tuple[str, int, list[str]] | None = None
    scan_limit = min(len(lines), 25)
    requested = {c.strip() for c in (explicit_columns or set()) if c.strip()}

    for idx in range(scan_limit):
        raw_line = lines[idx]
        if not raw_line.strip():
            continue
        for delim in delimiters:
            try:
                cells = [c.strip() for c in next(csv.reader([raw_line], delimiter=delim))]
            except csv.Error:
                continue
            if len(cells) < 2 or _row_looks_like_data(cells):
                continue

            explicit_hits = sum(1 for c in cells if c in requested) if requested else 0
            has_date = _match_header(cells, _DATE_HEADERS) is not None
            has_amount = _match_header(cells, _AMOUNT_HEADERS) is not None
            has_split = (
                _match_header(cells, _OUT_HEADERS) is not None
                or _match_header(cells, _IN_HEADERS) is not None
            )
            has_desc = _match_header(cells, _DESCRIPTION_HEADERS) is not None
            has_bal = _match_header(cells, _BALANCE_HEADERS) is not None
            has_ref = _match_header(cells, _REFERENCE_HEADERS) is not None
            has_cp = _match_header(cells, _COUNTERPARTY_HEADERS) is not None

            score = explicit_hits * 20
            if has_date:
                score += 4
            if has_amount or has_split:
                score += 4
            if has_desc:
                score += 2
            if has_bal:
                score += 1
            if has_ref:
                score += 1
            if has_cp:
                score += 1
            # Prefer a row with both a date column and an amount/in/out column.
            if has_date and (has_amount or has_split):
                score += 6

            if score > best_score:
                best_score = score
                best_choice = (delim, idx, cells)

    if best_choice is not None and best_score >= 4:
        return best_choice

    # Fallback: first non-empty row with the most columns across candidate delimiters.
    for idx in range(scan_limit):
        raw_line = lines[idx]
        if not raw_line.strip():
            continue
        fallback_delim = delimiters[0]
        fallback_cells: list[str] = []
        for delim in delimiters:
            try:
                cells = [c.strip() for c in next(csv.reader([raw_line], delimiter=delim))]
            except csv.Error:
                continue
            if len(cells) > len(fallback_cells):
                fallback_delim = delim
                fallback_cells = cells
        if len(fallback_cells) >= 2:
            return fallback_delim, idx, fallback_cells

    raise InvalidBankStatementError(
        "filen ser ikke ut som en gyldig CSV-kontoutskrift med kolonneoverskrifter"
    )


def _detect_bank_name(headers: list[str], preamble: list[str]) -> str:
    """Return a friendly Norwegian label for the recognized bank CSV dialect."""
    joined_preamble = " ".join(preamble).lower()
    norm_set = {_norm_header(h) for h in headers}

    if "transferwise id" in norm_set or "wise" in joined_preamble:
        return "Wise"
    if {"started date", "completed date", "state"}.issubset(
        norm_set
    ) or "revolut" in joined_preamble:
        return "Revolut"
    if "dnb" in joined_preamble or (
        "forklaring" in norm_set and "ut fra konto" in norm_set and "inn på konto" in norm_set
    ):
        return "DNB"
    if "sbanken" in joined_preamble or (
        "arkivreferanse" in norm_set and "ut fra konto" in norm_set and "tekst" in norm_set
    ):
        return "Sbanken"
    if (
        "sparebank 1" in joined_preamble
        or "sparebank1" in joined_preamble
        or ("beskrivelse" in norm_set and "ut av konto" in norm_set)
    ):
        return "SpareBank 1"
    if "nordea" in joined_preamble or (
        {"bokføringsdato", "avsender", "mottaker", "tittel"}.issubset(norm_set)
        or {"booking date", "sender", "recipient", "title"}.issubset(norm_set)
    ):
        return "Nordea"
    if "handelsbanken" in joined_preamble or "reskontrodato" in norm_set:
        return "Handelsbanken"
    if "folio" in joined_preamble or (
        "bokført" in norm_set and "motpart" in norm_set and "beløp" in norm_set
    ):
        return "Folio"
    if "danske bank" in joined_preamble or (
        {"dato", "tekst", "beløp", "saldo", "status"}.issubset(norm_set)
    ):
        return "Danske Bank"
    if "bulder" in joined_preamble:
        return "Bulder"
    return "Generisk CSV"


def _extract_account_from_text(text: str) -> str | None:
    """Find the first valid Norwegian 11-digit account number (BBAN or NO-IBAN) in text."""
    for match in _ACCOUNT_CANDIDATE_RE.finditer(text):
        candidate = match.group(0)
        try:
            return validate_bank_account(candidate)
        except InvalidBankAccountError:
            continue
    return None


def _auto_mapping(
    headers: list[str],
    *,
    delimiter: str,
    skip_rows: int,
    override: CsvColumnMapping | None,
) -> CsvColumnMapping:
    """Combine auto-detected headers with any explicit caller overrides."""
    header_set = set(headers)

    def _pick(explicit: str | None, detected: str | None, *, field_label: str) -> str | None:
        if explicit is not None:
            cleaned = explicit.strip()
            if not cleaned:
                return None
            if cleaned not in header_set:
                raise InvalidBankStatementError(
                    f"kolonnen «{cleaned}» for {field_label} finnes ikke i CSV-filen"
                )
            return cleaned
        return detected

    det_date = _match_header(headers, _DATE_HEADERS)
    det_val_date = _match_header(headers, _VALUE_DATE_HEADERS)
    det_amount = _match_header(headers, _AMOUNT_HEADERS)
    det_out = _match_header(headers, _OUT_HEADERS)
    det_in = _match_header(headers, _IN_HEADERS)
    det_desc = _match_header(headers, _DESCRIPTION_HEADERS)
    det_cp = _match_header(headers, _COUNTERPARTY_HEADERS)
    det_kid = _match_header(headers, _KID_HEADERS)
    det_ref = _match_header(headers, _REFERENCE_HEADERS)
    det_bal = _match_header(headers, _BALANCE_HEADERS)
    det_ccy = _match_header(headers, _CURRENCY_HEADERS)
    det_type = _match_header(headers, _TYPE_HEADERS)
    det_status = _match_header(headers, _STATUS_HEADERS)

    # Avoid mapping the same column twice automatically when an alias overlaps
    # (for instance "Payment Reference" matching both description and reference).
    if det_ref == det_desc:
        det_ref = None
    if det_cp == det_desc:
        det_cp = None
    if det_val_date == det_date:
        det_val_date = None
    if det_kid == det_ref:
        det_ref = None

    # When both separate in/out columns exist, prefer them over a generic amount column
    # unless the caller explicitly asked for amount_column.
    if det_in and det_out:
        det_amount = None

    ov = override or CsvColumnMapping()
    # If the caller explicitly chose amount_column, clear auto-detected in/out unless also set.
    if ov.amount_column:
        det_in = None
        det_out = None
    elif ov.in_column or ov.out_column:
        det_amount = None

    return CsvColumnMapping(
        date_column=_pick(ov.date_column, det_date, field_label="bokføringsdato"),
        value_date_column=_pick(ov.value_date_column, det_val_date, field_label="valuteringsdato"),
        amount_column=_pick(ov.amount_column, det_amount, field_label="beløp"),
        in_column=_pick(ov.in_column, det_in, field_label="inn på konto"),
        out_column=_pick(ov.out_column, det_out, field_label="ut fra konto"),
        description_column=_pick(ov.description_column, det_desc, field_label="beskrivelse"),
        counterparty_column=_pick(ov.counterparty_column, det_cp, field_label="motpart"),
        kid_column=_pick(ov.kid_column, det_kid, field_label="KID"),
        reference_column=_pick(ov.reference_column, det_ref, field_label="referanse"),
        balance_column=_pick(ov.balance_column, det_bal, field_label="saldo"),
        currency_column=_pick(ov.currency_column, det_ccy, field_label="valuta"),
        type_column=_pick(ov.type_column, det_type, field_label="type"),
        status_column=_pick(ov.status_column, det_status, field_label="status"),
        delimiter=delimiter,
        invert_amount_sign=ov.invert_amount_sign,
        skip_rows=skip_rows,
    )


def _parse_date(raw: str) -> date | None:
    text = raw.strip()
    if not text:
        return None
    iso = _ISO_DATE.match(text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None
    slash_iso = _SLASH_ISO_DATE.match(text)
    if slash_iso:
        try:
            return date(int(slash_iso.group(1)), int(slash_iso.group(2)), int(slash_iso.group(3)))
        except ValueError:
            return None
    nor = _NO_DATE.match(text)
    if nor:
        day, month, year = int(nor.group(1)), int(nor.group(2)), int(nor.group(3))
        if year < 100:
            year += 2000 if year < 80 else 1900
        try:
            return date(year, month, day)
        except ValueError:
            return None
    for fmt in ("%d %b %Y", "%d. %b %Y", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_decimal(raw: str) -> Decimal | None:
    """Parse a Norwegian or English decimal string into exact :class:`Decimal`."""
    cleaned = raw.strip()
    if not cleaned or cleaned in {"-", "\u2013", "\u2014"}:
        return None
    cleaned = _CURRENCY_WRAP.sub("", cleaned).strip()
    cleaned = cleaned.replace("\u2212", "-").replace("\u2013", "-")
    # Accounting negative format: "(1 234,50)" -> "-1234.50"
    negative_parens = cleaned.startswith("(") and cleaned.endswith(")")
    if negative_parens:
        cleaned = cleaned[1:-1].strip()
    cleaned = _SPACE_CHARS.sub("", cleaned)
    if not cleaned:
        return None

    sign = ""
    if cleaned.startswith(("+", "-")):
        sign = "-" if cleaned[0] == "-" else ""
        cleaned = cleaned[1:]
    elif cleaned.endswith("-"):
        sign = "-"
        cleaned = cleaned[:-1]
    if negative_parens:
        sign = "-"

    has_comma = "," in cleaned
    has_dot = "." in cleaned
    if has_comma and has_dot:
        # Whichever separator appears last is the decimal separator.
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif has_comma:
        parts = cleaned.split(",")
        if len(parts) == 2 and len(parts[1]) <= 2:
            cleaned = f"{parts[0]}.{parts[1]}"
        elif len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            # Thousands grouping with comma (e.g. "1,234" or "1,234,567").
            cleaned = "".join(parts)
        else:
            cleaned = f"{parts[0]}.{parts[1]}"
    elif has_dot:
        parts = cleaned.split(".")
        if len(parts) > 2:
            # Multiple dots = thousands grouping (e.g. "1.234.567").
            cleaned = "".join(parts)
        elif len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) >= 1:
            # Ambiguous "1.234": treat as thousands only when integer part is 1-3 digits
            # and there are no decimals (Norwegian banks often export "1.234" or "1.234,50";
            # English 3-decimal amounts never exist in NOK/EUR/USD statements).
            cleaned = "".join(parts)

    try:
        value = Decimal(f"{sign}{cleaned}")
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > 15:
        return None
    return value.quantize(_ORE, rounding=ROUND_HALF_UP)


def _clean_text(raw: str | None, *, limit: int) -> str | None:
    if not raw:
        return None
    collapsed = " ".join(raw.split())
    return collapsed[:limit] if collapsed else None


def _extract_kid(kid_raw: str | None, *texts: str | None) -> str | None:
    if kid_raw:
        digits = _SPACE_CHARS.sub("", kid_raw.strip())
        if _DIGITS_ONLY_KID_RE.match(digits):
            return digits[:64]
    for text in texts:
        if not text:
            continue
        match = _EXPLICIT_KID_RE.search(text)
        if match:
            return match.group(1)[:64]
    return None


def _verify_running_balances(
    rows: list[tuple[camt.ParsedEntry, Decimal | None]],
) -> tuple[Decimal, Decimal, bool]:
    """Derive and verify ``(opening_balance, closing_balance, has_verified_balance)``.

    Checks whether the running balance column satisfies ``prev + signed == curr``
    in either chronological (oldest-first) or reverse-chronological (newest-first)
    order. Returns ``has_verified_balance=False`` if any row lacks a balance or
    if the running arithmetic does not close to the exact øre.
    """
    if not rows or any(bal is None for _, bal in rows):
        return ZERO, ZERO, False

    def _signed(entry: camt.ParsedEntry) -> Decimal:
        amt = entry.original_amount if entry.original_amount is not None else entry.amount
        return amt if entry.direction == CashFlowDirection.INN else -amt

    pairs: list[tuple[Decimal, Decimal, date]] = [
        (_signed(entry), bal, entry.booking_date) for entry, bal in rows if bal is not None
    ]

    if len(pairs) == 1:
        signed_0, bal_0, _ = pairs[0]
        opening = (bal_0 - signed_0).quantize(_ORE)
        closing = bal_0.quantize(_ORE)
        return opening, closing, True

    def _check_chronological(
        seq: list[tuple[Decimal, Decimal, date]],
    ) -> tuple[Decimal, Decimal] | None:
        # Must be non-decreasing in date order (allowing equal dates).
        if any(seq[i][2] < seq[i - 1][2] for i in range(1, len(seq))):
            return None
        for i in range(1, len(seq)):
            prev_bal = seq[i - 1][1]
            curr_signed, curr_bal, _ = seq[i]
            if (prev_bal + curr_signed).quantize(_ORE) != curr_bal.quantize(_ORE):
                return None
        opening = (seq[0][1] - seq[0][0]).quantize(_ORE)
        closing = seq[-1][1].quantize(_ORE)
        net_delta = sum((item[0] for item in seq), start=ZERO).quantize(_ORE)
        if (opening + net_delta).quantize(_ORE) != closing:
            return None
        return opening, closing

    asc = _check_chronological(pairs)
    if asc is not None:
        return asc[0], asc[1], True

    desc = _check_chronological(list(reversed(pairs)))
    if desc is not None:
        return desc[0], desc[1], True

    return ZERO, ZERO, False


def parse_csv(
    content: bytes,
    *,
    default_currency: str = camt.NOK,
    mapping: CsvColumnMapping | None = None,
) -> ParsedCsvStatement:
    """Parse a bank CSV file into normalized entries and metadata.

    Raises :class:`InvalidBankStatementError` when the file cannot be read as
    CSV or has no booked transactions, and
    :class:`UnsupportedStatementCurrencyError` when the CSV mixes currencies or
    names an unsupported ISO 4217 currency.
    """
    text, encoding = _decode_csv_bytes(content)
    all_lines = text.splitlines()
    if not any(line.strip() for line in all_lines):
        raise InvalidBankStatementError("filen er tom")

    forced_delim = mapping.delimiter if mapping and mapping.delimiter else None
    if forced_delim is not None and forced_delim not in _VALID_DELIMITERS:
        raise InvalidBankStatementError(
            "ugyldig skilletegn for CSV: velg semikolon (;), komma (,) eller tabulator"
        )
    forced_skip = mapping.skip_rows if mapping else None

    explicit_cols: set[str] = set()
    if mapping is not None:
        for col_name in (
            mapping.date_column,
            mapping.value_date_column,
            mapping.amount_column,
            mapping.in_column,
            mapping.out_column,
            mapping.description_column,
            mapping.counterparty_column,
            mapping.kid_column,
            mapping.reference_column,
            mapping.balance_column,
            mapping.currency_column,
            mapping.type_column,
            mapping.status_column,
        ):
            if col_name and col_name.strip():
                explicit_cols.add(col_name.strip())

    delimiter, header_idx, raw_headers = _detect_delimiter_and_header(
        all_lines,
        forced_delimiter=forced_delim,
        forced_skip_rows=forced_skip,
        explicit_columns=explicit_cols,
    )

    # Deduplicate empty or repeated headers deterministically so column picks are unambiguous.
    headers: list[str] = []
    seen_headers: dict[str, int] = {}
    for pos, raw_h in enumerate(raw_headers, 1):
        base = raw_h.strip() or f"Kolonne {pos}"
        count = seen_headers.get(base, 0) + 1
        seen_headers[base] = count
        headers.append(base if count == 1 else f"{base} ({count})")

    preamble = all_lines[:header_idx]
    detected_bank = _detect_bank_name(headers, preamble)
    resolved = _auto_mapping(headers, delimiter=delimiter, skip_rows=header_idx, override=mapping)

    if resolved.date_column is None:
        raise InvalidBankStatementError(
            "fant ingen datokolonne i CSV-filen. Velg bokføringsdato-kolonnen manuelt under "
            "«Tilpass kolonner»"
        )
    if (
        resolved.amount_column is None
        and resolved.in_column is None
        and resolved.out_column is None
    ):
        raise InvalidBankStatementError(
            "fant ingen beløpskolonne (eller Inn/Ut-kolonner) i CSV-filen. Velg kolonnene manuelt "
            "under «Tilpass kolonner»"
        )

    detected_account = _extract_account_from_text("\n".join(preamble))
    account_col = _match_header(headers, _ACCOUNT_HEADERS)

    body_text = "\n".join(all_lines[header_idx + 1 :])
    reader = csv.reader(io.StringIO(body_text), delimiter=delimiter)

    header_index = {name: idx for idx, name in enumerate(headers)}

    def _cell(row: list[str], col: str | None) -> str:
        if col is None:
            return ""
        idx = header_index[col]
        return row[idx].strip() if idx < len(row) else ""

    rows_with_balance: list[tuple[camt.ParsedEntry, Decimal | None]] = []
    skipped_unbooked = 0
    seen_currencies: set[str] = set()
    column_accounts: set[str] = set()
    warnings: list[str] = []
    bad_balance_rows = 0

    for offset, raw_row in enumerate(reader, start=header_idx + 2):
        if offset - (header_idx + 1) > MAX_CSV_ROWS:
            raise InvalidBankStatementError(
                f"CSV-filen har flere enn {MAX_CSV_ROWS} rader. Eksporter en kortere periode"
            )
        if not any(cell.strip() for cell in raw_row):
            continue

        # Check explicit status column first (e.g. Revolut PENDING/REVERTED, Danske Reservert).
        status_raw = _cell(raw_row, resolved.status_column)
        if status_raw and status_raw.strip().lower() in _UNBOOKED_STATUS_TOKENS:
            skipped_unbooked += 1
            continue

        desc_raw = _cell(raw_row, resolved.description_column)
        cp_raw = _cell(raw_row, resolved.counterparty_column)
        type_raw = _cell(raw_row, resolved.type_column)

        date_raw = _cell(raw_row, resolved.date_column)
        booking_date = _parse_date(date_raw)
        if booking_date is None:
            combined_hint = f"{date_raw} {desc_raw} {status_raw} {type_raw}".lower()
            if not date_raw or any(tok in combined_hint for tok in _UNBOOKED_TEXT_HINTS):
                skipped_unbooked += 1
                continue
            # Some banks append a footer line ("Sum", "Totalt", "Utgående saldo").
            if _norm_header(date_raw) in {"sum", "totalt", "total", "saldo", "utgående saldo"}:
                continue
            raise InvalidBankStatementError(
                f"rad {offset} i CSV-filen har en ugyldig dato: «{date_raw}»"
            )

        value_date_raw = _cell(raw_row, resolved.value_date_column)
        value_date = _parse_date(value_date_raw) if value_date_raw else None

        direction: CashFlowDirection
        amount: Decimal
        if resolved.amount_column is not None:
            amt_raw = _cell(raw_row, resolved.amount_column)
            parsed_amt = _parse_decimal(amt_raw)
            if parsed_amt is None:
                raise InvalidBankStatementError(
                    f"rad {offset} i CSV-filen mangler gyldig beløp: «{amt_raw}»"
                )
            if parsed_amt == ZERO:
                continue
            if resolved.invert_amount_sign:
                parsed_amt = -parsed_amt
            if parsed_amt > ZERO:
                direction = CashFlowDirection.INN
                amount = parsed_amt
            else:
                direction = CashFlowDirection.UT
                amount = -parsed_amt
        else:
            in_raw = _cell(raw_row, resolved.in_column)
            out_raw = _cell(raw_row, resolved.out_column)
            in_val = _parse_decimal(in_raw) if in_raw else None
            out_val = _parse_decimal(out_raw) if out_raw else None
            if in_raw and in_val is None:
                raise InvalidBankStatementError(
                    f"rad {offset} i CSV-filen har ugyldig beløp inn: «{in_raw}»"
                )
            if out_raw and out_val is None:
                raise InvalidBankStatementError(
                    f"rad {offset} i CSV-filen har ugyldig beløp ut: «{out_raw}»"
                )
            has_in = in_val is not None and in_val != ZERO
            has_out = out_val is not None and out_val != ZERO
            if has_in and has_out:
                raise InvalidBankStatementError(
                    f"rad {offset} i CSV-filen har både inn- og ut-beløp på samme linje"
                )
            if not has_in and not has_out:
                continue
            if has_in and in_val is not None:
                direction = CashFlowDirection.INN
                amount = abs(in_val)
            elif out_val is not None:
                direction = CashFlowDirection.UT
                amount = abs(out_val)
            else:
                continue

        ccy_raw = _cell(raw_row, resolved.currency_column).upper()
        if ccy_raw:
            if not _ISO_CURRENCY.match(ccy_raw):
                raise UnsupportedStatementCurrencyError(
                    f"rad {offset} i CSV-filen har en ugyldig valutakode: «{ccy_raw}»"
                )
            row_currency = ccy_raw
        else:
            row_currency = (default_currency or camt.NOK).upper()

        if row_currency not in camt.SUPPORTED_STATEMENT_CURRENCIES:
            raise UnsupportedStatementCurrencyError(
                f"rad {offset} er i {row_currency}, som ikke er en støttet kontoutskriftsvaluta"
            )
        seen_currencies.add(row_currency)

        if account_col is not None:
            acct_cell = _cell(raw_row, account_col)
            extracted = _extract_account_from_text(acct_cell)
            if extracted is not None:
                column_accounts.add(extracted)

        bal_val: Decimal | None = None
        if resolved.balance_column is not None:
            bal_raw = _cell(raw_row, resolved.balance_column)
            if bal_raw:
                bal_val = _parse_decimal(bal_raw)
                if bal_val is None:
                    bad_balance_rows += 1

        # Nordea exports separate Avsender and Mottaker columns alongside Navn;
        # fall back to whichever matches the direction when counterparty_column is blank.
        counterparty = _clean_text(cp_raw, limit=255)
        if counterparty is None:
            if direction == CashFlowDirection.INN:
                sender_col = _match_header(headers, ("avsender", "betaler", "sender", "payer"))
                counterparty = _clean_text(_cell(raw_row, sender_col), limit=255)
            else:
                recip_col = _match_header(headers, ("mottaker", "recipient", "payee"))
                counterparty = _clean_text(_cell(raw_row, recip_col), limit=255)

        remittance = _clean_text(desc_raw, limit=1000)
        additional_info = _clean_text(type_raw, limit=500)
        kid = _extract_kid(_cell(raw_row, resolved.kid_column), remittance, additional_info)
        bank_ref = _clean_text(_cell(raw_row, resolved.reference_column), limit=128)

        entry = camt.ParsedEntry(
            booking_date=booking_date,
            value_date=value_date,
            amount=amount.quantize(_ORE),
            direction=direction,
            currency=row_currency,
            counterparty_name=counterparty,
            remittance=remittance,
            kid=kid,
            end_to_end_id=None,
            bank_reference=bank_ref,
            additional_info=additional_info,
        )
        rows_with_balance.append((entry, bal_val))

    if not rows_with_balance:
        if skipped_unbooked > 0:
            raise InvalidBankStatementError(
                f"CSV-filen inneholder ingen bokførte bevegelser ({skipped_unbooked} "
                "reserverte/ubokførte rader ble hoppet over)"
            )
        raise InvalidBankStatementError("CSV-filen inneholder ingen gyldige transaksjonslinjer")

    if len(seen_currencies) > 1:
        listed_ccy = ", ".join(sorted(seen_currencies))
        raise UnsupportedStatementCurrencyError(
            f"CSV-filen blander flere valutaer ({listed_ccy}). Importer hver valuta i en egen "
            "kontoutskrift"
        )

    statement_currency = next(iter(seen_currencies))

    if detected_account is None and len(column_accounts) == 1:
        detected_account = next(iter(column_accounts))

    opening_bal, closing_bal, has_verified_balance = _verify_running_balances(rows_with_balance)
    if resolved.balance_column is None:
        warnings.append(
            "CSV-filen har ingen saldokolonne. Bevegelsene importeres som vanlig, men utgående "
            "banksaldo kontrolleres ikke i Avstemming før du importerer en kontoutskrift med saldo "
            "eller kobler banken med PSD2."
        )
    elif not has_verified_balance:
        detail = (
            "Saldokolonnen i CSV-filen kunne ikke bekreftes rad for rad mot bevegelsene "
            "(for eksempel fordi filen er filtrert eller har flere poster på samme dag i annen "
            "rekkefølge). Bevegelsene importeres som vanlig, men saldoen lagres ikke som "
            "bekreftet sluttbeholdning."
        )
        if bad_balance_rows > 0:
            detail = (
                "Noen rader i saldokolonnen manglet gyldig tall, så saldoen lagres ikke som "
                "bekreftet sluttbeholdning."
            )
        warnings.append(detail)

    if skipped_unbooked > 0:
        warnings.append(
            f"{skipped_unbooked} reserverte eller ubokførte linjer ble utelatt og importeres "
            "når banken har bokført dem."
        )

    entries = tuple(entry for entry, _ in rows_with_balance)
    dates = [entry.booking_date for entry in entries]

    return ParsedCsvStatement(
        detected_bank=detected_bank,
        delimiter=delimiter,
        encoding=encoding,
        headers=tuple(headers),
        mapping=resolved,
        detected_account_number=detected_account,
        from_date=min(dates),
        to_date=max(dates),
        currency=statement_currency,
        opening_balance=opening_bal,
        closing_balance=closing_bal,
        has_verified_balance=has_verified_balance,
        entries=entries,
        skipped_unbooked=skipped_unbooked,
        warnings=tuple(warnings),
    )

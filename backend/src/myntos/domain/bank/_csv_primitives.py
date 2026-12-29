"""Low-level CSV decoding, header aliases, bank detection, and primitive parsers.

Split from :mod:`myntos.domain.bank.csv_import` to keep each module focused and
under the modularity limit. All symbols needed by ``csv_import``, ``pdf_import``,
and tests remain re-exported from :mod:`myntos.domain.bank.csv_import`.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from myntos.domain.bank.errors import InvalidBankStatementError
from myntos.domain.ledger.bankkonto import validate_bank_account
from myntos.domain.ledger.errors import InvalidBankAccountError

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
MAX_CSV_ROWS = 25_000
_MAX_AMOUNT_TEXT_LEN = 64

_SPACE_CHARS = re.compile(r"[\s\u00a0\u2009\u202f]+")
_CURRENCY_PREFIX = re.compile(r"^(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF)\s*", re.IGNORECASE)
_CURRENCY_SUFFIX = re.compile(r"(?:NOK|KR\.?|EUR|USD|GBP|SEK|DKK|CHF)$", re.IGNORECASE)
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


def _norm_header(raw: str) -> str:
    return _SPACE_CHARS.sub(" ", raw.strip().strip('"').strip("'")).lower()


def _decode_csv_bytes(content: bytes) -> tuple[str, str]:
    """Decode raw CSV bytes into ``(text, encoding_name)``, refusing binaries and XML."""
    if not content or not content.strip():
        raise InvalidBankStatementError("filen er tom")

    for prefix, reason in _BINARY_PREFIXES:
        if content.startswith(prefix):
            raise InvalidBankStatementError(reason)

    if b"\x00" in content:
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


def _extract_account_from_text(text: str) -> str | None:
    """Find the first valid Norwegian 11-digit account number (BBAN or NO-IBAN) in text."""
    for match in _ACCOUNT_CANDIDATE_RE.finditer(text):
        candidate = match.group(0)
        try:
            return validate_bank_account(candidate)
        except InvalidBankAccountError:
            continue
    return None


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


def _is_thousands_grouped(parts: list[str]) -> bool:
    """True when ``parts`` represent valid 3-digit thousands groups (e.g. ``1.234.567``)."""
    return (
        len(parts) >= 2
        and 1 <= len(parts[0]) <= 3
        and parts[0].isascii()
        and parts[0].isdigit()
        and not parts[0].startswith("0")
        and all(len(part) == 3 and part.isascii() and part.isdigit() for part in parts[1:])
    )


def _parse_decimal(raw: str) -> Decimal | None:
    """Parse a Norwegian or English decimal string into exact :class:`Decimal`."""
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > _MAX_AMOUNT_TEXT_LEN or cleaned in {"-", "\u2013", "\u2014"}:
        return None
    cleaned = _CURRENCY_PREFIX.sub("", cleaned).strip()
    cleaned = _CURRENCY_SUFFIX.sub("", cleaned).strip()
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
        if _is_thousands_grouped(parts):
            # Thousands grouping with comma (e.g. "1,234" or "1,234,567").
            cleaned = "".join(parts)
        elif len(parts) == 2:
            cleaned = f"{parts[0]}.{parts[1]}"
        else:
            return None
    elif has_dot:
        parts = cleaned.split(".")
        if _is_thousands_grouped(parts):
            # Thousands grouping with dot (e.g. "1.234" or "1.234.567"): only
            # when the leading group is 1-3 non-zero digits and every trailing
            # group is 3 digits, so "0.500" and "1000.500" stay decimals.
            cleaned = "".join(parts)
        elif len(parts) > 2:
            return None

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
    collapsed = " ".join(raw.replace("\x00", "").split())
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

"""Deterministic CSV parser for Norwegian AutoPASS, Fremtind, Flyt, and bompenger exports.

Parses toll-road and ferry crossing CSV statements exported from AutoPASS
operators (Fremtind Service, Flyt, SkyttelPASS, Ferde, Vegfinans, AutoPASS
ferje, and generic bompenger CSV files) into VAT-free ``utlegg`` items on a
draft travel claim.

- Supports UTF-8 (with or without BOM), Windows-1252, and Latin-1 encodings.
- Auto-detects ``;``, ``,``, or tab delimiters and skips leading metadata lines.
- Parses Norwegian (``45,50``, ``1 234,00``, Unicode minus U+2212) and English
  decimal formats into exact :class:`~decimal.Decimal`.
- Parses ISO (``2026-03-14``, ``2026-03-14 08:15:00``) and Norwegian
  (``14.03.2026``, ``14.03.2026 08:15``) timestamps.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from myntos.domain.firmakort.parsers import (
    csv_cell as _cell,
)
from myntos.domain.firmakort.parsers import (
    detect_csv_delimiter,
)
from myntos.domain.firmakort.parsers import (
    pick_csv_col as _pick_col,
)
from myntos.domain.reise.errors import InvalidTravelClaimError

ZERO = Decimal("0.00")
ORE = Decimal("0.01")
MAX_AUTOPASS_CSV_BYTES = 5 * 1024 * 1024
MAX_AUTOPASS_CSV_ROWS = 5_000
MAX_AUTOPASS_CSV_COLUMNS = 200

_SPACE_CHARS = re.compile(r"[\s\u00a0\u2009\u202f]+")
_LINE_BREAK_OR_TAB = re.compile(r"\r\n|[\n\r\t\x0b\x0c\u0085\u2028\u2029]")
_CTRL_AND_BIDI_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_MAX_AMOUNT_TEXT_LEN = 64
_CURRENCY_PREFIX = re.compile(r"^(?:NOK|KR\.?)\s*", re.IGNORECASE)
_CURRENCY_SUFFIX = re.compile(r"(?:NOK|KR\.?)$", re.IGNORECASE)
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$")
_NO_DATE = re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})(?:\s.*)?$")


@dataclass(frozen=True)
class ParsedAutopassRow:
    """One toll-road or ferry passing parsed from an AutoPASS CSV statement."""

    row_number: int
    occurred_on: date
    station: str
    operator: str | None
    vehicle_reg: str | None
    amount: Decimal
    description: str


@dataclass(frozen=True)
class ParsedAutopassStatement:
    """Parsed summary of an AutoPASS / Fremtind / Flyt / bompenger CSV file."""

    rows: tuple[ParsedAutopassRow, ...]
    skipped_count: int
    warnings: tuple[str, ...]


def _normalise_header(name: str) -> str:
    cleaned = name.strip().lstrip("\ufeff").lower()
    cleaned = (
        cleaned.replace("ø", "o")
        .replace("æ", "ae")
        .replace("å", "aa")
        .replace("-", "_")
        .replace("/", "_")
        .replace(".", "_")
        .replace("(", "")
        .replace(")", "")
    )
    cleaned = re.sub(r"\s+", "_", cleaned)
    return re.sub(r"_+", "_", cleaned).strip("_")


_DATE_HEADERS = (
    "passeringstidspunkt",
    "passeringsdato",
    "dato_passering",
    "tidspunkt",
    "dato",
    "date",
    "passing_date",
    "passing_time",
    "timestamp",
    "transaksjonsdato",
)

_STATION_HEADERS = (
    "bomstasjon",
    "passeringssted",
    "stasjon",
    "strekning",
    "fergestrekning",
    "ferge",
    "sted",
    "toll_station",
    "station",
    "beskrivelse",
    "description",
    "bompunkt",
)

_OPERATOR_HEADERS = (
    "operator",
    "bompengeselskap",
    "utsteder",
    "selskap",
    "anlegg",
    "veiprosjekt",
    "prosjekt",
    "toll_operator",
)

_AMOUNT_HEADERS = (
    "belop_nok",
    "belop_kr",
    "belop_inkl_mva",
    "belop",
    "belastet",
    "pris",
    "netto_belop",
    "sum",
    "amount_nok",
    "amount",
    "fee",
    "takst",
)

_VEHICLE_HEADERS = (
    "registreringsnummer",
    "reg_nr",
    "regnr",
    "kjoretoy",
    "bil",
    "vehicle",
    "license_plate",
    "brikkenummer",
)


def _decode(content: bytes) -> str:
    if not content or not content.strip():
        raise InvalidTravelClaimError("AutoPASS CSV-filen er tom")
    if len(content) > MAX_AUTOPASS_CSV_BYTES:
        raise InvalidTravelClaimError("AutoPASS CSV-filen er for stor (maks 5 MB)")
    if b"\x00" in content:
        raise InvalidTravelClaimError(
            "AutoPASS CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise InvalidTravelClaimError("Kunne ikke lese tegnsettet i AutoPASS-filen")


def _looks_like_header(cells: list[str]) -> bool:
    norm = {_normalise_header(c) for c in cells if c.strip()}
    return any(h in norm for h in _DATE_HEADERS) and any(h in norm for h in _AMOUNT_HEADERS)


def _clean_text_cell(raw: str) -> str:
    """Strip XML-illegal control/bidi chars and collapse embedded whitespace."""
    cleaned = _LINE_BREAK_OR_TAB.sub(" ", raw)
    cleaned = _CTRL_AND_BIDI_RE.sub("", cleaned)
    return _SPACE_CHARS.sub(" ", cleaned).strip()


def _find_header(text: str) -> tuple[list[str], list[list[str]]]:
    if "\x00" in text:
        raise InvalidTravelClaimError(
            "AutoPASS CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    stream = io.StringIO(text)
    header: list[str] | None = None
    chosen_sep = ";"
    non_empty_seen = 0

    # Inspect at most 12 non-empty preamble lines one line at a time so a 5 MB
    # file is never parsed 12 times in full while locating the header row.
    while non_empty_seen < 12:
        raw_line = stream.readline()
        if not raw_line:
            break
        if not raw_line.strip():
            continue
        non_empty_seen += 1
        sep = detect_csv_delimiter(raw_line)
        try:
            candidate_rows = list(csv.reader(io.StringIO(raw_line), delimiter=sep))
        except csv.Error:
            continue
        if not candidate_rows:
            continue
        candidate = candidate_rows[0]
        if len(candidate) > MAX_AUTOPASS_CSV_COLUMNS:
            raise InvalidTravelClaimError(
                f"AutoPASS CSV-filen har for mange kolonner (maks {MAX_AUTOPASS_CSV_COLUMNS})"
            )
        if _looks_like_header(candidate):
            header = candidate
            chosen_sep = sep
            break

    if non_empty_seen == 0:
        raise InvalidTravelClaimError(
            "AutoPASS CSV-filen må ha overskriftsrad og minst en passeringslinje"
        )
    if header is None:
        if non_empty_seen < 2:
            raise InvalidTravelClaimError(
                "AutoPASS CSV-filen må ha overskriftsrad og minst en passeringslinje"
            )
        raise InvalidTravelClaimError(
            "Fant ikke gjenkjennbare AutoPASS-/bompengekolonner for dato og beløp i CSV-filen "
            "(for eksempel Passeringstidspunkt/Dato, Bomstasjon og Beløp)"
        )

    rows: list[list[str]] = []
    try:
        for row in csv.reader(stream, delimiter=chosen_sep):
            if not row or not any(c.strip() for c in row):
                continue
            if len(rows) >= MAX_AUTOPASS_CSV_ROWS:
                raise InvalidTravelClaimError(
                    f"AutoPASS CSV-filen inneholder mer enn {MAX_AUTOPASS_CSV_ROWS} rader. "
                    "Del opp filen i mindre perioder før import"
                )
            rows.append(row)
    except csv.Error as error:
        raise InvalidTravelClaimError(
            "AutoPASS CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error

    if not rows:
        raise InvalidTravelClaimError(
            "AutoPASS CSV-filen må ha overskriftsrad og minst en passeringslinje"
        )
    return header, rows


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
    for fmt in ("%d %b %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_amount(raw: str) -> Decimal | None:
    text = raw.strip()
    if not text or len(text) > _MAX_AMOUNT_TEXT_LEN or text in ("-", "--"):
        return None
    text = text.replace("\u2212", "-").replace("\u2013", "-")
    text = _CURRENCY_PREFIX.sub("", text).strip()
    text = _CURRENCY_SUFFIX.sub("", text).strip()
    text = _SPACE_CHARS.sub("", text)
    if not text:
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):
            text = f"{parts[0]}.{parts[1]}"
        else:
            text = "".join(parts)
    elif text.count(".") > 1:
        # European thousands grouping without decimals, e.g. "1.234.567".
        if re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+", text):
            text = text.replace(".", "")
        else:
            return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > 15:
        return None
    try:
        return value.quantize(ORE, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def parse_autopass_csv(content: bytes) -> ParsedAutopassStatement:
    """Parse an AutoPASS / Fremtind / Flyt / bompenger CSV file into toll/ferry outlays."""
    text = _decode(content)
    header, raw_rows = _find_header(text)
    header_index: dict[str, int] = {}
    for idx, col in enumerate(header):
        norm = _normalise_header(col)
        if norm and norm not in header_index:
            header_index[norm] = idx

    date_idx = _pick_col(header_index, _DATE_HEADERS)
    station_idx = _pick_col(header_index, _STATION_HEADERS)
    operator_idx = _pick_col(header_index, _OPERATOR_HEADERS)
    amount_idx = _pick_col(header_index, _AMOUNT_HEADERS)
    vehicle_idx = _pick_col(header_index, _VEHICLE_HEADERS)

    if date_idx is None or amount_idx is None:
        raise InvalidTravelClaimError("AutoPASS CSV-filen mangler kolonner for dato og beløp")

    candidates: list[tuple[int, date, str, str | None, str | None, Decimal]] = []
    warnings: list[str] = []
    skipped = 0
    non_empty_rows = 0

    for row_no, row in enumerate(raw_rows, start=2):
        if not row or not any(c.strip() for c in row):
            continue
        non_empty_rows += 1
        if non_empty_rows > MAX_AUTOPASS_CSV_ROWS:
            raise InvalidTravelClaimError(
                f"AutoPASS CSV-filen inneholder mer enn {MAX_AUTOPASS_CSV_ROWS} rader. "
                "Del opp filen i mindre perioder før import"
            )
        raw_date = _cell(row, date_idx)
        parsed_date = _parse_date(raw_date)
        if parsed_date is None:
            skipped += 1
            safe_raw_date = _clean_text_cell(raw_date)[:32]
            warnings.append(f"Linje {row_no}: hoppet over (ugyldig dato «{safe_raw_date}»)")
            continue
        amt = _parse_amount(_cell(row, amount_idx))
        if amt is None or amt == ZERO:
            skipped += 1
            warnings.append(f"Linje {row_no}: hoppet over (beløp er 0,00 eller mangler)")
            continue
        station = _clean_text_cell(_cell(row, station_idx))
        operator = _clean_text_cell(_cell(row, operator_idx)) or None
        vehicle = _clean_text_cell(_cell(row, vehicle_idx)) or None
        if not station:
            station = operator or "Bompassering"
        candidates.append((row_no, parsed_date, station, operator, vehicle, amt))

    if not candidates:
        raise InvalidTravelClaimError(
            "Fant ingen passeringer med beløp over 0,00 kr i AutoPASS CSV-filen"
        )

    # Some operators (e.g. bank/AutoPASS export) export every toll charge as negative.
    # If all parsed amounts are negative, treat their magnitude as toll outlays;
    # otherwise keep positive toll outlays and skip negative payments/credits with a warning.
    all_negative = all(amt < ZERO for _, _, _, _, _, amt in candidates)

    parsed_rows: list[ParsedAutopassRow] = []
    for row_no, parsed_date, station, operator, vehicle, raw_amt in candidates:
        amt = abs(raw_amt) if all_negative else raw_amt
        if amt <= ZERO:
            skipped += 1
            warnings.append(
                f"Linje {row_no}: hoppet over (negativ kreditering/innbetaling {raw_amt:.2f} kr)"
            )
            continue
        label_parts = [f"AutoPASS / bompenger: {station}"]
        if operator and operator.casefold() not in station.casefold():
            label_parts.append(f"({operator})")
        if vehicle:
            label_parts.append(f"[{vehicle}]")
        description = " ".join(label_parts)[:255]
        parsed_rows.append(
            ParsedAutopassRow(
                row_number=row_no,
                occurred_on=parsed_date,
                station=station,
                operator=operator,
                vehicle_reg=vehicle,
                amount=amt.quantize(ORE),
                description=description,
            )
        )

    if not parsed_rows:
        raise InvalidTravelClaimError(
            "Fant ingen belastede bom- eller fergepasseringer å importere i AutoPASS-filen"
        )

    return ParsedAutopassStatement(
        rows=tuple(parsed_rows),
        skipped_count=skipped,
        warnings=tuple(warnings),
    )

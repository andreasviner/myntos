"""Shared internal helpers for :mod:`myntos.domain.skatt_ekstra`."""

from __future__ import annotations

import csv
import io
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.models import Account, Company, Journal
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.xlsx_reader import is_xlsx, read_xlsx

ZERO = Decimal("0.00")
ORE = Decimal("0.01")

BILAG_JOURNAL_ID = "BILAG"
BILAG_JOURNAL_DESCRIPTION = "Diverse regnskapsbilag"
BILAG_JOURNAL_TYPE = "diverse"

IMPORT_INPUT_VAT_ACCOUNT = "2711"

_WHITESPACE_RE = re.compile(r"[\s\u00a0\u2009\u202f]+")


async def ensure_bilag_journal(db: AsyncSession, company: Company) -> Journal:
    """Return the company's ``BILAG`` journal, creating it on first use."""
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id,
            Journal.journal_id == BILAG_JOURNAL_ID,
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=BILAG_JOURNAL_ID,
            description=BILAG_JOURNAL_DESCRIPTION,
            journal_type=BILAG_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def ensure_import_vat_account(db: AsyncSession, company: Company) -> Account:
    """Return account 2711 (Inngående mva, innførsel), creating it when absent."""
    account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == IMPORT_INPUT_VAT_ACCOUNT,
        )
    )
    if account is not None:
        return account
    return await kontoplan.create_account(
        db,
        company=company,
        number=IMPORT_INPUT_VAT_ACCOUNT,
        description="Inngående merverdiavgift, innførsel",
    )


def decode_csv_bytes(raw: bytes) -> str:
    """Decode CSV bytes trying UTF-8 (with optional BOM) first, then Windows-1252."""
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def detect_csv_delimiter(text: str) -> str:
    """Choose ``;``, ``\\t``, or ``,`` based on the first non-empty line with delimiters."""
    lines = [line for line in text.splitlines() if line.strip()][:15]
    if not lines:
        return ";"
    # Pick the first line containing multiple columns (skips 1-column report banners).
    probe = next(
        (line for line in lines if ";" in line or "\t" in line or "," in line),
        lines[0],
    )
    semicolons = probe.count(";")
    tabs = probe.count("\t")
    commas = probe.count(",")
    if semicolons >= tabs and semicolons > commas:
        return ";"
    if tabs > semicolons and tabs > commas:
        return "\t"
    if commas > semicolons:
        return ","
    try:
        dialect = csv.Sniffer().sniff(probe, delimiters=";,\t")
        return dialect.delimiter
    except csv.Error:
        return ";"


def _matrix_to_dict_rows(
    matrix: list[list[str]],
    *,
    expected_headers: frozenset[str] = frozenset(),
) -> tuple[list[str], list[dict[str, str]]]:
    non_empty = [row for row in matrix if any(cell.strip() for cell in row)]
    if not non_empty:
        return [], []
    header_idx = 0
    if expected_headers:
        for idx, row in enumerate(non_empty[:15]):
            norm = {normalize_header(cell) for cell in row if cell.strip()}
            if norm & expected_headers:
                header_idx = idx
                break
    raw_headers = non_empty[header_idx]
    headers = [normalize_header(h) for h in raw_headers]
    rows: list[dict[str, str]] = []
    for raw_row in non_empty[header_idx + 1 :]:
        normalized: dict[str, str] = {}
        for col_idx, key in enumerate(headers):
            if not key:
                continue
            val = raw_row[col_idx].strip() if col_idx < len(raw_row) else ""
            if key not in normalized or not normalized[key]:
                normalized[key] = val
        if any(normalized.values()):
            rows.append(normalized)
    return [h for h in headers if h], rows


def _read_csv_matrix(raw: bytes) -> list[list[str]]:
    """Decode raw CSV bytes and parse rows, rejecting NUL bytes and malformed quoting."""
    if b"\x00" in raw:
        raise InvalidMigrationDataError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    text = decode_csv_bytes(raw)
    if "\x00" in text:
        raise InvalidMigrationDataError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    delimiter = detect_csv_delimiter(text)
    try:
        return list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as error:
        raise InvalidMigrationDataError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error


def parse_csv_rows(raw: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """Parse raw CSV bytes into normalized lowercase header keys and row dicts."""
    matrix = _read_csv_matrix(raw)
    return _matrix_to_dict_rows(matrix)


def parse_tabular_rows(
    raw: bytes,
    *,
    preferred_sheets: tuple[str, ...] = (),
    expected_headers: frozenset[str] = frozenset(),
) -> tuple[list[str], list[dict[str, str]]]:
    """Parse CSV or Excel ``.xlsx`` bytes into normalized headers and row dicts."""
    if is_xlsx(raw):
        try:
            sheets = read_xlsx(raw)
        except InvalidSaftFileError:
            return [], []
        if not sheets:
            return [], []
        ordered = sorted(
            sheets,
            key=lambda s: (
                0 if any(kw in s.name.lower() for kw in preferred_sheets) else 1,
                s.name,
            ),
        )
        for sheet in ordered:
            headers, rows = _matrix_to_dict_rows(
                [list(r) for r in sheet.rows], expected_headers=expected_headers
            )
            if headers and rows and (not expected_headers or bool(set(headers) & expected_headers)):
                return headers, rows
        return _matrix_to_dict_rows(
            [list(r) for r in ordered[0].rows], expected_headers=expected_headers
        )

    matrix = _read_csv_matrix(raw)
    return _matrix_to_dict_rows(matrix, expected_headers=expected_headers)


def normalize_header(header: str) -> str:
    """Lowercase, trim, and normalize Norwegian characters in CSV/Excel column headers."""
    cleaned = header.strip().lower().lstrip("\ufeff*")
    cleaned = (
        cleaned.replace("æ", "ae")
        .replace("ø", "o")
        .replace("å", "a")
        .replace("-", "_")
        .replace("/", "_")
        .replace(" ", "_")
        .replace(".", "")
    )
    return re.sub(r"_+", "_", cleaned).strip("_")


def parse_decimal_text(raw: str, *, max_decimals: int = 2) -> Decimal | None:
    """Parse Norwegian or English decimal text (``1 234,56`` or ``1234.56``) into Decimal."""
    cleaned = _WHITESPACE_RE.sub("", raw.strip()).replace("\u2212", "-")
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        if cleaned.count(",") > 1:
            return None
        cleaned = cleaned.replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > 15:
        return None
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -max_decimals:
        return None
    return value


def check_money(value: Decimal, *, field_name: str, allow_zero: bool = False) -> Decimal:
    """Validate that a Decimal money value is finite, whole øre, and >= 0 (or > 0)."""
    if not value.is_finite() or abs(value.adjusted()) > 15:
        raise ValueError(f"{field_name} må være et gyldig tall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise ValueError(f"{field_name} kan ha maks to desimaler (øre)")
    if allow_zero:
        if value < ZERO:
            raise ValueError(f"{field_name} kan ikke være negativ")
    elif value <= ZERO:
        raise ValueError(f"{field_name} må være større enn null")
    try:
        return value.quantize(ORE)
    except InvalidOperation as error:
        raise ValueError(f"{field_name} må være et gyldig tall") from error

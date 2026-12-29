"""Shared internal helpers for :mod:`myntos.domain.skatt_ekstra`."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Awaitable, Callable
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.xml_safe import strip_illegal_xml_chars
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.errors import (
    CompanyNotFoundError,
    CompanyOrgnrLockedError,
    DuplicateAccountError,
    InactiveAccountError,
)
from myntos.domain.ledger.models import Account, Company, Journal
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError
from myntos.saft.errors import InvalidSaftFileError
from myntos.saft.xlsx_reader import is_xlsx, read_xlsx

ZERO = Decimal("0.00")
ORE = Decimal("0.01")
MAX_PG_INT32 = 2_147_483_647
ORGNR_CHANGED_DETAIL = "organisasjonsnummeret ble endret underveis. Prøv igjen."

PostIoCompanyVerifier = Callable[[AsyncSession, bool], Awaitable[Company]]


def is_valid_pg_int32(value: int) -> bool:
    """Return True when ``value`` is a positive signed 32-bit PostgreSQL ``INT4`` id."""
    return 1 <= value <= MAX_PG_INT32


def has_nul_byte(value: str | None) -> bool:
    """Return True when ``value`` contains a UTF-8 NUL byte forbidden by PostgreSQL."""
    return value is not None and "\x00" in value


async def reload_open_company(
    db: AsyncSession,
    *,
    company_id: int,
    lock: bool = False,
    expected_orgnr: str | None = None,
    post_io_verify: PostIoCompanyVerifier | None = None,
) -> Company:
    """Reload an open ``Company`` with ``populate_existing`` after ``release_db_before_io``.

    Delegates to ``post_io_verify`` (full ``User -> Company`` live auth guard)
    when supplied by an API route, and always enforces ``Company.closed_at IS NULL``,
    ``FOR NO KEY UPDATE`` when ``lock=True``, and optional ``expected_orgnr``
    consistency even for direct domain callers.
    """
    if post_io_verify is not None:
        verified = await post_io_verify(db, lock)
        if expected_orgnr is not None and verified.orgnr != expected_orgnr:
            raise CompanyOrgnrLockedError(ORGNR_CHANGED_DETAIL)
        return verified
    stmt = (
        select(Company)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if lock:
        stmt = stmt.with_for_update(key_share=True)
    fresh = await db.scalar(stmt)
    if fresh is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    if expected_orgnr is not None and fresh.orgnr != expected_orgnr:
        raise CompanyOrgnrLockedError(ORGNR_CHANGED_DETAIL)
    return fresh


MAX_MIGRATION_FILE_BYTES = 5 * 1024 * 1024  # 5 MiB upload cap for CSV/XLSX migration files
MAX_MIGRATION_ROWS = 5_000  # Row ceiling protecting against CSV/XLSX row-bomb uploads

BILAG_JOURNAL_ID = "BILAG"
BILAG_JOURNAL_DESCRIPTION = "Diverse regnskapsbilag"
BILAG_JOURNAL_TYPE = "diverse"

IMPORT_INPUT_VAT_ACCOUNT = "2711"

_WHITESPACE_RE = re.compile(r"[\s\u00a0\u2009\u202f]+")


async def ensure_bilag_journal(db: AsyncSession, company: Company) -> Journal:
    """Return the company's ``BILAG`` journal, creating it race-safely on first use."""
    stmt = (
        select(Journal)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id == BILAG_JOURNAL_ID,
        )
        .execution_options(populate_existing=True)
    )
    journal = await db.scalar(stmt)
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=BILAG_JOURNAL_ID,
            description=BILAG_JOURNAL_DESCRIPTION,
            journal_type=BILAG_JOURNAL_TYPE,
        )
        try:
            async with db.begin_nested():
                db.add(journal)
                await db.flush()
        except IntegrityError:
            journal = await db.scalar(stmt)
            if journal is None:
                raise
    return journal


async def ensure_import_vat_account(db: AsyncSession, company: Company) -> Account:
    """Return active account 2711 (Inngående mva, innførsel), creating it race-safely."""
    stmt = (
        select(Account)
        .where(
            Account.company_id == company.id,
            Account.account_number == IMPORT_INPUT_VAT_ACCOUNT,
        )
        .execution_options(populate_existing=True)
    )
    account = await db.scalar(stmt)
    if account is None:
        try:
            async with db.begin_nested():
                account = await kontoplan.create_account(
                    db,
                    company=company,
                    number=IMPORT_INPUT_VAT_ACCOUNT,
                    description="Inngående merverdiavgift, innførsel",
                )
        except (IntegrityError, DuplicateAccountError):
            account = await db.scalar(stmt)
            if account is None:
                raise
    if not account.is_active:
        raise InactiveAccountError(
            f"konto {IMPORT_INPUT_VAT_ACCOUNT} er deaktivert. "
            "Aktiver den i kontoplanen, eller velg en annen"
        )
    return account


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
    max_rows: int | None = None,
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
            if max_rows is not None and len(rows) > max_rows:
                raise InvalidMigrationDataError(
                    f"Filen har flere enn {max_rows} rader, som overstiger maksgrensen per import"
                )
    return [h for h in headers if h], rows


def _read_csv_matrix(raw: bytes, *, max_rows: int | None = None) -> list[list[str]]:
    """Decode raw CSV bytes and parse rows, rejecting NUL bytes, bad quoting, and row bombs."""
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
    # Allow up to 16 preamble/header lines above ``max_rows`` before stopping early.
    hard_limit = (max_rows + 16) if max_rows is not None else None
    rows_out: list[list[str]] = []
    non_empty_seen = 0
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            if any(cell.strip() for cell in row):
                non_empty_seen += 1
                if hard_limit is not None and non_empty_seen > hard_limit:
                    raise InvalidMigrationDataError(
                        f"Filen har flere enn {max_rows} rader, som overstiger maksgrensen per "
                        "import"
                    )
                rows_out.append(row)
        return rows_out
    except csv.Error as error:
        raise InvalidMigrationDataError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error


def parse_csv_rows(
    raw: bytes, *, max_rows: int | None = None
) -> tuple[list[str], list[dict[str, str]]]:
    """Parse raw CSV bytes into normalized lowercase header keys and row dicts."""
    matrix = _read_csv_matrix(raw, max_rows=max_rows)
    return _matrix_to_dict_rows(matrix, max_rows=max_rows)


def parse_tabular_rows(
    raw: bytes,
    *,
    preferred_sheets: tuple[str, ...] = (),
    expected_headers: frozenset[str] = frozenset(),
    max_rows: int | None = None,
) -> tuple[list[str], list[dict[str, str]]]:
    """Parse CSV or Excel ``.xlsx`` bytes into normalized headers and row dicts."""
    if is_xlsx(raw):
        try:
            sheets = read_xlsx(raw)
        except InvalidSaftFileError as error:
            raise InvalidMigrationDataError(str(error)) from error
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
                [list(r) for r in sheet.rows],
                expected_headers=expected_headers,
                max_rows=max_rows,
            )
            if headers and rows and (not expected_headers or bool(set(headers) & expected_headers)):
                return headers, rows
        return _matrix_to_dict_rows(
            [list(r) for r in ordered[0].rows],
            expected_headers=expected_headers,
            max_rows=max_rows,
        )

    matrix = _read_csv_matrix(raw, max_rows=max_rows)
    return _matrix_to_dict_rows(matrix, expected_headers=expected_headers, max_rows=max_rows)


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


def pick_first(row: dict[str, str], *keys: str) -> str:
    """Return the first non-empty string value in ``row`` matching ``keys``, XML-safe."""
    for key in keys:
        val = row.get(key)
        if val:
            cleaned = strip_illegal_xml_chars(val).strip()
            if cleaned:
                return cleaned
    return ""

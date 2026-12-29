"""Document numbering series, formatting, and § 5-1-3 sequence bounds."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.faktura.errors import InvalidNumberSeriesError, NumberSeriesConflictError
from myntos.domain.faktura.models import (
    DEFAULT_DOCUMENT_NUMBER_FORMAT,
    DEFAULT_DOCUMENT_PREFIX,
    DEFAULT_SEQUENTIAL_DIGITS,
    DEFAULT_YEAR_DIGITS,
    DEFAULT_YEAR_SEPARATOR,
    MAX_SEQUENTIAL_DIGITS,
    MAX_YEAR_DIGITS,
    MIN_SEQUENTIAL_DIGITS,
    MIN_YEAR_DIGITS,
    VALID_YEAR_SEPARATORS,
    DocumentNumberFormat,
    DocumentSeries,
    DocumentYearSeries,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.test_company import (
    TEST_DOCUMENT_PREFIX,
    strip_test_document_prefix,
)

# --- Issuing -------------------------------------------------------------------------

_MAX_SERIES_NUMBER = 999_999_999
# Optional alphanumeric prefix: 1-8 uppercase ASCII letters/digits starting with
# a letter, optionally ending with a single hyphen (e.g. "INV-", "FAK-", "A-", "INV").
# Maximum 9 characters keeps the longest formatted number (including "TEST-", a
# four-digit year, hyphen, and 9-digit counter = 28 chars) well inside
# SalesDocument.document_number (String(32)).
_DOCUMENT_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{0,7}-?$", re.ASCII)
_FALLBACK_YEAR_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{0,7}?(?=(?:19|20)\d{2}-\d+$)", re.ASCII)
_FALLBACK_HYPHEN_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9]{0,7}-", re.ASCII)
_FALLBACK_ALPHA_PREFIX_RE = re.compile(r"^[A-Z]{1,8}(?=\d)", re.ASCII)


def normalize_document_prefix(raw: str) -> str:
    """Trim, uppercase, and validate an optional custom invoice number prefix.

    Empty or whitespace-only input normalises to ``""`` (no prefix). Non-empty
    prefixes must match ``^[A-Z][A-Z0-9]{0,7}-?$`` (1-8 ASCII letters/digits
    starting with a letter, optionally followed by ``-``). ``TEST-`` is
    reserved for non-statutory practice invoices on test companies so real
    invoices are never misclassified as ``TESTFAKTURA``.
    """
    cleaned = raw.strip().upper()
    if not cleaned:
        return DEFAULT_DOCUMENT_PREFIX
    if not _DOCUMENT_PREFIX_RE.fullmatch(cleaned):
        raise InvalidNumberSeriesError(
            "prefiks må bestå av 1 til 8 bokstaver eller tall (A-Z, 0-9), starte med en "
            "bokstav, og kan valgfritt avsluttes med bindestrek (f.eks. «INV-» eller «FAK-»)"
        )
    if cleaned.startswith(TEST_DOCUMENT_PREFIX):
        raise InvalidNumberSeriesError(
            "prefikset «TEST-» er forbeholdt testforetak og kan ikke brukes på vanlige fakturaer"
        )
    return cleaned


def strip_document_prefix(
    document_number: str,
    *,
    prefix: str = DEFAULT_DOCUMENT_PREFIX,
) -> str:
    """Strip ``TEST-`` and an optional custom prefix before parsing sequence bounds."""
    core = strip_test_document_prefix(document_number)
    if prefix and core.startswith(prefix):
        return core[len(prefix) :]
    if core and not (core[0].isascii() and core[0].isdigit()):
        year_match = _FALLBACK_YEAR_PREFIX_RE.match(core)
        if year_match is not None:
            return core[year_match.end() :]
        hyphen_match = _FALLBACK_HYPHEN_PREFIX_RE.match(core)
        if hyphen_match is not None:
            return core[hyphen_match.end() :]
        alpha_match = _FALLBACK_ALPHA_PREFIX_RE.match(core)
        if alpha_match is not None:
            return core[alpha_match.end() :]
    return core


@dataclass(frozen=True)
class NumberSeriesStatus:
    """Snapshot of a company's invoice numbering settings and § 5-1-3 bounds."""

    number_format: DocumentNumberFormat
    prefix: str
    can_change_prefix: bool
    sequence_digits: int
    year_digits: int
    year_separator: str
    sequential_digits: int
    current_year: int
    next_number: int
    next_document_number: str
    minimum_next_number: int
    highest_issued_number: int | None
    sequential_next_number: int
    sequential_minimum_next_number: int
    sequential_highest_issued: int | None
    year_next_number: int
    year_minimum_next_number: int
    year_highest_issued: int | None
    issued_count: int


def format_document_number(
    number_format: DocumentNumberFormat,
    sequence: int,
    *,
    year: int,
    year_digits: int = DEFAULT_YEAR_DIGITS,
    year_separator: str = DEFAULT_YEAR_SEPARATOR,
    sequential_digits: int = DEFAULT_SEQUENTIAL_DIGITS,
    prefix: str = DEFAULT_DOCUMENT_PREFIX,
    is_test: bool = False,
) -> str:
    """Format a sequence integer according to ``number_format``, ``prefix``, and digit settings.

    ``YEAR_SEQUENCE`` prefixes the four-digit calendar year and optional
    separator (``"-"`` or ``""``), zero-padding the sequence to at least
    ``year_digits`` (2..6, growing naturally past the width without truncation).
    ``SEQUENTIAL`` outputs plain integers when ``sequential_digits == 1``
    (``1, 2, 1051``) or zero-padded integers for ``2..6`` (``0001, 0002``).
    An optional ``prefix`` (e.g. ``"INV-"`` or ``"FAK-"``) is prepended before
    the formatted body (e.g. ``"INV-2026-0001"`` or ``"FAK-1001"``).
    For test companies (``is_test=True``), prepends ``TEST-`` so internal
    ledger references can never be confused with a statutory § 5-1-3 series.
    """
    if number_format is DocumentNumberFormat.YEAR_SEQUENCE:
        body = f"{year}{year_separator}{sequence:0{year_digits}d}"
    elif sequential_digits > 1:
        body = f"{sequence:0{sequential_digits}d}"
    else:
        body = str(sequence)
    formatted = f"{prefix}{body}"
    return f"{TEST_DOCUMENT_PREFIX}{formatted}" if is_test else formatted


def _unseparated_year_sequence(
    num: str,
    issue_date: date | None,
    year_series_by_year: dict[int, int],
) -> tuple[int, int] | None:
    """Detect a ``YYYYNNNN`` number issued in ``year_sequence`` without a hyphen.

    Pure-digit numbers can come from either ``sequential`` or unseparated
    ``year_sequence`` (e.g. ``20260001``). Checking that the company has an
    active per-year counter row for ``issue_date.year`` whose counter already
    passed the suffix keeps unseparated yearly invoices out of the sequential
    floor calculation (so switching to ``sequential`` does not force a jump
    past 20 260 001).
    """
    if not (num.isascii() and num.isdigit()) or issue_date is None or len(num) < 6:
        return None
    year_prefix = str(issue_date.year)
    if not num.startswith(year_prefix):
        return None
    year_next = year_series_by_year.get(issue_date.year)
    if year_next is None or year_next <= 1:
        return None
    seq = int(num[4:])
    if 1 <= seq < year_next:
        return (issue_date.year, seq)
    return None


def _highest_issued_in_mode(
    issued_docs: Sequence[tuple[str, date | None]],
    *,
    number_format: DocumentNumberFormat,
    year: int,
    year_series_by_year: dict[int, int],
    prefix: str = DEFAULT_DOCUMENT_PREFIX,
) -> int | None:
    normalised_docs = [
        (strip_document_prefix(num, prefix=prefix), doc_date) for num, doc_date in issued_docs
    ]
    if number_format is DocumentNumberFormat.SEQUENTIAL:
        parsed = [
            int(num)
            for num, doc_date in normalised_docs
            if num.isascii()
            and num.isdigit()
            and _unseparated_year_sequence(num, doc_date, year_series_by_year) is None
        ]
        return max(parsed) if parsed else None
    year_prefix = f"{int(year)}-"
    parsed_year: list[int] = []
    for num, doc_date in normalised_docs:
        if num.startswith(year_prefix):
            suffix = num[len(year_prefix) :]
            if suffix.isascii() and suffix.isdigit():
                parsed_year.append(int(suffix))
                continue
        unsep = _unseparated_year_sequence(num, doc_date, year_series_by_year)
        if unsep is not None and unsep[0] == year:
            parsed_year.append(unsep[1])
    return max(parsed_year) if parsed_year else None


async def _issued_documents_meta(
    db: AsyncSession, company: Company
) -> list[tuple[str, date | None]]:
    rows = await db.execute(
        select(SalesDocument.document_number, SalesDocument.issue_date).where(
            SalesDocument.company_id == company.id,
            SalesDocument.status == InvoiceStatus.UTSTEDT,
            SalesDocument.document_number.is_not(None),
        )
    )
    return [(num, doc_date) for num, doc_date in rows if num is not None]


async def _year_series_map(db: AsyncSession, company: Company) -> dict[int, int]:
    rows = await db.execute(
        select(DocumentYearSeries.year, DocumentYearSeries.next_number).where(
            DocumentYearSeries.company_id == company.id
        )
    )
    return {int(year): int(nxt) for year, nxt in rows}


async def _lock_or_create_document_series(db: AsyncSession, company_id: int) -> DocumentSeries:
    """Lock or race-safely create the company's ``DocumentSeries`` counter row."""
    stmt = (
        select(DocumentSeries)
        .where(DocumentSeries.company_id == company_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    series = await db.scalar(stmt)
    if series is not None:
        return series
    try:
        async with db.begin_nested():
            created = DocumentSeries(
                company_id=company_id,
                number_format=DEFAULT_DOCUMENT_NUMBER_FORMAT,
                prefix=DEFAULT_DOCUMENT_PREFIX,
                year_digits=DEFAULT_YEAR_DIGITS,
                year_separator=DEFAULT_YEAR_SEPARATOR,
                sequential_digits=DEFAULT_SEQUENTIAL_DIGITS,
                next_number=1,
            )
            db.add(created)
            await db.flush()
    except IntegrityError:
        pass
    locked = await db.scalar(stmt)
    assert locked is not None  # noqa: S101
    return locked


async def _lock_or_create_year_series(
    db: AsyncSession, company_id: int, year: int
) -> DocumentYearSeries:
    """Lock or race-safely create ``DocumentYearSeries(company_id, year)``."""
    stmt = (
        select(DocumentYearSeries)
        .where(
            DocumentYearSeries.company_id == company_id,
            DocumentYearSeries.year == year,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    year_series = await db.scalar(stmt)
    if year_series is not None:
        return year_series
    try:
        async with db.begin_nested():
            created = DocumentYearSeries(company_id=company_id, year=year, next_number=1)
            db.add(created)
            await db.flush()
    except IntegrityError:
        pass
    locked = await db.scalar(stmt)
    assert locked is not None  # noqa: S101
    return locked


async def _next_document_number(db: AsyncSession, company: Company, *, issue_date: date) -> str:
    """Take the next number from the company's series for ``issue_date``.

    ``with_for_update`` locks the counter row for the rest of the transaction, so
    two concurrent issues queue rather than both reading the same value. First-ever
    row creation uses a savepoint retry on ``IntegrityError`` so concurrent first
    invoices never 500 on unique-constraint collisions.
    """
    series = await _lock_or_create_document_series(db, company.id)

    if series.number_format is DocumentNumberFormat.YEAR_SEQUENCE:
        year = issue_date.year
        year_series = await _lock_or_create_year_series(db, company.id, year)
        number = year_series.next_number
        year_series.next_number = number + 1
        await db.flush()
        return format_document_number(
            series.number_format,
            number,
            year=year,
            year_digits=series.year_digits,
            year_separator=series.year_separator,
            sequential_digits=series.sequential_digits,
            prefix=series.prefix,
            is_test=bool(getattr(company, "is_test", False)),
        )

    number = series.next_number
    series.next_number = number + 1
    await db.flush()
    return format_document_number(
        series.number_format,
        number,
        year=issue_date.year,
        year_digits=series.year_digits,
        year_separator=series.year_separator,
        sequential_digits=series.sequential_digits,
        prefix=series.prefix,
        is_test=bool(getattr(company, "is_test", False)),
    )


async def peek_next_document_number(
    db: AsyncSession, *, company: Company, on: date | None = None, offset: int = 0
) -> str:
    """What :func:`_next_document_number` would hand out on ``on``, without taking it.

    No lock and no write, because this is a preview for a form and not a claim on
    the series. Two people looking at a new invoice at the same time see the same
    number, and whichever issues first gets it, which is the honest outcome. The
    alternative, reserving on sight, would let an abandoned draft take a number
    out of the series and leave the gap an auditor reads as a deleted invoice.

    A company that has never configured or issued anything yet has no series row;
    new companies default to ``YEAR_SEQUENCE`` (``YYYY-0001``).
    """
    effective_date = on or oslo_today()
    series = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == company.id))
    fmt = series.number_format if series is not None else DEFAULT_DOCUMENT_NUMBER_FORMAT
    prefix = series.prefix if series is not None else DEFAULT_DOCUMENT_PREFIX
    year_digits = series.year_digits if series is not None else DEFAULT_YEAR_DIGITS
    year_separator = series.year_separator if series is not None else DEFAULT_YEAR_SEPARATOR
    sequential_digits = (
        series.sequential_digits if series is not None else DEFAULT_SEQUENTIAL_DIGITS
    )
    if fmt is DocumentNumberFormat.YEAR_SEQUENCE:
        year_next = await db.scalar(
            select(DocumentYearSeries.next_number).where(
                DocumentYearSeries.company_id == company.id,
                DocumentYearSeries.year == effective_date.year,
            )
        )
        return format_document_number(
            fmt,
            (year_next if year_next is not None else 1) + offset,
            year=effective_date.year,
            year_digits=year_digits,
            year_separator=year_separator,
            sequential_digits=sequential_digits,
            prefix=prefix,
            is_test=bool(getattr(company, "is_test", False)),
        )
    seq_next = series.next_number if series is not None else 1
    return format_document_number(
        fmt,
        seq_next + offset,
        year=effective_date.year,
        year_digits=year_digits,
        year_separator=year_separator,
        sequential_digits=sequential_digits,
        prefix=prefix,
        is_test=bool(getattr(company, "is_test", False)),
    )


async def get_number_series(
    db: AsyncSession,
    *,
    company: Company,
    today: date | None = None,
) -> NumberSeriesStatus:
    """Read the company's invoice numbering configuration and § 5-1-3 bounds."""
    effective_date = today or oslo_today()
    year = effective_date.year
    series = await db.scalar(select(DocumentSeries).where(DocumentSeries.company_id == company.id))
    year_series_by_year = await _year_series_map(db, company)
    issued_docs = await _issued_documents_meta(db, company)

    fmt = series.number_format if series is not None else DEFAULT_DOCUMENT_NUMBER_FORMAT
    prefix = series.prefix if series is not None else DEFAULT_DOCUMENT_PREFIX
    year_digits = series.year_digits if series is not None else DEFAULT_YEAR_DIGITS
    year_separator = series.year_separator if series is not None else DEFAULT_YEAR_SEPARATOR
    sequential_digits = (
        series.sequential_digits if series is not None else DEFAULT_SEQUENTIAL_DIGITS
    )

    seq_counter = series.next_number if series is not None else 1
    seq_highest = _highest_issued_in_mode(
        issued_docs,
        number_format=DocumentNumberFormat.SEQUENTIAL,
        year=year,
        year_series_by_year=year_series_by_year,
        prefix=prefix,
    )
    seq_min = max(seq_counter, (seq_highest + 1) if seq_highest is not None else 1)

    year_counter = year_series_by_year.get(year, 1)
    year_highest = _highest_issued_in_mode(
        issued_docs,
        number_format=DocumentNumberFormat.YEAR_SEQUENCE,
        year=year,
        year_series_by_year=year_series_by_year,
        prefix=prefix,
    )
    year_min = max(year_counter, (year_highest + 1) if year_highest is not None else 1)

    if fmt is DocumentNumberFormat.YEAR_SEQUENCE:
        active_next = year_counter
        active_min = year_min
        active_highest = year_highest
        active_digits = year_digits
    else:
        active_next = seq_counter
        active_min = seq_min
        active_highest = seq_highest
        active_digits = sequential_digits

    return NumberSeriesStatus(
        number_format=fmt,
        prefix=prefix,
        can_change_prefix=len(issued_docs) == 0,
        sequence_digits=active_digits,
        year_digits=year_digits,
        year_separator=year_separator,
        sequential_digits=sequential_digits,
        current_year=year,
        next_number=active_next,
        next_document_number=format_document_number(
            fmt,
            active_next,
            year=year,
            year_digits=year_digits,
            year_separator=year_separator,
            sequential_digits=sequential_digits,
            prefix=prefix,
            is_test=bool(getattr(company, "is_test", False)),
        ),
        minimum_next_number=active_min,
        highest_issued_number=active_highest,
        sequential_next_number=seq_counter,
        sequential_minimum_next_number=seq_min,
        sequential_highest_issued=seq_highest,
        year_next_number=year_counter,
        year_minimum_next_number=year_min,
        year_highest_issued=year_highest,
        issued_count=len(issued_docs),
    )


async def update_number_series(
    db: AsyncSession,
    *,
    company: Company,
    number_format: DocumentNumberFormat | None = None,
    prefix: str | None = None,
    next_number: int | None = None,
    year: int | None = None,
    sequence_digits: int | None = None,
    year_separator: str | None = None,
    today: date | None = None,
) -> NumberSeriesStatus:
    """Update a company's invoice numbering format, prefix, digit width, separator, and/or counter.

    Enforces bokføringsforskriften § 5-1-3:
    - Already-issued documents are never altered.
    - Changing ``prefix`` is only allowed before the company has issued its
      first invoice or credit note, keeping the company's series consistent
      across formats and cross-year backdating. Re-sending the current prefix
      (or omitting ``prefix``) remains allowed after documents are issued.
    - Switching between ``year_sequence`` (e.g. ``2026-0001``, ``20260001``, or
      ``INV-2026-0001``) and ``sequential`` (e.g. ``1, 2, 3``, ``0001, 0002``,
      or ``FAK-1001``) preserves each format's own monotonic counter and digit
      preferences so neither series can ever collide with an already-issued
      number.
    - ``next_number`` may only move forward within the chosen format (and year
      for ``year_sequence``), never backwards or onto an already-issued
      document number.
    """
    effective_date = today or oslo_today()
    if next_number is not None:
        if next_number < 1:
            raise InvalidNumberSeriesError("neste fakturanummer må være minst 1")
        if next_number > _MAX_SERIES_NUMBER:
            raise InvalidNumberSeriesError("neste fakturanummer er for høyt")
    if year is not None and not 1900 <= year <= 9999:
        raise InvalidNumberSeriesError("årstallet må være et firesifret årstall")

    normalised_prefix = normalize_document_prefix(prefix) if prefix is not None else None

    series = await _lock_or_create_document_series(db, company.id)

    target_format = number_format if number_format is not None else series.number_format
    target_prefix = normalised_prefix if normalised_prefix is not None else series.prefix
    if target_format is DocumentNumberFormat.SEQUENTIAL:
        if year is not None:
            raise InvalidNumberSeriesError(
                "årstall kan bare oppgis for årstallsserien, ikke for fortløpende serie"
            )
        if year_separator is not None:
            raise InvalidNumberSeriesError(
                "skilletegn kan bare brukes sammen med årstall og løpenummer"
            )
        if sequence_digits is not None and not (
            MIN_SEQUENTIAL_DIGITS <= sequence_digits <= MAX_SEQUENTIAL_DIGITS
        ):
            raise InvalidNumberSeriesError(
                f"antall sifre for fortløpende serie må være mellom {MIN_SEQUENTIAL_DIGITS} "
                f"og {MAX_SEQUENTIAL_DIGITS}"
            )
    else:
        if sequence_digits is not None and not (
            MIN_YEAR_DIGITS <= sequence_digits <= MAX_YEAR_DIGITS
        ):
            raise InvalidNumberSeriesError(
                f"antall sifre for årstallsserien må være mellom {MIN_YEAR_DIGITS} "
                f"og {MAX_YEAR_DIGITS}"
            )
        if year_separator is not None and year_separator not in VALID_YEAR_SEPARATORS:
            raise InvalidNumberSeriesError(
                "skilletegn må være bindestrek («-») eller uten skilletegn"
            )

    target_year = year if year is not None else effective_date.year
    target_year_digits = (
        sequence_digits
        if target_format is DocumentNumberFormat.YEAR_SEQUENCE and sequence_digits is not None
        else series.year_digits
    )
    target_year_separator = (
        year_separator
        if target_format is DocumentNumberFormat.YEAR_SEQUENCE and year_separator is not None
        else series.year_separator
    )
    target_sequential_digits = (
        sequence_digits
        if target_format is DocumentNumberFormat.SEQUENTIAL and sequence_digits is not None
        else series.sequential_digits
    )

    issued_docs = await _issued_documents_meta(db, company)
    if target_prefix != series.prefix and issued_docs:
        raise NumberSeriesConflictError(
            "kan ikke endre prefiks etter at det allerede er utstedt fakturaer eller "
            "kreditnotaer (bokføringsforskriften § 5-1-3 krever en sammenhengende nummerserie)"
        )

    issued_set = {num for num, _ in issued_docs}
    year_series_by_year = await _year_series_map(db, company)
    is_test = bool(getattr(company, "is_test", False))

    if target_format is DocumentNumberFormat.YEAR_SEQUENCE:
        year_series = await _lock_or_create_year_series(db, company.id, target_year)
        current_counter = year_series.next_number
        highest_issued = _highest_issued_in_mode(
            issued_docs,
            number_format=DocumentNumberFormat.YEAR_SEQUENCE,
            year=target_year,
            year_series_by_year=year_series_by_year,
            prefix=target_prefix,
        )
        # When switching to unseparated YYYYNNNN format, avoid colliding with
        # already-issued sequential numbers sharing either target_year or any
        # other calendar year (otherwise the first issue in that year would hit
        # uq_sales_document_company_id with a 500 IntegrityError).
        if target_year_separator == "":
            for raw_num, _ in issued_docs:
                core = strip_document_prefix(raw_num, prefix=target_prefix)
                if not (core.isascii() and core.isdigit() and len(core) >= 5):
                    continue
                prefix_year = int(core[:4])
                if not (1900 <= prefix_year <= 9999):
                    continue
                seq = int(core[4:])
                if seq < 1:
                    continue
                if (
                    format_document_number(
                        DocumentNumberFormat.YEAR_SEQUENCE,
                        seq,
                        year=prefix_year,
                        year_digits=target_year_digits,
                        year_separator="",
                        prefix=target_prefix,
                        is_test=is_test,
                    )
                    != raw_num
                ):
                    continue
                if prefix_year == target_year:
                    highest_issued = seq if highest_issued is None else max(highest_issued, seq)
                elif seq >= year_series_by_year.get(prefix_year, 1):
                    raise NumberSeriesConflictError(
                        f"fakturanummer {raw_num} er allerede utstedt; velg et høyere neste "
                        f"nummer eller et annet format"
                    )
        minimum_allowed = max(
            current_counter, (highest_issued + 1) if highest_issued is not None else 1
        )
        if next_number is not None and next_number < minimum_allowed:
            formatted_min = format_document_number(
                DocumentNumberFormat.YEAR_SEQUENCE,
                minimum_allowed,
                year=target_year,
                year_digits=target_year_digits,
                year_separator=target_year_separator,
                prefix=target_prefix,
                is_test=is_test,
            )
            raise NumberSeriesConflictError(
                f"kan ikke sette neste løpenummer til {next_number} for {target_year}: "
                f"fakturaserien kan ikke gå bakover (neste tillatte nummer er minst "
                f"{minimum_allowed}, dvs. {formatted_min})"
            )
        desired = max(next_number if next_number is not None else current_counter, minimum_allowed)
        candidate = format_document_number(
            DocumentNumberFormat.YEAR_SEQUENCE,
            desired,
            year=target_year,
            year_digits=target_year_digits,
            year_separator=target_year_separator,
            prefix=target_prefix,
            is_test=is_test,
        )
        if candidate in issued_set:
            raise NumberSeriesConflictError(
                f"fakturanummer {candidate} er allerede utstedt; velg et høyere neste nummer "
                f"eller et annet format"
            )
        series.number_format = DocumentNumberFormat.YEAR_SEQUENCE
        series.prefix = target_prefix
        series.year_digits = target_year_digits
        series.year_separator = target_year_separator
        year_series.next_number = desired
    else:
        current_counter = series.next_number
        highest_issued = _highest_issued_in_mode(
            issued_docs,
            number_format=DocumentNumberFormat.SEQUENTIAL,
            year=effective_date.year,
            year_series_by_year=year_series_by_year,
            prefix=target_prefix,
        )
        minimum_allowed = max(
            current_counter, (highest_issued + 1) if highest_issued is not None else 1
        )
        if next_number is not None and next_number < minimum_allowed:
            formatted_min = format_document_number(
                DocumentNumberFormat.SEQUENTIAL,
                minimum_allowed,
                year=effective_date.year,
                sequential_digits=target_sequential_digits,
                prefix=target_prefix,
                is_test=is_test,
            )
            raise NumberSeriesConflictError(
                f"kan ikke sette neste fakturanummer til {next_number}: fakturaserien kan ikke "
                f"gå bakover (neste tillatte nummer er minst {minimum_allowed}, "
                f"dvs. {formatted_min})"
            )
        desired = max(next_number if next_number is not None else current_counter, minimum_allowed)
        candidate = format_document_number(
            DocumentNumberFormat.SEQUENTIAL,
            desired,
            year=effective_date.year,
            sequential_digits=target_sequential_digits,
            prefix=target_prefix,
            is_test=is_test,
        )
        if candidate in issued_set:
            raise NumberSeriesConflictError(
                f"fakturanummer {candidate} er allerede utstedt; velg et høyere neste nummer "
                f"eller et annet format"
            )
        series.number_format = DocumentNumberFormat.SEQUENTIAL
        series.prefix = target_prefix
        series.sequential_digits = target_sequential_digits
        series.next_number = desired

    await db.flush()
    return await get_number_series(
        db,
        company=company,
        today=date(target_year, effective_date.month, min(effective_date.day, 28))
        if year is not None and year != effective_date.year
        else effective_date,
    )

"""Invoice number continuation (bokføringsforskriften § 5-1-3)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import oslo_today
from myntos.domain.faktura.models import DocumentNumberFormat
from myntos.domain.faktura.service import numbering as faktura_numbering
from myntos.domain.ledger.models import Company
from myntos.domain.skatt_ekstra.errors import (
    InvalidMigrationDataError,
    InvoiceStartNumberConflictError,
)


@dataclass(frozen=True)
class InvoiceStartNumberResult:
    previous_next_number: int
    next_number: int
    highest_issued_number: int | None


async def set_invoice_start_number(
    db: AsyncSession,
    *,
    company: Company,
    start_number: int,
) -> InvoiceStartNumberResult:
    """Safely advance ``DocumentSeries.next_number`` without ever going backwards.

    Enforces bokføringsforskriften § 5-1-3: the next invoice number can move
    forward (e.g., to continue a series migrated from Fiken or Tripletex), but
    can never move below the current ``next_number`` or at/below any already-issued
    sequential invoice number in this company. Uses
    :func:`faktura_numbering._highest_issued_in_mode` so unseparated
    ``YEAR_SEQUENCE`` numbers such as ``"20260001"`` are not misread as
    sequential integer ``20260001``.
    """
    if start_number < 1:
        raise InvalidMigrationDataError("startnummer for fakturaserien må være minst 1")
    if start_number > 999_999_999:
        raise InvalidMigrationDataError("startnummer for fakturaserien er for høyt")

    series = await faktura_numbering._lock_or_create_document_series(db, company.id)
    previous_next = series.next_number

    issued_docs = await faktura_numbering._issued_documents_meta(db, company)
    year_series_by_year = await faktura_numbering._year_series_map(db, company)
    today_year = oslo_today().year
    highest_issued = faktura_numbering._highest_issued_in_mode(
        issued_docs,
        number_format=DocumentNumberFormat.SEQUENTIAL,
        year=today_year,
        year_series_by_year=year_series_by_year,
        prefix=series.prefix,
    )

    minimum_allowed = max(previous_next, (highest_issued + 1) if highest_issued is not None else 1)
    if start_number < minimum_allowed:
        raise InvoiceStartNumberConflictError(
            f"kan ikke sette startnummer til {start_number}: fakturaserien kan ikke gå "
            f"bakover (neste tillatte nummer er minst {minimum_allowed})"
        )

    candidate = faktura_numbering.format_document_number(
        DocumentNumberFormat.SEQUENTIAL,
        start_number,
        year=today_year,
        sequential_digits=series.sequential_digits,
        prefix=series.prefix,
        is_test=bool(getattr(company, "is_test", False)),
    )
    if candidate in {num for num, _ in issued_docs}:
        raise InvoiceStartNumberConflictError(
            f"fakturanummer {candidate} er allerede utstedt; velg et annet startnummer"
        )

    series.number_format = DocumentNumberFormat.SEQUENTIAL
    series.next_number = start_number
    await db.flush()

    return InvoiceStartNumberResult(
        previous_next_number=previous_next,
        next_number=series.next_number,
        highest_issued_number=highest_issued,
    )

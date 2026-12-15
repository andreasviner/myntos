"""Invoice number continuation (bokføringsforskriften § 5-1-3)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.models import (
    DocumentNumberFormat,
    DocumentSeries,
    InvoiceStatus,
    SalesDocument,
)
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
    invoice number in this company.
    """
    if start_number < 1:
        raise InvalidMigrationDataError("startnummer for fakturaserien må være minst 1")
    if start_number > 999_999_999:
        raise InvalidMigrationDataError("startnummer for fakturaserien er for høyt")

    series = await db.scalar(
        select(DocumentSeries).where(DocumentSeries.company_id == company.id).with_for_update()
    )
    previous_next = series.next_number if series is not None else 1

    issued_numbers = list(
        await db.scalars(
            select(SalesDocument.document_number).where(
                SalesDocument.company_id == company.id,
                SalesDocument.status == InvoiceStatus.UTSTEDT,
                SalesDocument.document_number.is_not(None),
            )
        )
    )
    numeric_issued = [int(num) for num in issued_numbers if num is not None and num.isdigit()]
    highest_issued = max(numeric_issued) if numeric_issued else None

    minimum_allowed = max(previous_next, (highest_issued + 1) if highest_issued is not None else 1)
    if start_number < minimum_allowed:
        raise InvoiceStartNumberConflictError(
            f"kan ikke sette startnummer til {start_number}: fakturaserien kan ikke gå "
            f"bakover (neste tillatte nummer er minst {minimum_allowed})"
        )

    if series is None:
        series = DocumentSeries(
            company_id=company.id,
            number_format=DocumentNumberFormat.SEQUENTIAL,
            next_number=start_number,
        )
        db.add(series)
    else:
        series.number_format = DocumentNumberFormat.SEQUENTIAL
        series.next_number = start_number
    await db.flush()

    return InvoiceStartNumberResult(
        previous_next_number=previous_next,
        next_number=series.next_number,
        highest_issued_number=highest_issued,
    )

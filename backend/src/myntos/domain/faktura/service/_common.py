"""Shared logger, precision constants, dataclasses, and document read queries."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, undefer

from myntos.domain.faktura.errors import InvoiceNotDraftError, InvoiceNotFoundError
from myntos.domain.faktura.models import (
    DEFAULT_UNIT_CODE,
    DocumentType,
    InvoiceStatus,
    SalesDocument,
)
from myntos.domain.faktura.totals import nok_restatement, totals
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO

logger = logging.getLogger("myntos.domain.faktura.service")

# A quantity may be fractional but not unbounded -- six decimals is what the
# column holds, and more than that is a typo rather than a measurement.
_QUANTITY_EXPONENT = -6
_PRICE_EXPONENT = -4
_RATE_EXPONENT = -6
_EXCHANGE_RATE_EXPONENT = -8
_MONEY_EXPONENT = -2


@dataclass(frozen=True)
class LineInput:
    """One line as the caller supplies it, before it is priced and taxed."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    tax_code: str
    unit_code: str = DEFAULT_UNIT_CODE
    discount_rate: Decimal = ZERO
    income_account_number: str | None = None


@dataclass(frozen=True)
class CreditSummary:
    """Credit notes issued against a single sales invoice."""

    document_ids: tuple[int, ...]
    credited_amount: Decimal
    credited_amount_nok: Decimal = ZERO


# --- Reading -----------------------------------------------------------------------


def _normalize_note(note: str | None) -> str | None:
    """Normalise pasted line endings while keeping intentional blank lines."""
    if note is None:
        return None
    normalised = note.replace("\r\n", "\n").replace("\r", "\n").strip()
    return normalised or None


def _document_query() -> Select[tuple[SalesDocument]]:
    return select(SalesDocument).options(
        selectinload(SalesDocument.lines),
        selectinload(SalesDocument.party),
        selectinload(SalesDocument.project),
    )


async def get_document(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    include_ehf: bool = False,
) -> SalesDocument:
    """One document belonging to ``company``, with its lines loaded.

    Scoped to the company, so a document id from another tenant is simply not
    found: the same answer as one that never existed. Pass ``include_ehf=True``
    only when the caller actually needs the frozen XML bytes (download/send),
    because ``ehf_xml`` is deferred to avoid transferring base64 attachment
    payloads on ordinary reads.
    """
    query = _document_query()
    if include_ehf:
        query = query.options(undefer(SalesDocument.ehf_xml))
    document = await db.scalar(
        query.where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
    )
    if document is None:
        raise InvoiceNotFoundError("finner ikke fakturaen")
    return document


async def list_documents(
    db: AsyncSession,
    *,
    company: Company,
    status: InvoiceStatus | None = None,
    document_type: DocumentType | None = None,
    party_pk: int | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    limit: int | None = 100,
    offset: int = 0,
) -> list[SalesDocument]:
    """The invoice book, newest first.

    Drafts sort by creation and issued documents by number, but both come back in
    one list ordered by id, which for this table is the same as chronological,
    and avoids a sort key that is NULL for half the rows.
    """
    query = _document_query().where(SalesDocument.company_id == company.id)
    if status is not None:
        query = query.where(SalesDocument.status == status)
    if document_type is not None:
        query = query.where(SalesDocument.document_type == document_type)
    if party_pk is not None:
        query = query.where(SalesDocument.party_id == party_pk)
    if from_date is not None:
        query = query.where(SalesDocument.issue_date >= from_date)
    if to_date is not None:
        query = query.where(SalesDocument.issue_date <= to_date)
    if search is not None and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.where(
            or_(
                SalesDocument.document_number.ilike(pattern),
                SalesDocument.buyer_name.ilike(pattern),
                SalesDocument.buyer_orgnr.ilike(pattern),
                SalesDocument.payment_reference.ilike(pattern),
                SalesDocument.buyer_reference.ilike(pattern),
                SalesDocument.order_reference.ilike(pattern),
                SalesDocument.sales_order_reference.ilike(pattern),
                SalesDocument.project_reference.ilike(pattern),
            )
        )
    query = query.order_by(SalesDocument.id.desc())
    if offset > 0:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
    result = await db.scalars(query)
    return list(result)


async def credit_summaries(
    db: AsyncSession, document_pks: Sequence[int]
) -> dict[int, CreditSummary]:
    """``{invoice id: CreditSummary}`` across all credit notes referencing ``document_pks``."""
    if not document_pks:
        return {}
    notes = list(
        await db.scalars(
            _document_query()
            .where(SalesDocument.credits_document_pk.in_(document_pks))
            .order_by(SalesDocument.id)
        )
    )
    grouped: dict[int, list[SalesDocument]] = {}
    for note in notes:
        if note.credits_document_pk is not None:
            grouped.setdefault(note.credits_document_pk, []).append(note)

    def _note_nok(note: SalesDocument) -> Decimal:
        restated = nok_restatement(note)
        return restated.payable_nok if restated is not None else totals(note).payable

    return {
        invoice_id: CreditSummary(
            document_ids=tuple(note.id for note in cn_list),
            credited_amount=sum((totals(note).payable for note in cn_list), start=ZERO),
            credited_amount_nok=sum((_note_nok(note) for note in cn_list), start=ZERO),
        )
        for invoice_id, cn_list in grouped.items()
    }


async def credited_by(db: AsyncSession, document_pks: Sequence[int]) -> dict[int, int]:
    """``{invoice id: latest credit note id}`` for the given documents."""
    if not document_pks:
        return {}
    rows = await db.execute(
        select(SalesDocument.credits_document_pk, SalesDocument.id)
        .where(SalesDocument.credits_document_pk.in_(document_pks))
        .order_by(SalesDocument.id)
    )
    return {credited: note for credited, note in rows if credited is not None}


def _assert_draft(document: SalesDocument) -> None:
    if document.is_issued:
        raise InvoiceNotDraftError(
            f"faktura {document.document_number} er utstedt og kan ikke endres; "
            f"en utstedt faktura rettes med kreditnota"
        )

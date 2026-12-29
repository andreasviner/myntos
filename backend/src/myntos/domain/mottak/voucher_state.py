"""Detecting reversed ledger vouchers linked to booked Mottak and Peppol inbox items.

When a user books an incoming e-mail/uploaded document or EHF invoice and later
reverses the resulting voucher (either via ``POST .../cashflow/{id}/reversal``
or via ``POST .../leverandorfaktura/{id}/reverser``), the inbox row still
carries ``status = bokfort`` and the reversed ``voucher_id``. This module
checks whether a linked voucher (including any ``PUT .../cashflow/{id}``
replacement chain via ``corrects_transaction_pk``) still stands, so inbox views,
counts, reopen, dismiss, and re-booking treat reversed-voucher rows as unbooked
without requiring read endpoints to mutate database rows.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import and_, inspect, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.ledger.models import Journal, Transaction
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentStatus
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument


async def reversed_voucher_ids(
    db: AsyncSession,
    *,
    company_id: int,
    voucher_ids: Sequence[int],
) -> set[int]:
    """Return the subset of ``voucher_ids`` reversed with no standing replacement.

    Walks ``corrects_transaction_pk`` chains within ``company_id`` so editing a
    booked cash-flow voucher via ``PUT .../cashflow/{id}`` (which posts a
    reversal plus a standing replacement) keeps the inbox item marked booked,
    while reversing without replacement marks the inbox item reopenable.
    """
    unique_ids = sorted({int(vid) for vid in voucher_ids})
    if not unique_ids:
        return set()

    frontier: dict[int, int] = {vid: vid for vid in unique_ids}
    visited: dict[int, set[int]] = {vid: {vid} for vid in unique_ids}
    fully_reversed: set[int] = set()

    while frontier:
        current_ids = sorted(set(frontier.values()))
        rev_now = {
            int(pk)
            for pk in await db.scalars(
                select(Transaction.reverses_transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company_id,
                    Transaction.posted_at.is_not(None),
                    Transaction.reverses_transaction_pk.in_(current_ids),
                )
            )
            if pk is not None
        }
        # Any chain whose active head is not reversed still stands.
        still_reversed = {orig: cur for orig, cur in frontier.items() if cur in rev_now}
        if not still_reversed:
            break

        rev_targets = sorted(set(still_reversed.values()))
        repl_rows = (
            await db.execute(
                select(Transaction.corrects_transaction_pk, Transaction.id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company_id,
                    Transaction.posted_at.is_not(None),
                    Transaction.corrects_transaction_pk.in_(rev_targets),
                )
                .order_by(Transaction.id.desc())
            )
        ).all()
        replacement_by_orig: dict[int, int] = {}
        for corrects_pk, tx_id in repl_rows:
            if corrects_pk is not None and int(corrects_pk) not in replacement_by_orig:
                replacement_by_orig[int(corrects_pk)] = int(tx_id)

        next_frontier: dict[int, int] = {}
        for orig, cur in still_reversed.items():
            repl = replacement_by_orig.get(cur)
            if repl is None or repl in visited[orig]:
                fully_reversed.add(orig)
            else:
                visited[orig].add(repl)
                next_frontier[orig] = repl
        frontier = next_frontier

    return fully_reversed


async def is_transaction_reversed(
    db: AsyncSession,
    *,
    company_id: int,
    voucher: Transaction,
) -> bool:
    """True when ``voucher`` is itself a reversal or has a posted reversal in ``company_id``."""
    if voucher.reverses_transaction_pk is not None:
        return True
    rev_pk = await db.scalar(
        select(Transaction.id)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company_id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk == voucher.id,
        )
        .limit(1)
    )
    return rev_pk is not None


async def is_voucher_reversed(
    db: AsyncSession,
    *,
    company_id: int,
    voucher_id: int | None,
) -> bool:
    """True when ``voucher_id`` is absent or fully reversed with no standing replacement."""
    if voucher_id is None:
        return True
    return voucher_id in await reversed_voucher_ids(
        db, company_id=company_id, voucher_ids=[voucher_id]
    )


async def reversed_booked_mail_vouchers(db: AsyncSession, *, company_id: int) -> set[int]:
    """Return ``voucher_id``s of ``bokfort`` Mottak items whose voucher is reversed."""
    rev_tx = aliased(Transaction)
    candidates = [
        int(vid)
        for vid in await db.scalars(
            select(IncomingMailDocument.voucher_id)
            .distinct()
            .join(rev_tx, rev_tx.reverses_transaction_pk == IncomingMailDocument.voucher_id)
            .join(Journal, Journal.id == rev_tx.journal_id)
            .where(
                IncomingMailDocument.company_id == company_id,
                IncomingMailDocument.status == MailDocumentStatus.BOKFORT,
                IncomingMailDocument.voucher_id.is_not(None),
                Journal.company_id == company_id,
                rev_tx.posted_at.is_not(None),
            )
        )
        if vid is not None
    ]
    if not candidates:
        return set()
    return await reversed_voucher_ids(db, company_id=company_id, voucher_ids=candidates)


async def reversed_booked_peppol_vouchers(db: AsyncSession, *, company_id: int) -> set[int]:
    """Return ``voucher_id``s of ``bokfort`` Peppol EHF items whose voucher is reversed."""
    rev_tx = aliased(Transaction)
    candidates = [
        int(vid)
        for vid in await db.scalars(
            select(PeppolIncomingDocument.voucher_id)
            .distinct()
            .join(rev_tx, rev_tx.reverses_transaction_pk == PeppolIncomingDocument.voucher_id)
            .join(Journal, Journal.id == rev_tx.journal_id)
            .where(
                PeppolIncomingDocument.company_id == company_id,
                PeppolIncomingDocument.status == IncomingStatus.BOKFORT,
                PeppolIncomingDocument.voucher_id.is_not(None),
                Journal.company_id == company_id,
                rev_tx.posted_at.is_not(None),
            )
        )
        if vid is not None
    ]
    if not candidates:
        return set()
    return await reversed_voucher_ids(db, company_id=company_id, voucher_ids=candidates)


async def reversed_booked_counts_by_company(
    db: AsyncSession, *, company_ids: Sequence[int]
) -> dict[int, int]:
    """Count ``bokfort`` EHF + Mottak docs per company whose booked voucher was reversed."""
    ids = list(company_ids)
    if not ids:
        return {}
    counts: dict[int, int] = {}
    rev_tx = aliased(Transaction)

    for model, booked_status in (
        (PeppolIncomingDocument, IncomingStatus.BOKFORT),
        (IncomingMailDocument, MailDocumentStatus.BOKFORT),
    ):
        rows = (
            await db.execute(
                select(model.company_id, model.id, model.voucher_id)
                .distinct()
                .join(rev_tx, rev_tx.reverses_transaction_pk == model.voucher_id)
                .join(Journal, Journal.id == rev_tx.journal_id)
                .where(
                    model.company_id.in_(ids),
                    model.status == booked_status,
                    model.voucher_id.is_not(None),
                    Journal.company_id == model.company_id,
                    rev_tx.posted_at.is_not(None),
                )
            )
        ).all()
        if not rows:
            continue
        by_company: dict[int, list[int]] = defaultdict(list)
        for cid, _doc_id, vid in rows:
            if vid is not None:
                by_company[int(cid)].append(int(vid))
        for cid, doc_vids in by_company.items():
            reopened = await reversed_voucher_ids(db, company_id=cid, voucher_ids=doc_vids)
            extra = sum(1 for vid in doc_vids if vid in reopened)
            if extra:
                counts[cid] = counts.get(cid, 0) + extra
    return counts


def project_unbooked_mail(db: AsyncSession, doc: IncomingMailDocument) -> IncomingMailDocument:
    """Detach ``doc`` and project it as ``ny`` without writing during read queries."""
    if inspect(doc).persistent:
        db.expunge(doc)
    doc.status = MailDocumentStatus.NY
    doc.voucher_id = None
    doc.booked_at = None
    return doc


def project_unbooked_peppol(
    db: AsyncSession, doc: PeppolIncomingDocument
) -> PeppolIncomingDocument:
    """Detach ``doc`` and project it as ``ny`` without writing during read queries."""
    if inspect(doc).persistent:
        db.expunge(doc)
    doc.status = IncomingStatus.NY
    doc.voucher_id = None
    doc.booked_at = None
    return doc


def apply_status_filter(
    stmt: Any,
    model: type[IncomingMailDocument] | type[PeppolIncomingDocument],
    *,
    status: object | None,
    ny_status: object,
    bokfort_status: object,
    reopened_vids: set[int],
    exclude_status: object | None = None,
) -> Any:
    """Apply inbox status filtering treating reversed-voucher ``bokfort`` rows as ``ny``."""
    if status is ny_status:
        if reopened_vids:
            return stmt.where(
                or_(
                    model.status == ny_status,
                    and_(model.status == bokfort_status, model.voucher_id.in_(reopened_vids)),
                )
            )
        return stmt.where(model.status == ny_status)
    if status is bokfort_status:
        stmt = stmt.where(model.status == bokfort_status)
        if reopened_vids:
            return stmt.where(
                or_(model.voucher_id.is_(None), model.voucher_id.not_in(reopened_vids))
            )
        return stmt
    if status is not None:
        return stmt.where(model.status == status)
    if exclude_status is not None:
        return stmt.where(model.status != exclude_status)
    return stmt

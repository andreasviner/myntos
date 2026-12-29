"""Reallocation-chain graph traversal and canonical lock acquisition helpers.

Split out of :mod:`myntos.domain.faktura.payments.reversals` to keep each module
focused and under the modularity limit. All helpers remain re-exported from
:mod:`myntos.domain.faktura.payments.reversals`.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.models import DocumentType, InvoiceStatus, SalesDocument
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import PAYMENT_REALLOCATION_VOUCHER_TYPE
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO

from .settlements import _NON_PAYMENT_VOUCHER_TYPES


async def _find_terminal_downstream_reallocations(
    db: AsyncSession,
    *,
    company: Company,
    source_doc_ids: Sequence[int],
) -> tuple[list[tuple[int, int]], set[int]]:
    """Find standing terminal ``betalingsomforing`` vouchers downstream of ``source_doc_ids``.

    When a paid invoice is redated one or more times, each date change posts a
    ``PAYMENT_REALLOCATION_VOUCHER_TYPE`` voucher (Dr 1500 source invoice, Cr
    1500 replacement invoice). Walking forward from ``source_doc_ids`` collects
    every involved ``SalesDocument.id`` and returns the terminal
    ``(realloc_voucher_pk, target_document_pk)`` pairs whose target invoice has
    no further standing outgoing reallocation.
    """
    frontier: set[int] = {int(doc_id) for doc_id in source_doc_ids}
    touched_docs: set[int] = set(frontier)
    visited_docs: set[int] = set()
    outgoing_by_doc: dict[int, set[tuple[int, int]]] = {}
    all_edges: list[tuple[int, int, int]] = []
    seen_reallocs: set[int] = set()

    while frontier:
        batch = sorted(frontier - visited_docs)
        if not batch:
            break
        visited_docs.update(batch)
        frontier = set()

        rows = (
            await db.execute(
                select(
                    Transaction.id,
                    Transaction.reverses_transaction_pk,
                    TransactionLine.settles_document_pk,
                    TransactionLine.debit,
                )
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Transaction.voucher_type == PAYMENT_REALLOCATION_VOUCHER_TYPE,
                    TransactionLine.settles_document_pk.in_(batch),
                )
            )
        ).all()
        reversed_reallocs = {
            int(r.reverses_transaction_pk) for r in rows if r.reverses_transaction_pk is not None
        }
        standing_realloc_ids = sorted(
            {
                int(r.id)
                for r in rows
                if r.reverses_transaction_pk is None
                and int(r.id) not in reversed_reallocs
                and (r.debit or ZERO) > ZERO
                and int(r.id) not in seen_reallocs
            }
        )
        if not standing_realloc_ids:
            continue

        already_rev_extra = {
            int(pk)
            for pk in await db.scalars(
                select(Transaction.reverses_transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    Transaction.reverses_transaction_pk.in_(standing_realloc_ids),
                )
            )
            if pk is not None
        }
        standing_realloc_ids = [rid for rid in standing_realloc_ids if rid not in already_rev_extra]
        if not standing_realloc_ids:
            continue
        seen_reallocs.update(standing_realloc_ids)

        line_rows = (
            await db.execute(
                select(
                    TransactionLine.transaction_pk,
                    TransactionLine.settles_document_pk,
                    TransactionLine.debit,
                    TransactionLine.credit,
                ).where(
                    TransactionLine.transaction_pk.in_(standing_realloc_ids),
                    TransactionLine.settles_document_pk.is_not(None),
                )
            )
        ).all()
        srcs_by_tx: dict[int, set[int]] = {}
        tgts_by_tx: dict[int, set[int]] = {}
        for tx_pk, doc_pk, deb, cred in line_rows:
            if doc_pk is None:
                continue
            if (deb or ZERO) > ZERO:
                srcs_by_tx.setdefault(int(tx_pk), set()).add(int(doc_pk))
            if (cred or ZERO) > ZERO:
                tgts_by_tx.setdefault(int(tx_pk), set()).add(int(doc_pk))

        for rid in standing_realloc_ids:
            srcs = srcs_by_tx.get(rid, set())
            tgts = tgts_by_tx.get(rid, set())
            touched_docs.update(srcs)
            touched_docs.update(tgts)
            for s_doc in srcs:
                for t_doc in tgts:
                    if t_doc == s_doc:
                        continue
                    outgoing_by_doc.setdefault(s_doc, set()).add((rid, t_doc))
                    all_edges.append((rid, s_doc, t_doc))
                    if t_doc not in visited_docs:
                        frontier.add(t_doc)

    terminals: list[tuple[int, int]] = []
    seen_terminals: set[tuple[int, int]] = set()
    for rid, _src, tgt in all_edges:
        if tgt not in outgoing_by_doc:
            pair = (rid, tgt)
            if pair not in seen_terminals:
                seen_terminals.add(pair)
                terminals.append(pair)
    return terminals, touched_docs


async def _connected_reallocation_document_ids(
    db: AsyncSession,
    *,
    company: Company,
    seed_doc_ids: Sequence[int],
) -> set[int]:
    """Return every ``SalesDocument.id`` connected to ``seed_doc_ids`` via standing reallocations.

    Traverses both upstream (source -> target) and downstream (target -> source)
    standing ``PAYMENT_REALLOCATION_VOUCHER_TYPE`` vouchers so callers locking
    all connected ``SalesDocument`` rows in ascending ID order never AB-BA
    deadlock with concurrent ``reverse_cashflow_voucher`` or ``reverse_payment``
    on another invoice in the same redated chain.
    """
    visited: set[int] = set()
    frontier: set[int] = {int(doc_id) for doc_id in seed_doc_ids}
    seen_vouchers: set[int] = set()
    while frontier:
        batch = sorted(frontier - visited)
        if not batch:
            break
        visited.update(batch)
        frontier.clear()

        voucher_ids = sorted(
            {
                int(vid)
                for vid in await db.scalars(
                    select(Transaction.id)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                    .where(
                        Journal.company_id == company.id,
                        Transaction.posted_at.is_not(None),
                        Transaction.reverses_transaction_pk.is_(None),
                        or_(
                            Transaction.voucher_type.is_(None),
                            Transaction.voucher_type.not_in(_NON_PAYMENT_VOUCHER_TYPES),
                        ),
                        TransactionLine.settles_document_pk.in_(batch),
                    )
                )
            }
            - seen_vouchers
        )
        if not voucher_ids:
            continue
        reversed_pks = set(
            await db.scalars(
                select(Transaction.reverses_transaction_pk).where(
                    Transaction.reverses_transaction_pk.in_(voucher_ids),
                    Transaction.posted_at.is_not(None),
                )
            )
        )
        standing_ids = [vid for vid in voucher_ids if vid not in reversed_pks]
        seen_vouchers.update(voucher_ids)
        if not standing_ids:
            continue

        linked_docs = await db.scalars(
            select(TransactionLine.settles_document_pk).where(
                TransactionLine.transaction_pk.in_(standing_ids),
                TransactionLine.settles_document_pk.is_not(None),
            )
        )
        for doc_pk in linked_docs:
            if doc_pk is not None and int(doc_pk) not in visited:
                frontier.add(int(doc_pk))
    return visited


async def _collect_chain_vouchers(
    db: AsyncSession,
    *,
    company: Company,
    seed_voucher_pks: Sequence[int],
) -> list[Transaction]:
    """Collect every standing voucher reachable (downstream + upstream) in a reallocation chain.

    Used under the ``SalesDocument`` fixed-point lock so ``FinancialYear`` share
    locks and distinct ``Journal`` exclusive locks can be acquired in canonical
    ascending order before posting any reversal.
    """
    queue: list[int] = list(dict.fromkeys(int(pk) for pk in seed_voucher_pks))
    seen: set[int] = set()
    vouchers: list[Transaction] = []
    while queue:
        tx_id = queue.pop(0)
        if tx_id in seen:
            continue
        seen.add(tx_id)
        tx = await ledger_service.get_voucher(db, company=company, voucher_pk=tx_id)
        if tx.reverses_transaction_pk is not None:
            continue
        already = await db.scalar(
            select(Transaction.id).where(Transaction.reverses_transaction_pk == tx.id)
        )
        if already is not None:
            continue
        vouchers.append(tx)
        credit_doc_ids = sorted(
            {
                int(line.settles_document_pk)
                for line in tx.lines
                if line.settles_document_pk is not None and (line.credit or ZERO) > ZERO
            }
        )
        if credit_doc_ids:
            down_terms, _ = await _find_terminal_downstream_reallocations(
                db, company=company, source_doc_ids=credit_doc_ids
            )
            for down_rid, _ in down_terms:
                if down_rid not in seen:
                    queue.append(down_rid)
        if tx.voucher_type != PAYMENT_REALLOCATION_VOUCHER_TYPE:
            continue
        source_doc_ids = sorted(
            {
                int(line.settles_document_pk)
                for line in tx.lines
                if line.settles_document_pk is not None and (line.debit or ZERO) > ZERO
            }
        )
        if not source_doc_ids:
            continue
        rows = (
            await db.execute(
                select(
                    Transaction.id,
                    Transaction.reverses_transaction_pk,
                    TransactionLine.credit,
                )
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    TransactionLine.settles_document_pk.in_(source_doc_ids),
                    or_(
                        Transaction.voucher_type.is_(None),
                        Transaction.voucher_type.not_in(_NON_PAYMENT_VOUCHER_TYPES),
                    ),
                )
                .order_by(Transaction.transaction_date, Transaction.id)
            )
        ).all()
        reversed_src = {
            int(r.reverses_transaction_pk) for r in rows if r.reverses_transaction_pk is not None
        }
        for row in rows:
            src_id = int(row.id)
            if (
                row.reverses_transaction_pk is not None
                or src_id in reversed_src
                or src_id in seen
                or (row.credit or ZERO) <= ZERO
            ):
                continue
            queue.append(src_id)
    return vouchers


async def _prelock_years_and_journals(
    db: AsyncSession,
    *,
    company: Company,
    seed_voucher_pks: Sequence[int],
) -> None:
    """Acquire ``FinancialYear`` (ASC) then ``Journal`` (ASC) locks for all chain reversals.

    Prevents ``(Journal(KASSE), Journal(SALG))`` AB-BA deadlocks and
    ``Journal -> FinancialYear`` lock inversions when unwinding multi-journal
    payment reallocation chains or reversing all payments on an invoice.
    """
    vouchers = await _collect_chain_vouchers(db, company=company, seed_voucher_pks=seed_voucher_pks)
    if not vouchers:
        return
    year_dates = sorted(
        {
            pair
            for tx in vouchers
            for pair in (
                (tx.financial_year, tx.gl_posting_date),
                (tx.transaction_date.year, tx.transaction_date),
            )
        }
    )
    for fy_year, posting_date in year_dates:
        await ledger_service.ensure_financial_year(db, company, fy_year, on=posting_date)
    journal_ids = sorted({int(tx.journal_id) for tx in vouchers})
    if journal_ids:
        await db.execute(
            select(Journal.id)
            .where(Journal.company_id == company.id, Journal.id.in_(journal_ids))
            .order_by(Journal.id.asc())
            .with_for_update()
        )


async def _lock_reallocation_chain_documents(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int | None = None,
    seed_doc_ids: Sequence[int] | None = None,
) -> set[int]:
    """Lock all connected reallocation-chain ``SalesDocument`` rows to a fixed point in ASC order.

    Also includes issued credit notes referencing those invoices in the same
    ascending lock set so concurrent ``register_credit_note_refund`` calls
    serialize cleanly without AB-BA deadlocks. Uses a bounded savepoint-retry
    loop so if a concurrent ``endre-dato`` or credit note extends the set while
    locks are being acquired, partial locks are released and re-locked in order.
    """
    seeds = (
        [int(pk) for pk in seed_doc_ids]
        if seed_doc_ids is not None
        else ([int(document_pk)] if document_pk is not None else [])
    )
    if not seeds:
        return set()

    async def _with_credit_notes(ids: set[int]) -> set[int]:
        if not ids:
            return set()
        cn_ids = {
            int(pk)
            for pk in await db.scalars(
                select(SalesDocument.id).where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.credits_document_pk.in_(sorted(ids)),
                    SalesDocument.document_type == DocumentType.KREDITNOTA,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                )
            )
        }
        return ids | cn_ids

    doc_ids = await _with_credit_notes(
        await _connected_reallocation_document_ids(db, company=company, seed_doc_ids=seeds)
    )
    for _ in range(4):
        async with db.begin_nested() as sp:
            if doc_ids:
                await db.execute(
                    select(SalesDocument.id)
                    .where(
                        SalesDocument.company_id == company.id,
                        SalesDocument.id.in_(sorted(doc_ids)),
                    )
                    .order_by(SalesDocument.id.asc())
                    .with_for_update()
                )
            rechecked = await _with_credit_notes(
                await _connected_reallocation_document_ids(
                    db, company=company, seed_doc_ids=sorted(doc_ids)
                )
            )
            if rechecked <= doc_ids:
                return doc_ids
            doc_ids = doc_ids | rechecked
            await sp.rollback()
    if doc_ids:
        await db.execute(
            select(SalesDocument.id)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.id.in_(sorted(doc_ids)),
            )
            .order_by(SalesDocument.id.asc())
            .with_for_update()
        )
    return doc_ids

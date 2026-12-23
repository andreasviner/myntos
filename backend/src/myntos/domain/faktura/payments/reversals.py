"""Reversing customer invoice payments, including date-change reallocation chains."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.faktura.errors import NotPayableError, PaymentNotFoundError
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service import get_document
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import PAYMENT_REALLOCATION_VOUCHER_TYPE
from myntos.domain.ledger.errors import AlreadyReversedError
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO

from .settlements import _NON_PAYMENT_VOUCHER_TYPES, settlement_of


async def _reverse_reallocated_payment_chain(
    db: AsyncSession,
    *,
    company: Company,
    realloc_voucher_pk: int,
    target_document_pk: int,
    created_by_user_id: int | None,
    reversed_ids: set[int],
) -> list[Transaction]:
    """Atomically reverse a date-change reallocation voucher and its source payment(s).

    When an invoice was paid and then redated, ``transfer_payments_between_invoices``
    posted a balanced 1500 reallocation voucher in ``SALG`` (Dr 1500 on the
    credited source invoice, Cr 1500 on the replacement invoice). Reversing only
    the original cash-flow payment left the reallocation stranded on the
    replacement invoice, and reversing only the reallocation would reopen a
    credit on the credited original invoice. Unwinding the reallocation and every
    standing source payment together in one transaction returns the replacement
    invoice to unpaid and keeps 1500, 1920/1900, and any FX accounts balanced.
    """
    if realloc_voucher_pk in reversed_ids:
        return []
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=realloc_voucher_pk)
    if original.reverses_transaction_pk is not None:
        raise AlreadyReversedError("et reverseringsbilag kan ikke reverseres på nytt")
    already = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already is not None:
        raise AlreadyReversedError("bilaget er allerede reversert")

    source_doc_ids = sorted(
        {
            int(line.settles_document_pk)
            for line in original.lines
            if line.settles_document_pk is not None
            and line.settles_document_pk != target_document_pk
            and (line.debit or ZERO) > ZERO
        }
    )

    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    realloc_reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, financial_year.year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
    )
    realloc_reversal.reverses_transaction_pk = original.id
    realloc_reversal.created_by_user_id = created_by_user_id
    posting.post(realloc_reversal)
    db.add(realloc_reversal)
    await db.flush()
    reversed_ids.add(original.id)
    reversals: list[Transaction] = [realloc_reversal]

    for source_doc_id in source_doc_ids:
        rows = (
            await db.execute(
                select(
                    Transaction.id,
                    Transaction.reverses_transaction_pk,
                    Transaction.voucher_type,
                    TransactionLine.credit,
                )
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.posted_at.is_not(None),
                    TransactionLine.settles_document_pk == source_doc_id,
                    or_(
                        Transaction.voucher_type.is_(None),
                        Transaction.voucher_type.not_in(_NON_PAYMENT_VOUCHER_TYPES),
                    ),
                )
                .order_by(Transaction.transaction_date, Transaction.id)
            )
        ).all()
        already_reversed_src = {
            int(r.reverses_transaction_pk) for r in rows if r.reverses_transaction_pk is not None
        }
        seen_src: set[int] = set()
        for row in rows:
            tx_id = int(row.id)
            if (
                row.reverses_transaction_pk is not None
                or tx_id in already_reversed_src
                or tx_id in reversed_ids
                or tx_id in seen_src
                or (row.credit or ZERO) <= ZERO
            ):
                continue
            seen_src.add(tx_id)
            if row.voucher_type == PAYMENT_REALLOCATION_VOUCHER_TYPE:
                reversals.extend(
                    await _reverse_reallocated_payment_chain(
                        db,
                        company=company,
                        realloc_voucher_pk=tx_id,
                        target_document_pk=source_doc_id,
                        created_by_user_id=created_by_user_id,
                        reversed_ids=reversed_ids,
                    )
                )
            else:
                src_rev = await ledger_service.reverse_cash_flow(
                    db,
                    company=company,
                    voucher_pk=tx_id,
                    created_by_user_id=created_by_user_id,
                )
                reversed_ids.add(tx_id)
                reversals.append(src_rev)
    return reversals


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


async def _reverse_moved_source_payment_chain(
    db: AsyncSession,
    *,
    company: Company,
    original: Transaction,
    settled_doc_ids: Sequence[int],
    created_by_user_id: int | None,
    fx_reversal_mode: Literal["nytt_aar", "rett"] = "nytt_aar",
) -> Transaction | None:
    """Unwind downstream reallocation chain(s) if ``original`` was moved by ``endre-dato``.

    Returns the reversal of ``original`` when a downstream reallocation chain
    existed and was reversed atomically, or ``None`` when ``original`` has no
    standing downstream reallocations (caller proceeds with normal reversal).
    """
    terminals, touched_docs = await _find_terminal_downstream_reallocations(
        db, company=company, source_doc_ids=settled_doc_ids
    )
    if not terminals:
        return None

    # Serialize concurrent payment/reversal operations across the full chain in
    # ascending SalesDocument.id order to avoid deadlocks.
    await db.execute(
        select(SalesDocument.id)
        .where(
            SalesDocument.company_id == company.id,
            SalesDocument.id.in_(sorted(touched_docs)),
        )
        .order_by(SalesDocument.id)
        .with_for_update()
    )
    # Re-check after locking in case a concurrent request already reversed it.
    already = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already is not None:
        raise AlreadyReversedError("bilaget er allerede reversert")

    terminals, _ = await _find_terminal_downstream_reallocations(
        db, company=company, source_doc_ids=settled_doc_ids
    )
    if not terminals:
        return None

    reversed_ids: set[int] = set()
    reversals: list[Transaction] = []
    for realloc_pk, target_doc_pk in terminals:
        reversals.extend(
            await _reverse_reallocated_payment_chain(
                db,
                company=company,
                realloc_voucher_pk=realloc_pk,
                target_document_pk=target_doc_pk,
                created_by_user_id=created_by_user_id,
                reversed_ids=reversed_ids,
            )
        )
    if original.id not in reversed_ids:
        own_rev = await ledger_service.reverse_cash_flow(
            db,
            company=company,
            voucher_pk=original.id,
            created_by_user_id=created_by_user_id,
            fx_reversal_mode=fx_reversal_mode,
        )
        reversed_ids.add(original.id)
        reversals.append(own_rev)

    for rev in reversals:
        if rev.reverses_transaction_pk == original.id:
            return rev
    return reversals[-1]


async def reverse_cashflow_voucher(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pk: int,
    created_by_user_id: int | None = None,
    fx_reversal_mode: Literal["nytt_aar", "rett"] = "nytt_aar",
) -> Transaction:
    """Reverse a voucher from the cash-flow register, unwinding moved invoice payments.

    When a paid invoice was later redated (``endre-dato``), its payment was moved
    onto the replacement invoice via a ``betalingsomforing`` voucher in ``SALG``.
    Reversing only the bank/cash payment would leave the replacement invoice
    falsely marked paid and reopen a debit on the credited original invoice.
    This entry point detects any standing downstream reallocation chain and
    reverses the whole chain atomically, returning the cash-flow reversal for
    ``voucher_pk``.
    """
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
    if (
        original.reverses_transaction_pk is None
        and original.voucher_type != PAYMENT_REALLOCATION_VOUCHER_TYPE
        and (
            original.voucher_type is None or original.voucher_type not in _NON_PAYMENT_VOUCHER_TYPES
        )
    ):
        settled_doc_ids = sorted(
            {
                int(line.settles_document_pk)
                for line in original.lines
                if line.settles_document_pk is not None and (line.credit or ZERO) > ZERO
            }
        )
        if settled_doc_ids:
            already = await db.scalar(
                select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
            )
            if already is not None:
                raise AlreadyReversedError("bilaget er allerede reversert")
            chain_rev = await _reverse_moved_source_payment_chain(
                db,
                company=company,
                original=original,
                settled_doc_ids=settled_doc_ids,
                created_by_user_id=created_by_user_id,
                fx_reversal_mode=fx_reversal_mode,
            )
            if chain_rev is not None:
                return chain_rev

    return await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=voucher_pk,
        created_by_user_id=created_by_user_id,
        fx_reversal_mode=fx_reversal_mode,
    )


async def reverse_payment(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    voucher_pk: int,
    created_by_user_id: int | None = None,
) -> tuple[SalesDocument, Transaction]:
    """Undo one customer payment on an issued invoice by posting its mirror reversal.

    Posted payment vouchers are immutable under Norwegian bookkeeping law
    (bokføringsloven § 9), so undoing a payment always posts an offsetting
    reversal voucher in the original payment's period carrying the same
    ``settles_document_pk``. For a payment reallocated from an earlier invoice
    during ``endre-dato``, both the reallocation voucher and the underlying
    original payment voucher(s) are reversed atomically so 1500 and 1920/1900
    stay balanced and the invoice returns to unpaid.
    """
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    # Look up the voucher scoped to both company and document before inspecting
    # document state so a caller cannot probe another company's voucher ids
    # through a draft or credit note of their own.
    original = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
        .where(
            Journal.company_id == company.id,
            Transaction.id == voucher_pk,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            TransactionLine.settles_document_pk == document.id,
            or_(
                Transaction.voucher_type.is_(None),
                Transaction.voucher_type.not_in(_NON_PAYMENT_VOUCHER_TYPES),
            ),
        )
        .limit(1)
    )
    if original is None:
        raise PaymentNotFoundError("finner ikke denne innbetalingen på fakturaen")
    if document.is_credit_note:
        raise NotPayableError(
            "en kreditnota har ingen innbetalinger å reversere: "
            "reverser eventuelle utbetalinger i stedet"
        )
    if not document.is_issued:
        raise NotPayableError(
            "fakturaen er ikke utstedt ennå og har ingen innbetalinger å reversere"
        )
    if original.voucher_type == PAYMENT_REALLOCATION_VOUCHER_TYPE:
        reversals = await _reverse_reallocated_payment_chain(
            db,
            company=company,
            realloc_voucher_pk=original.id,
            target_document_pk=document.id,
            created_by_user_id=created_by_user_id,
            reversed_ids=set(),
        )
        return document, reversals[0]

    chain_rev = await _reverse_moved_source_payment_chain(
        db,
        company=company,
        original=original,
        settled_doc_ids=[document.id],
        created_by_user_id=created_by_user_id,
    )
    if chain_rev is not None:
        return document, chain_rev

    reversal = await ledger_service.reverse_cash_flow(
        db,
        company=company,
        voucher_pk=original.id,
        created_by_user_id=created_by_user_id,
    )
    return document, reversal


async def reverse_all_payments(
    db: AsyncSession,
    *,
    company: Company,
    document_pk: int,
    created_by_user_id: int | None = None,
) -> tuple[SalesDocument, list[Transaction]]:
    """Mark a paid or partially paid invoice unpaid by reversing all standing payments atomically.

    Posts immutable mirror reversal vouchers for every standing payment inside
    the same database transaction (including unwinding date-change payment
    reallocations and their underlying original bank/cash payments), so a locked
    period or closed financial year on any payment rolls back cleanly.
    """
    await db.execute(
        select(SalesDocument.id)
        .where(SalesDocument.id == document_pk, SalesDocument.company_id == company.id)
        .with_for_update()
    )
    document = await get_document(db, company=company, document_pk=document_pk)
    if document.is_credit_note:
        raise NotPayableError(
            "en kreditnota har ingen innbetalinger å reversere: "
            "reverser eventuelle utbetalinger i stedet"
        )
    if not document.is_issued:
        raise NotPayableError(
            "fakturaen er ikke utstedt ennå og har ingen innbetalinger å reversere"
        )

    settlement = await settlement_of(db, company=company, document=document)
    assert settlement is not None  # noqa: S101 - an issued faktura always has one
    if not settlement.payments:
        raise NotPayableError(
            f"faktura {document.document_number} har ingen registrerte innbetalinger å reversere"
        )

    voucher_ids = [payment.voucher_id for payment in settlement.payments]
    types_by_id = {
        int(tx_id): vtype
        for tx_id, vtype in (
            await db.execute(
                select(Transaction.id, Transaction.voucher_type)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(Journal.company_id == company.id, Transaction.id.in_(voucher_ids))
            )
        ).all()
    }

    reversals: list[Transaction] = []
    reversed_ids: set[int] = set()
    for payment in settlement.payments:
        if payment.voucher_id in reversed_ids:
            continue
        if types_by_id.get(payment.voucher_id) == PAYMENT_REALLOCATION_VOUCHER_TYPE:
            reversals.extend(
                await _reverse_reallocated_payment_chain(
                    db,
                    company=company,
                    realloc_voucher_pk=payment.voucher_id,
                    target_document_pk=document.id,
                    created_by_user_id=created_by_user_id,
                    reversed_ids=reversed_ids,
                )
            )
        else:
            reversal = await ledger_service.reverse_cash_flow(
                db,
                company=company,
                voucher_pk=payment.voucher_id,
                created_by_user_id=created_by_user_id,
            )
            reversed_ids.add(payment.voucher_id)
            reversals.append(reversal)
    return document, reversals

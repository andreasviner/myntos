"""Reversing customer invoice payments, including date-change reallocation chains."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.errors import NotPayableError, PaymentNotFoundError
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service import get_document
from myntos.domain.faktura.service._common import _MAX_PG_INT32, _require_valid_document_pk
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    PAYMENT_REALLOCATION_VOUCHER_TYPE,
    REMINDER_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    AlreadyReversedError,
    CannotReverseHereError,
    VoucherNotFoundError,
)
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO

from ._reallocation_chain import (
    _collect_chain_vouchers as _collect_chain_vouchers,
)
from ._reallocation_chain import (
    _connected_reallocation_document_ids as _connected_reallocation_document_ids,
)
from ._reallocation_chain import (
    _find_terminal_downstream_reallocations as _find_terminal_downstream_reallocations,
)
from ._reallocation_chain import (
    _lock_reallocation_chain_documents as _lock_reallocation_chain_documents,
)
from ._reallocation_chain import (
    _prelock_years_and_journals as _prelock_years_and_journals,
)
from .refunds import ensure_no_orphaned_credit_note_refunds
from .settlements import _NON_PAYMENT_VOUCHER_TYPES, settlement_of, settlements
from .types import PaymentState, _signed_doc_amount


async def _ensure_no_written_off_invoice_reopened(
    db: AsyncSession,
    *,
    company: Company,
    vouchers_to_reverse: Sequence[Transaction],
    error_cls: type[Exception] = NotPayableError,
) -> None:
    """Refuse reversing customer payment(s) on any invoice carrying an active bad-debt write-off.

    When an invoice was partially paid and its remaining balance was written off
    (``tap_pa_fordring`` on 7830/2710), reversing the earlier payment while the
    write-off stands would silently reopen the invoice with ``written_off > 0``
    and allow inconsistent second write-offs or double VAT reclamation under
    merverdiavgiftsloven § 4-7. Computing the net ``paid`` reduction across all
    vouchers reversed atomically keeps date-change reallocation chains exact
    (the credited source invoice nets to zero while the written-off replacement
    invoice is caught).
    """
    unique_vouchers: list[Transaction] = []
    seen_tx: set[int] = set()
    candidate_doc_ids: set[int] = set()
    for tx in vouchers_to_reverse:
        if tx.id in seen_tx:
            continue
        seen_tx.add(tx.id)
        if tx.voucher_type in _NON_PAYMENT_VOUCHER_TYPES:
            continue
        unique_vouchers.append(tx)
        for line in tx.lines:
            if line.settles_document_pk is not None:
                candidate_doc_ids.add(int(line.settles_document_pk))
    if not candidate_doc_ids:
        return

    docs = list(
        await db.scalars(
            select(SalesDocument)
            .options(selectinload(SalesDocument.lines))
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.id.in_(sorted(candidate_doc_ids)),
            )
        )
    )
    if not docs:
        return
    doc_by_id = {doc.id: doc for doc in docs}
    removed_doc: dict[int, Decimal] = {}
    removed_nok: dict[int, Decimal] = {}
    for tx in unique_vouchers:
        for line in tx.lines:
            if line.settles_document_pk is None:
                continue
            doc = doc_by_id.get(int(line.settles_document_pk))
            if doc is None:
                continue
            debit = line.debit or ZERO
            credit = line.credit or ZERO
            removed_nok[doc.id] = removed_nok.get(doc.id, ZERO) + (credit - debit)
            removed_doc[doc.id] = removed_doc.get(doc.id, ZERO) + _signed_doc_amount(
                doc,
                debit=debit,
                credit=credit,
                currency_code=line.currency_code,
                currency_amount=line.currency_amount,
                credit_is_positive=True,
            )

    decreased_docs = [
        doc
        for doc in docs
        if removed_doc.get(doc.id, ZERO) > ZERO or removed_nok.get(doc.id, ZERO) > ZERO
    ]
    if not decreased_docs:
        return

    doc_settlements = await settlements(db, company=company, documents=decreased_docs)
    for doc in decreased_docs:
        state = doc_settlements.get(doc.id)
        if state is not None and (state.written_off > ZERO or state.state is PaymentState.TAPSFORT):
            doc_no = doc.document_number or str(doc.id)
            raise error_cls(
                f"innbetalingen på faktura {doc_no} kan ikke reverseres mens fakturaen er "
                "tapsført. Reverser tapsføringsbilaget først"
            )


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
            if line.settles_document_pk is not None and (line.debit or ZERO) > ZERO
        }
    )
    target_doc_ids = sorted(
        {
            int(line.settles_document_pk)
            for line in original.lines
            if line.settles_document_pk is not None and (line.credit or ZERO) > ZERO
        }
    )

    reversals: list[Transaction] = []
    if target_doc_ids:
        downstream_terminals, _ = await _find_terminal_downstream_reallocations(
            db, company=company, source_doc_ids=target_doc_ids
        )
        for down_realloc_pk, down_target_doc_pk in downstream_terminals:
            if down_realloc_pk != original.id and down_realloc_pk not in reversed_ids:
                reversals.extend(
                    await _reverse_reallocated_payment_chain(
                        db,
                        company=company,
                        realloc_voucher_pk=down_realloc_pk,
                        target_document_pk=down_target_doc_pk,
                        created_by_user_id=created_by_user_id,
                        reversed_ids=reversed_ids,
                    )
                )
        if original.id in reversed_ids:
            return reversals

    guard_pairs = sorted(
        {
            (original.financial_year, original.gl_posting_date),
            (original.transaction_date.year, original.transaction_date),
        }
    )
    financial_year = None
    for fy_year, guard_day in guard_pairs:
        fy = await ledger_service.ensure_financial_year(db, company, fy_year, on=guard_day)
        if fy_year == original.financial_year:
            financial_year = fy
    assert financial_year is not None  # noqa: S101 - original.financial_year is in guard_pairs
    # Serialize concurrent reversals of the reallocation voucher on its journal.
    await db.execute(
        select(Journal.id)
        .where(Journal.id == original.journal_id, Journal.company_id == company.id)
        .with_for_update()
    )
    already_locked = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already_locked is not None:
        raise AlreadyReversedError("bilaget er allerede reversert")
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
    reversals.append(realloc_reversal)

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
                src_tx = await ledger_service.get_voucher(db, company=company, voucher_pk=tx_id)
                src_settled_docs = sorted(
                    {
                        int(ln.settles_document_pk)
                        for ln in src_tx.lines
                        if ln.settles_document_pk is not None and (ln.credit or ZERO) > ZERO
                    }
                )
                if src_settled_docs:
                    extra_terms, _ = await _find_terminal_downstream_reallocations(
                        db, company=company, source_doc_ids=src_settled_docs
                    )
                    for extra_rid, extra_tgt in extra_terms:
                        if extra_rid not in reversed_ids:
                            reversals.extend(
                                await _reverse_reallocated_payment_chain(
                                    db,
                                    company=company,
                                    realloc_voucher_pk=extra_rid,
                                    target_document_pk=extra_tgt,
                                    created_by_user_id=created_by_user_id,
                                    reversed_ids=reversed_ids,
                                )
                            )
                if tx_id not in reversed_ids:
                    src_rev = await ledger_service.reverse_cash_flow(
                        db,
                        company=company,
                        voucher_pk=tx_id,
                        created_by_user_id=created_by_user_id,
                    )
                    reversed_ids.add(tx_id)
                    reversals.append(src_rev)
    return reversals


async def _reverse_moved_source_payment_chain(
    db: AsyncSession,
    *,
    company: Company,
    original: Transaction,
    settled_doc_ids: Sequence[int],
    created_by_user_id: int | None,
    fx_reversal_mode: Literal["nytt_aar", "rett"] = "nytt_aar",
    _docs_locked: bool = False,
    refund_guard_error_cls: type[Exception] = NotPayableError,
) -> Transaction | None:
    """Unwind downstream reallocation chain(s) if ``original`` was moved by ``endre-dato``.

    Always acquires the fixed-point ``SalesDocument`` lock set BEFORE deciding
    whether downstream reallocations exist so a concurrent ``endre-dato`` cannot
    slip a new reallocation onto a replacement invoice while ``original`` is
    being reversed. Returns the reversal of ``original`` when a downstream chain
    was unwound, or ``None`` (while holding the ``SalesDocument`` lock) so the
    caller can safely proceed with a normal reversal.
    """
    if not _docs_locked:
        await _lock_reallocation_chain_documents(db, company=company, seed_doc_ids=settled_doc_ids)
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
        await ensure_no_orphaned_credit_note_refunds(
            db,
            company=company,
            vouchers_to_reverse=[original],
            error_cls=refund_guard_error_cls,
        )
        await _ensure_no_written_off_invoice_reopened(
            db,
            company=company,
            vouchers_to_reverse=[original],
            error_cls=refund_guard_error_cls,
        )
        return None

    chain_seeds = [realloc_pk for realloc_pk, _ in terminals] + [original.id]
    chain_vouchers = await _collect_chain_vouchers(
        db, company=company, seed_voucher_pks=chain_seeds
    )
    await ensure_no_orphaned_credit_note_refunds(
        db,
        company=company,
        vouchers_to_reverse=chain_vouchers,
        error_cls=refund_guard_error_cls,
    )
    await _ensure_no_written_off_invoice_reopened(
        db,
        company=company,
        vouchers_to_reverse=chain_vouchers,
        error_cls=refund_guard_error_cls,
    )
    await _prelock_years_and_journals(db, company=company, seed_voucher_pks=chain_seeds)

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
    This entry point locks the connected invoice chain to a fixed point, detects
    any standing downstream reallocation chain, and reverses the whole chain
    atomically, returning the cash-flow reversal for ``voucher_pk``.
    """
    if voucher_pk < 1 or voucher_pk > _MAX_PG_INT32:
        raise VoucherNotFoundError("finner ikke bilaget")
    original = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
    if (
        original.reverses_transaction_pk is None
        and original.voucher_type != PAYMENT_REALLOCATION_VOUCHER_TYPE
    ):
        if original.voucher_type in _NON_PAYMENT_VOUCHER_TYPES:
            # Serialize reversals of reminder fees, bad-debt write-offs, and
            # credit-note refunds against concurrent register_payment /
            # write_off_invoice / create_reminder / register_credit_note_refund
            # using the canonical ascending SalesDocument -> FinancialYear -> Journal order.
            affected_doc_ids = {
                int(line.settles_document_pk)
                for line in original.lines
                if line.settles_document_pk is not None
            }
            if affected_doc_ids:
                parent_ids = {
                    int(pk)
                    for pk in await db.scalars(
                        select(SalesDocument.credits_document_pk).where(
                            SalesDocument.company_id == company.id,
                            SalesDocument.id.in_(sorted(affected_doc_ids)),
                            SalesDocument.credits_document_pk.is_not(None),
                        )
                    )
                    if pk is not None
                }
                lock_doc_ids = sorted(affected_doc_ids | parent_ids)
                await db.execute(
                    select(SalesDocument.id)
                    .where(
                        SalesDocument.company_id == company.id,
                        SalesDocument.id.in_(lock_doc_ids),
                    )
                    .order_by(SalesDocument.id.asc())
                    .with_for_update()
                )
                if original.voucher_type == REMINDER_VOUCHER_TYPE:
                    already_rem_rev = await db.scalar(
                        select(Transaction.id).where(
                            Transaction.reverses_transaction_pk == original.id
                        )
                    )
                    if already_rem_rev is not None:
                        raise AlreadyReversedError("bilaget er allerede reversert")
                    rem_docs = list(
                        await db.scalars(
                            select(SalesDocument)
                            .options(selectinload(SalesDocument.lines))
                            .where(
                                SalesDocument.company_id == company.id,
                                SalesDocument.id.in_(sorted(affected_doc_ids)),
                            )
                        )
                    )
                    rem_settlements = await settlements(db, company=company, documents=rem_docs)
                    for rem_doc in rem_docs:
                        rem_state = rem_settlements.get(rem_doc.id)
                        if rem_state is not None and (
                            rem_state.written_off > ZERO or rem_state.state is PaymentState.TAPSFORT
                        ):
                            doc_no = rem_doc.document_number or str(rem_doc.id)
                            raise CannotReverseHereError(
                                f"purregebyr eller forsinkelsesrente på faktura {doc_no} kan "
                                "ikke reverseres mens fakturaen er tapsført. "
                                "Reverser tapsføringsbilaget først"
                            )
        else:
            settled_doc_ids = sorted(
                {
                    int(line.settles_document_pk)
                    for line in original.lines
                    if line.settles_document_pk is not None and (line.credit or ZERO) > ZERO
                }
            )
            if settled_doc_ids:
                await _lock_reallocation_chain_documents(
                    db, company=company, seed_doc_ids=settled_doc_ids
                )
                chain_rev = await _reverse_moved_source_payment_chain(
                    db,
                    company=company,
                    original=original,
                    settled_doc_ids=settled_doc_ids,
                    created_by_user_id=created_by_user_id,
                    fx_reversal_mode=fx_reversal_mode,
                    _docs_locked=True,
                    refund_guard_error_cls=CannotReverseHereError,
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
    _require_valid_document_pk(document_pk)
    await _lock_reallocation_chain_documents(db, company=company, document_pk=document_pk)
    document = await get_document(db, company=company, document_pk=document_pk)
    if voucher_pk < 1 or voucher_pk > _MAX_PG_INT32:
        raise PaymentNotFoundError("finner ikke denne innbetalingen på fakturaen")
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
        chain_vouchers = await _collect_chain_vouchers(
            db, company=company, seed_voucher_pks=[original.id]
        )
        await ensure_no_orphaned_credit_note_refunds(
            db, company=company, vouchers_to_reverse=chain_vouchers
        )
        await _ensure_no_written_off_invoice_reopened(
            db, company=company, vouchers_to_reverse=chain_vouchers
        )
        await _prelock_years_and_journals(db, company=company, seed_voucher_pks=[original.id])
        reversals = await _reverse_reallocated_payment_chain(
            db,
            company=company,
            realloc_voucher_pk=original.id,
            target_document_pk=document.id,
            created_by_user_id=created_by_user_id,
            reversed_ids=set(),
        )
        for rev in reversals:
            if rev.reverses_transaction_pk == original.id:
                return document, rev
        return document, reversals[0]

    full_original = await ledger_service.get_voucher(db, company=company, voucher_pk=original.id)
    settled_doc_ids = sorted(
        {document.id}
        | {
            int(line.settles_document_pk)
            for line in full_original.lines
            if line.settles_document_pk is not None and (line.credit or ZERO) > ZERO
        }
    )
    chain_rev = await _reverse_moved_source_payment_chain(
        db,
        company=company,
        original=full_original,
        settled_doc_ids=settled_doc_ids,
        created_by_user_id=created_by_user_id,
        _docs_locked=True,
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
    _require_valid_document_pk(document_pk)
    await _lock_reallocation_chain_documents(db, company=company, document_pk=document_pk)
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

    all_chain_vouchers = await _collect_chain_vouchers(
        db, company=company, seed_voucher_pks=voucher_ids
    )
    await ensure_no_orphaned_credit_note_refunds(
        db, company=company, vouchers_to_reverse=all_chain_vouchers
    )
    await _ensure_no_written_off_invoice_reopened(
        db, company=company, vouchers_to_reverse=all_chain_vouchers
    )
    await _prelock_years_and_journals(db, company=company, seed_voucher_pks=voucher_ids)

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
            full_pay = await ledger_service.get_voucher(
                db, company=company, voucher_pk=payment.voucher_id
            )
            pay_settled_docs = sorted(
                {document.id}
                | {
                    int(line.settles_document_pk)
                    for line in full_pay.lines
                    if line.settles_document_pk is not None and (line.credit or ZERO) > ZERO
                }
            )
            down_terms, _ = await _find_terminal_downstream_reallocations(
                db, company=company, source_doc_ids=pay_settled_docs
            )
            for down_rid, down_tgt in down_terms:
                if down_rid not in reversed_ids:
                    reversals.extend(
                        await _reverse_reallocated_payment_chain(
                            db,
                            company=company,
                            realloc_voucher_pk=down_rid,
                            target_document_pk=down_tgt,
                            created_by_user_id=created_by_user_id,
                            reversed_ids=reversed_ids,
                        )
                    )
            if payment.voucher_id not in reversed_ids:
                reversal = await ledger_service.reverse_cash_flow(
                    db,
                    company=company,
                    voucher_pk=payment.voucher_id,
                    created_by_user_id=created_by_user_id,
                )
                reversed_ids.add(payment.voucher_id)
                reversals.append(reversal)
    return document, reversals

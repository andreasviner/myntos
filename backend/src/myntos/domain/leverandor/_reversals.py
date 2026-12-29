"""Atomic reversal of supplier invoices and linked prepayment application settlements.

Split out of :mod:`myntos.domain.leverandor.service` to keep each accounts-payable
module focused and under the modularity limit. :func:`reverse_supplier_invoice`
remains re-exported from :mod:`myntos.domain.leverandor.service`.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE
from myntos.domain.ledger.models import Company, Journal, Transaction
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor.errors import (
    CreditNoteHasOffsetApplicationsError,
    SupplierInvoiceAlreadyReversedError,
    SupplierInvoiceHasPaymentsError,
    SupplierInvoiceNotFoundError,
)
from myntos.domain.leverandor.models import (
    SupplierCreditNoteApplication,
    SupplierInvoice,
    SupplierPrepayment,
    SupplierPrepaymentApplication,
)
from myntos.domain.leverandor.settlements import (
    _MAX_PG_INT32,
    SupplierPaymentState,
    SupplierSettlement,
    settlement_of,
)


async def reverse_supplier_invoice(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice_id: int,
    created_by_user_id: int | None = None,
) -> tuple[SupplierInvoice, Transaction, SupplierSettlement]:
    """Reverse a supplier invoice by posting a reversal in journal KJOP.

    Refuses if any ordinary bank/cash payment stands against the invoice. When
    the only standing settlement voucher(s) are prepayment applications
    (``SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE``, such as the automatic
    prepaid offset booked from an incoming EHF carrying ``PrepaidAmount``),
    those settlement vouchers and any linked :class:`SupplierPrepaymentApplication`
    records are reversed atomically in the same transaction so the user is never
    deadlocked between the bill and the payment register.
    """
    from myntos.domain.leverandor.service import get_supplier_invoice

    if supplier_invoice_id < 1 or supplier_invoice_id > _MAX_PG_INT32:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")

    locked = await db.scalar(
        select(SupplierInvoice.id)
        .where(
            SupplierInvoice.id == supplier_invoice_id,
            SupplierInvoice.company_id == company.id,
        )
        .with_for_update()
    )
    if locked is None:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")

    invoice = await get_supplier_invoice(
        db, company=company, supplier_invoice_id=supplier_invoice_id, populate_existing=True
    )
    current = await settlement_of(db, company=company, invoice=invoice)
    if current.payment_state is SupplierPaymentState.REVERSERT:
        raise SupplierInvoiceAlreadyReversedError("leverandørfakturaen er allerede reversert")

    has_active_cn_offset = await db.scalar(
        select(SupplierCreditNoteApplication.id)
        .where(
            SupplierCreditNoteApplication.company_id == company.id,
            SupplierCreditNoteApplication.reversed_by_voucher_id.is_(None),
            or_(
                SupplierCreditNoteApplication.credit_note_id == invoice.id,
                SupplierCreditNoteApplication.supplier_invoice_id == invoice.id,
            ),
        )
        .limit(1)
    )
    if has_active_cn_offset is not None:
        if invoice.is_credit_note:
            raise CreditNoteHasOffsetApplicationsError(
                "leverandørkreditnotaen er avregnet mot en eller flere leverandørfakturaer. "
                "Reverser avregningene først før kreditnotaen kan reverseres"
            )
        raise CreditNoteHasOffsetApplicationsError(
            "leverandørfakturaen er avregnet mot en eller flere leverandørkreditnotaer. "
            "Reverser avregningene først før fakturaen kan reverseres"
        )

    auto_prepayment_voucher_ids: list[int] = []
    if current.payments or current.paid_amount != ZERO:
        if not current.payments:
            raise SupplierInvoiceHasPaymentsError(
                "leverandørfakturaen har registrerte betalinger og kan ikke reverseres før "
                "betalingene er reversert i betalingsregisteret"
            )
        payment_ids = [p.voucher_id for p in current.payments]
        tx_rows = (
            await db.execute(
                select(Transaction.id, Transaction.voucher_type)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(Journal.company_id == company.id, Transaction.id.in_(payment_ids))
            )
        ).all()
        types_by_id = {int(tx_id): vtype for tx_id, vtype in tx_rows}
        all_prepayment_apps = len(types_by_id) == len(set(payment_ids)) and all(
            vtype == SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE for vtype in types_by_id.values()
        )
        if not all_prepayment_apps:
            raise SupplierInvoiceHasPaymentsError(
                "leverandørfakturaen har registrerte betalinger og kan ikke reverseres før "
                "betalingene er reversert i betalingsregisteret"
            )
        auto_prepayment_voucher_ids = list(dict.fromkeys(payment_ids))

    # Lock all linked SupplierPrepayment and SupplierPrepaymentApplication rows
    # in ascending ID order BEFORE acquiring FinancialYear and Journal locks
    # so the lock order matches apply_prepayment and reverse_application:
    # SupplierInvoice -> SupplierPrepayment -> SupplierPrepaymentApplication -> FY -> Journal.
    apps_by_voucher: dict[int, list[SupplierPrepaymentApplication]] = {}
    if auto_prepayment_voucher_ids:
        linked_prepayment_ids = sorted(
            {
                int(pid)
                for pid in await db.scalars(
                    select(SupplierPrepaymentApplication.prepayment_id).where(
                        SupplierPrepaymentApplication.company_id == company.id,
                        SupplierPrepaymentApplication.supplier_invoice_id == invoice.id,
                        SupplierPrepaymentApplication.voucher_id.in_(auto_prepayment_voucher_ids),
                        SupplierPrepaymentApplication.reversed_by_voucher_id.is_(None),
                    )
                )
            }
        )
        if linked_prepayment_ids:
            await db.execute(
                select(SupplierPrepayment.id)
                .where(
                    SupplierPrepayment.company_id == company.id,
                    SupplierPrepayment.id.in_(linked_prepayment_ids),
                )
                .order_by(SupplierPrepayment.id.asc())
                .with_for_update()
            )
        locked_linked_apps = list(
            await db.scalars(
                select(SupplierPrepaymentApplication)
                .where(
                    SupplierPrepaymentApplication.company_id == company.id,
                    SupplierPrepaymentApplication.supplier_invoice_id == invoice.id,
                    SupplierPrepaymentApplication.voucher_id.in_(auto_prepayment_voucher_ids),
                    SupplierPrepaymentApplication.reversed_by_voucher_id.is_(None),
                )
                .order_by(SupplierPrepaymentApplication.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        for linked_app in locked_linked_apps:
            apps_by_voucher.setdefault(linked_app.voucher_id, []).append(linked_app)
        # Re-check after locking prepayments/applications so a concurrent
        # reverse_application cannot cause duplicate reversal IntegrityErrors.
        already_rev_prep = {
            int(pk)
            for pk in await db.scalars(
                select(Transaction.reverses_transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Transaction.reverses_transaction_pk.in_(auto_prepayment_voucher_ids),
                )
            )
            if pk is not None
        }
        auto_prepayment_voucher_ids = [
            vid for vid in auto_prepayment_voucher_ids if vid not in already_rev_prep
        ]

    # Load all target vouchers and acquire FinancialYear (ASC) then Journal (ASC)
    # BEFORE any _next_voucher_number call so lock order never inverts Journal -> FY.
    prep_originals = [
        await ledger_service.get_voucher(db, company=company, voucher_pk=vid)
        for vid in auto_prepayment_voucher_ids
    ]
    original = await ledger_service.get_voucher(
        db, company=company, voucher_pk=invoice.transaction_pk
    )
    all_to_reverse = [*prep_originals, original]
    fy_by_key: dict[tuple[int, date], int] = {}
    for fy_year, posting_date in sorted(
        {(tx.financial_year, tx.gl_posting_date) for tx in all_to_reverse}
    ):
        fy = await ledger_service.ensure_financial_year(db, company, fy_year, on=posting_date)
        fy_by_key[(fy_year, posting_date)] = fy.year
    journal_ids = sorted({int(tx.journal_id) for tx in all_to_reverse})
    await db.execute(
        select(Journal.id)
        .where(Journal.company_id == company.id, Journal.id.in_(journal_ids))
        .order_by(Journal.id.asc())
        .with_for_update()
    )

    # Reverse any automatic/linked prepayment application settlement vouchers first
    # inside the same transaction so 2400 and 1480/1570 zero out cleanly.
    for prep_orig in prep_originals:
        prep_fy_year = fy_by_key[(prep_orig.financial_year, prep_orig.gl_posting_date)]
        prep_rev = posting.build_reversal(
            prep_orig,
            transaction_id=await ledger_service._next_voucher_number(
                db, prep_orig.journal_id, prep_fy_year
            ),
            gl_posting_date=prep_orig.gl_posting_date,
            period=prep_orig.period,
            financial_year=prep_fy_year,
            description=f"Reversering av forskuddsavregning ({prep_orig.transaction_id})",
        )
        prep_rev.reverses_transaction_pk = prep_orig.id
        prep_rev.created_by_user_id = created_by_user_id
        posting.post(prep_rev)
        db.add(prep_rev)
        await db.flush()

        linked_apps = apps_by_voucher.get(prep_orig.id, [])
        for linked_app in linked_apps:
            linked_app.reversed_by_voucher_id = prep_rev.id
        if linked_apps:
            await db.flush()

    inv_fy_year = fy_by_key[(original.financial_year, original.gl_posting_date)]
    reversal = posting.build_reversal(
        original,
        transaction_id=await ledger_service._next_voucher_number(
            db, original.journal_id, inv_fy_year
        ),
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=inv_fy_year,
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = created_by_user_id
    posting.post(reversal)
    db.add(reversal)
    await db.flush()

    updated = await settlement_of(db, company=company, invoice=invoice)
    return invoice, reversal, updated

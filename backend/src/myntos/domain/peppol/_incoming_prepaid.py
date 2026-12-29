"""Prepaid EHF offset booking and supplier-invoice defaults for incoming Peppol documents."""

from __future__ import annotations

from collections.abc import Collection
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger import bankkonto, kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    PAYABLES_ACCOUNT,
    SUPPLIER_PREPAYMENT_ACCOUNT,
    SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE,
)
from myntos.domain.ledger.errors import (
    ChartIncompleteError,
    InactiveAccountError,
    InvalidBankAccountError,
)
from myntos.domain.ledger.models import Account, Company, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.leverandor import prepayments as leverandor_prepayments
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice, SupplierPrepayment
from myntos.domain.peppol.models import PeppolIncomingDocument


def _supplier_invoice_booking_defaults(
    document: PeppolIncomingDocument,
    *,
    booking_date: date,
    due_date: date | None,
    payment_reference: str | None,
    supplier_bank_account: str | None,
) -> tuple[date, str | None, str | None]:
    if due_date is not None:
        resolved_due_date = due_date
    elif document.due_date is not None and document.due_date >= booking_date:
        resolved_due_date = document.due_date
    else:
        resolved_due_date = booking_date
    resolved_kid = (
        payment_reference if payment_reference is not None else document.payment_reference
    )
    resolved_bank = supplier_bank_account
    if resolved_bank is None and document.seller_bank_account:
        try:
            resolved_bank = bankkonto.validate_bank_account(document.seller_bank_account)
        except InvalidBankAccountError:
            resolved_bank = None
    return resolved_due_date, resolved_kid, resolved_bank


async def _prelock_open_supplier_prepayments(
    db: AsyncSession,
    *,
    company: Company,
    party_id: int,
) -> tuple[int, ...]:
    """Lock all non-reversed ``SupplierPrepayment`` rows for ``party_id`` in ``id.asc()`` order.

    Must run BEFORE ``register_supplier_invoice`` acquires ``FinancialYear`` and
    ``Journal(KJOP) FOR UPDATE`` so applying FIFO prepayments after booking never
    inverts ``SupplierPrepayment -> Journal(KJOP)`` against concurrent
    ``apply_prepayment`` / ``reverse_prepayment`` / ``reverse_application``.
    """
    locked_rows = list(
        await db.scalars(
            select(SupplierPrepayment)
            .where(
                SupplierPrepayment.company_id == company.id,
                SupplierPrepayment.party_id == party_id,
                SupplierPrepayment.reversed_by_voucher_id.is_(None),
            )
            .order_by(SupplierPrepayment.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    return tuple(row.id for row in locked_rows)


async def _apply_ehf_prepaid_amount(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice: SupplierInvoice,
    booking_date: date,
    prepaid_amount: Decimal,
    created_by_user_id: int | None = None,
    created_via_agent_key_id: int | None = None,
    allowed_prepayment_ids: Collection[int] | None = None,
) -> None:
    """Offset ``PrepaidAmount`` on account 2400 so remaining payable reflects ``PayableAmount``.

    Full cost and input VAT stay booked on ``TaxInclusiveAmount`` on the purchase
    voucher. Any open registered :class:`SupplierPrepayment` rows for the same
    supplier (NOK) are applied FIFO first; any remaining prepaid amount posts a
    balanced VAT-free settlement voucher ``Dr 2400 (settles_supplier_invoice_pk)``
    / ``Cr 1480 (Forskuddsbetaling til leverandør)`` so accounts payable and
    payment flows never show the full gross amount as unpaid.
    """
    remaining = min(quantize_money(prepaid_amount), supplier_invoice.gross_amount)
    if remaining <= ZERO:
        return

    if supplier_invoice.currency == "NOK":
        open_prepayments, _ = await leverandor_prepayments.list_prepayments(
            db, company=company, party_id=supplier_invoice.party_id
        )
        # Apply oldest pre-locked open prepayments first (FIFO). Restricting to
        # ``allowed_prepayment_ids`` ensures we never acquire a brand-new
        # SupplierPrepayment FOR UPDATE lock after Journal(KJOP).
        allowed = None if allowed_prepayment_ids is None else set(allowed_prepayment_ids)
        eligible = sorted(
            (
                p
                for p in open_prepayments
                if p.remaining_amount > ZERO and (allowed is None or p.id in allowed)
            ),
            key=lambda p: (p.payment_date, p.id),
        )
        for prep in eligible:
            if remaining <= ZERO:
                break
            chunk = min(remaining, prep.remaining_amount)
            await leverandor_prepayments.apply_prepayment(
                db,
                company=company,
                prepayment_id=prep.id,
                supplier_invoice_id=supplier_invoice.id,
                amount=chunk,
                applied_date=booking_date,
                created_by_user_id=created_by_user_id,
                skip_attestering_check=True,
            )
            remaining -= chunk

    if remaining <= ZERO:
        return

    is_foreign = supplier_invoice.currency != "NOK"
    if not is_foreign:
        remaining_nok = remaining
    elif remaining == supplier_invoice.gross_amount:
        remaining_nok = leverandor_service.effective_nok_gross(supplier_invoice)
    else:
        remaining_nok = quantize_money(remaining * supplier_invoice.exchange_rate)
    if remaining_nok <= ZERO:
        return

    financial_year = await ledger_service.ensure_financial_year(
        db, company, booking_date.year, on=booking_date
    )
    payables_account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == PAYABLES_ACCOUNT,
        )
    )
    if payables_account is None:
        raise ChartIncompleteError(f"kontoplanen mangler konto {PAYABLES_ACCOUNT}")
    if not payables_account.is_active:
        raise InactiveAccountError(
            f"konto {PAYABLES_ACCOUNT} er deaktivert. Aktiver den i kontoplanen før bokføring"
        )
    prep_account = await kontoplan.ensure_seeded_account(
        db, company=company, number=SUPPLIER_PREPAYMENT_ACCOUNT
    )
    if not prep_account.is_active:
        raise InactiveAccountError(
            f"konto {SUPPLIER_PREPAYMENT_ACCOUNT} er deaktivert. "
            "Aktiver den i kontoplanen før bokføring"
        )

    desc = (
        f"Forskuddsbetalt beløp på EHF-faktura {supplier_invoice.invoice_number}, "
        f"{supplier_invoice.party.name}"
    )[:255]
    journal = await ledger_service.purchase_journal(db, company)
    tx = Transaction(
        journal_id=journal.id,
        transaction_id=await ledger_service._next_voucher_number(
            db, journal.id, financial_year.year
        ),
        financial_year=financial_year.year,
        period=booking_date.month,
        transaction_date=booking_date,
        gl_posting_date=booking_date,
        description=desc,
        voucher_type=SUPPLIER_PREPAYMENT_APPLICATION_VOUCHER_TYPE,
        source_document_id=supplier_invoice.invoice_number,
        created_by_user_id=created_by_user_id,
        created_via_agent_key_id=created_via_agent_key_id,
    )
    tx.lines = ledger_service._numbered(
        [
            TransactionLine(
                account=payables_account,
                party=supplier_invoice.party,
                description=desc,
                debit=remaining_nok,
                credit=ZERO,
                settles_supplier_invoice_pk=supplier_invoice.id,
                currency_code=supplier_invoice.currency,
                currency_amount=remaining if is_foreign else None,
                exchange_rate=supplier_invoice.exchange_rate if is_foreign else None,
            ),
            TransactionLine(
                account=prep_account,
                party=supplier_invoice.party,
                description=desc,
                debit=ZERO,
                credit=remaining_nok,
                currency_code=supplier_invoice.currency,
                currency_amount=remaining if is_foreign else None,
                exchange_rate=supplier_invoice.exchange_rate if is_foreign else None,
            ),
        ]
    )
    posting.post(tx)
    db.add(tx)
    await db.flush()

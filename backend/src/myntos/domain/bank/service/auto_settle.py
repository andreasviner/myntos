"""Automatic settlement of bank lines matching an exact customer or supplier KID."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bank import camt
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.errors import FakturaError
from myntos.domain.faktura.models import DocumentType, SalesDocument
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.errors import LedgerError
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.errors import LeverandorError
from myntos.domain.leverandor.models import SupplierInvoice

from ._booking_guards import _lock_matching_psd2_instructions_for_lines
from ._common import logger
from .booking import settle_invoice_from_line, settle_supplier_invoice_from_line
from .suggestions import suggest

_MIN_REMITTANCE_KID_DIGITS = 5


def _norm_kid(value: str | None) -> str:
    """Normalise a Norwegian KID by removing internal and surrounding whitespace."""
    if not value:
        return ""
    return "".join(value.split())


def _text_contains_exact_kid(text: str | None, norm_kid: str) -> bool:
    """Return True when ``norm_kid`` appears as a standalone digit token in ``text``.

    Used only as a fallback when the bank omitted structured ``kid`` (for example
    when the payer pasted the invoice's KID into the unstructured payment message
    because the receiving account has no Nets OCR agreement). Requiring at least
    5 digits and non-digit boundaries stops years, short invoice numbers, or slices
    of a bank account number from ever matching by coincidence.
    """
    if not text or len(norm_kid) < _MIN_REMITTANCE_KID_DIGITS or not norm_kid.isdigit():
        return False
    return re.search(rf"(?<!\d){re.escape(norm_kid)}(?!\d)", text) is not None


@dataclass(frozen=True)
class AutoSettleKidResult:
    """Counts of unambiguous KID + exact-amount bank lines settled automatically."""

    customer_invoices_settled: int = 0
    supplier_invoices_settled: int = 0


async def auto_settle_exact_kid_matches(
    db: AsyncSession,
    *,
    company: Company,
    bank_account_id: int,
    created_by_user_id: int | None,
) -> AutoSettleKidResult:
    """Auto-settle unmatched NOK bank lines that unambiguously match KID and exact amount.

    Called during live PSD2 AIS sync so invoices paid with their exact KID and
    exact remaining NOK balance flip immediately from «Ubetalt» / «Forfalt» to
    «Betalt» without waiting for manual reconciliation. Every safety boundary of
    Norwegian bookkeeping stays enforced:

    1. **NOK only:** foreign-currency bank accounts and foreign-currency invoices
       require explicit FX agio/disagio confirmation and are never auto-settled.
    2. **Uniqueness:** if two open invoices share the same manually-typed KID,
       neither is settled automatically.
    3. **Exact Decimal amount to the øre:** partial payments and overpayments stay
       unmatched on ``/bank/`` so the person decides what the difference is.
    4. **No duplicate cash posting:** if an existing standing unmatched bank
       voucher already matches the line's amount, direction, and date window,
       auto-settlement holds back so the person can match or reverse the existing
       voucher instead of double-counting 1920.
    5. **Respects human reversals:** an invoice whose prior payment voucher was
       reversed is never re-settled automatically.
    6. **Savepoint isolation:** locked periods, closed financial years, or
       future-dated lines roll back only that single line and never abort the
       AIS sync.
    """
    bank_account = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == bank_account_id,
            CompanyBankAccount.company_id == company.id,
        )
    )
    if bank_account is None or bank_account.currency != camt.NOK:
        return AutoSettleKidResult()

    lines = list(
        await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.bank_account_id == bank_account_id,
                BankStatementLine.transaction_pk.is_(None),
                or_(
                    BankStatementLine.match_kind.is_(None),
                    BankStatementLine.match_kind.not_in(("splittet_bilag", "overforing")),
                ),
                ~BankStatementLine.voucher_matches.any(),
                BankStatementLine.currency == camt.NOK,
            )
            .options(selectinload(BankStatementLine.voucher_matches))
            .order_by(BankStatementLine.booking_date.asc(), BankStatementLine.id.asc())
        )
    )
    if not lines:
        return AutoSettleKidResult()

    incoming_lines = [line for line in lines if line.direction is CashFlowDirection.INN]
    outgoing_lines = [line for line in lines if line.direction is CashFlowDirection.UT]

    # Check existing unmatched bank vouchers once for the whole batch so an
    # already-entered cashflow/manual voucher is never doubled on 1920.
    voucher_suggestions = await suggest(db, company=company, lines=lines)
    today = faktura_payments.today_in_norway()

    # Pre-collect exact customer and supplier settlement candidates before any
    # posting so we can acquire all BankStatementLine, BankPaymentInstruction,
    # SalesDocument, and SupplierInvoice row locks in strict canonical ascending
    # order BEFORE the first settlement locks Journal(KASSE).
    customer_candidates: list[tuple[BankStatementLine, SalesDocument]] = []
    if incoming_lines:
        customer_docs = list(
            await db.scalars(
                select(SalesDocument)
                .where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.document_number.is_not(None),
                    SalesDocument.document_type == DocumentType.FAKTURA,
                    SalesDocument.currency_code == camt.NOK,
                    SalesDocument.payment_reference.is_not(None),
                    SalesDocument.payment_reference != "",
                )
                .options(selectinload(SalesDocument.lines))
            )
        )
        if customer_docs:
            settled_map = await faktura_payments.settlements(
                db, company=company, documents=customer_docs
            )
            open_docs_by_kid: dict[str, list[tuple[SalesDocument, Decimal]]] = {}
            open_doc_ids: list[int] = []
            for doc in customer_docs:
                st = settled_map.get(doc.id)
                norm_ref = _norm_kid(doc.payment_reference)
                if (
                    st is None
                    or not norm_ref
                    or st.outstanding <= ZERO
                    or st.state
                    not in {
                        faktura_payments.PaymentState.UBETALT,
                        faktura_payments.PaymentState.DELVIS_BETALT,
                    }
                ):
                    continue
                open_docs_by_kid.setdefault(norm_ref, []).append((doc, st.outstanding))
                open_doc_ids.append(doc.id)

            if open_doc_ids:
                reversed_doc_ids = {
                    pk
                    for pk in await db.scalars(
                        select(TransactionLine.settles_document_pk)
                        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                        .join(Journal, Journal.id == Transaction.journal_id)
                        .where(
                            Journal.company_id == company.id,
                            Transaction.reverses_transaction_pk.is_not(None),
                            TransactionLine.settles_document_pk.in_(open_doc_ids),
                        )
                    )
                    if pk is not None
                }
                claimed_doc_ids: set[int] = set()
                for line in incoming_lines:
                    if line.booking_date > today or voucher_suggestions.get(line.id):
                        continue
                    line_kid = _norm_kid(line.kid)
                    if line_kid:
                        raw_matches = open_docs_by_kid.get(line_kid, [])
                    else:
                        combined_text = " ".join(
                            part for part in (line.remittance, line.additional_info) if part
                        )
                        text_matches = [
                            docs
                            for kid_key, docs in open_docs_by_kid.items()
                            if _text_contains_exact_kid(combined_text, kid_key)
                        ]
                        raw_matches = text_matches[0] if len(text_matches) == 1 else []
                    if len(raw_matches) != 1:
                        continue
                    doc, outstanding = raw_matches[0]
                    if doc.id in claimed_doc_ids or doc.id in reversed_doc_ids:
                        continue
                    if line.amount != outstanding:
                        continue
                    claimed_doc_ids.add(doc.id)
                    customer_candidates.append((line, doc))

    supplier_candidates: list[tuple[BankStatementLine, SupplierInvoice]] = []
    if outgoing_lines:
        open_bills = await leverandor_service.open_supplier_invoices(db, company=company)
        open_bills_by_kid: dict[str, list[tuple[SupplierInvoice, Decimal]]] = {}
        open_bill_ids: list[int] = []
        for inv, bill_st in open_bills:
            norm_ref = _norm_kid(inv.payment_reference)
            if (
                inv.is_credit_note
                or inv.currency != camt.NOK
                or not norm_ref
                or bill_st.outstanding <= ZERO
            ):
                continue
            open_bills_by_kid.setdefault(norm_ref, []).append((inv, bill_st.outstanding))
            open_bill_ids.append(inv.id)

        if open_bill_ids:
            reversed_bill_ids = {
                pk
                for pk in await db.scalars(
                    select(TransactionLine.settles_supplier_invoice_pk)
                    .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(
                        Journal.company_id == company.id,
                        Transaction.reverses_transaction_pk.is_not(None),
                        TransactionLine.settles_supplier_invoice_pk.in_(open_bill_ids),
                    )
                )
                if pk is not None
            }
            claimed_bill_ids: set[int] = set()
            for line in outgoing_lines:
                if line.booking_date > today or voucher_suggestions.get(line.id):
                    continue
                line_kid = _norm_kid(line.kid)
                if line_kid:
                    raw_bill_matches = open_bills_by_kid.get(line_kid, [])
                else:
                    combined_text = " ".join(
                        part for part in (line.remittance, line.additional_info) if part
                    )
                    bill_text_matches = [
                        bills
                        for kid_key, bills in open_bills_by_kid.items()
                        if _text_contains_exact_kid(combined_text, kid_key)
                    ]
                    raw_bill_matches = bill_text_matches[0] if len(bill_text_matches) == 1 else []
                if len(raw_bill_matches) != 1:
                    continue
                inv, outstanding = raw_bill_matches[0]
                if inv.id in claimed_bill_ids or inv.id in reversed_bill_ids:
                    continue
                if line.amount != outstanding:
                    continue
                claimed_bill_ids.add(inv.id)
                supplier_candidates.append((line, inv))

    if not customer_candidates and not supplier_candidates:
        return AutoSettleKidResult()

    # Pre-lock in canonical order (ASC IDs):
    # BankStatementLine -> BankPaymentInstruction -> SalesDocument -> SupplierInvoice.
    candidate_line_ids = sorted(
        {ln.id for ln, _ in customer_candidates} | {ln.id for ln, _ in supplier_candidates}
    )
    locked_lines = list(
        await db.scalars(
            select(BankStatementLine)
            .where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.id.in_(candidate_line_ids),
            )
            .options(selectinload(BankStatementLine.voucher_matches))
            .order_by(BankStatementLine.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    locked_line_by_id = {ln.id: ln for ln in locked_lines}

    supplier_inv_by_line = {ln.id: inv.id for ln, inv in supplier_candidates}
    locked_supplier_lines = [
        locked_line_by_id[ln.id] for ln, _ in supplier_candidates if ln.id in locked_line_by_id
    ]
    prelocked_psd2 = await _lock_matching_psd2_instructions_for_lines(
        db,
        company=company,
        lines=locked_supplier_lines,
        supplier_invoice_ids=supplier_inv_by_line,
    )

    candidate_doc_ids = sorted({doc.id for _, doc in customer_candidates})
    if candidate_doc_ids:
        await db.execute(
            select(SalesDocument.id)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.id.in_(candidate_doc_ids),
            )
            .order_by(SalesDocument.id.asc())
            .with_for_update()
        )

    candidate_bill_ids = sorted({inv.id for _, inv in supplier_candidates})
    if candidate_bill_ids:
        await db.execute(
            select(SupplierInvoice.id)
            .where(
                SupplierInvoice.company_id == company.id,
                SupplierInvoice.id.in_(candidate_bill_ids),
            )
            .order_by(SupplierInvoice.id.asc())
            .with_for_update()
        )

    # Pre-lock all distinct FinancialYear rows in ascending year order BEFORE
    # item 1 acquires Journal(KASSE) FOR UPDATE so cross-year KID batches never
    # invert FinancialYear -> Journal against closing/period locks.
    distinct_years = sorted({ln.booking_date.year for ln in locked_lines})
    if distinct_years:
        existing_fy_rows = list(
            await db.scalars(
                select(FinancialYear)
                .where(
                    FinancialYear.company_id == company.id,
                    FinancialYear.year.in_(distinct_years),
                )
                .order_by(FinancialYear.year.asc())
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        )
        existing_fy_years = {fy.year for fy in existing_fy_rows}
        for yr in distinct_years:
            if yr in existing_fy_years:
                continue
            try:
                async with db.begin_nested():
                    await ledger_service.ensure_financial_year(db, company, yr)
            except LedgerError:
                continue

    customer_settled = 0
    for line, doc in customer_candidates:
        fresh_line = locked_line_by_id.get(line.id)
        if fresh_line is None or fresh_line.is_matched:
            continue
        try:
            async with db.begin_nested():
                await settle_invoice_from_line(
                    db,
                    company=company,
                    line_pk=line.id,
                    document_pk=doc.id,
                    created_by_user_id=created_by_user_id,
                )
        except (LedgerError, FakturaError) as exc:
            logger.info(
                "Skipped auto-settlement of bank line %s against invoice %s (%s)",
                line.id,
                doc.id,
                type(exc).__name__,
            )
            continue
        customer_settled += 1

    supplier_settled = 0
    for line, inv in supplier_candidates:
        fresh_line = locked_line_by_id.get(line.id)
        if fresh_line is None or fresh_line.is_matched:
            continue
        try:
            async with db.begin_nested():
                await settle_supplier_invoice_from_line(
                    db,
                    company=company,
                    line_pk=line.id,
                    supplier_invoice_pk=inv.id,
                    created_by_user_id=created_by_user_id,
                    _prelocked_psd2=prelocked_psd2.get(line.id, ()),
                )
        except (LedgerError, LeverandorError, FakturaError) as exc:
            logger.info(
                "Skipped auto-settlement of bank line %s against supplier invoice %s (%s)",
                line.id,
                inv.id,
                type(exc).__name__,
            )
            continue
        supplier_settled += 1

    return AutoSettleKidResult(
        customer_invoices_settled=customer_settled,
        supplier_invoices_settled=supplier_settled,
    )

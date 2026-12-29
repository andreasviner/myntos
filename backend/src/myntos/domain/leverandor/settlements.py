"""Derived settlement state, voucher readbacks, and listing for supplier invoices."""

from __future__ import annotations

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import oslo_today
from myntos.domain.ledger import dimensions
from myntos.domain.ledger.chart import (
    FX_GAIN_ACCOUNT,
    FX_LOSS_ACCOUNT,
    PAYABLES_ACCOUNT,
    SUPPLIER_CREDIT_NOTE_OFFSET_VOUCHER_TYPE,
    TAX_CODES_BY_CODE,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.ledger.service import PAYMENT_ACCOUNTS
from myntos.domain.leverandor.errors import SupplierInvoiceNotFoundError
from myntos.domain.leverandor.models import SupplierInvoice

today_in_norway = oslo_today
_MAX_PG_INT32 = 2_147_483_647


class SupplierPaymentState(enum.StrEnum):
    """Derived status of a supplier invoice, read off 2400 and reversals."""

    UBETALT = "ubetalt"
    DELVIS_BETALT = "delvis_betalt"
    BETALT = "betalt"
    FORFALT = "forfalt"
    REVERSERT = "reversert"


@dataclass(frozen=True)
class SupplierInvoiceLineView:
    """One posted cost line read back from the purchase voucher."""

    type_code: str | None
    gross_amount: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    account_number: str
    account_description: str
    tax_code: str | None
    description: str
    dimension_value_ids: tuple[int, ...] = ()
    currency_amount: Decimal | None = None


@dataclass(frozen=True)
class SupplierPayment:
    """One standing payment (or credit-note refund) against a supplier invoice."""

    voucher_id: int
    voucher_no: str
    paid_on: date
    # Settled amount in the invoice's currency (NOK for NOK bills, foreign for FX bills).
    amount: Decimal
    payment_account: str
    # Actual NOK leaving (or entering for credit note) 1920/1900.
    paid_nok: Decimal = ZERO
    # Carrying NOK relieved off 2400 Leverandørgjeld.
    settled_nok: Decimal = ZERO
    # Realized FX difference in NOK: > 0 = gain (Cr 8060), < 0 = loss (Dr 8160).
    fx_gain_loss: Decimal = ZERO


@dataclass(frozen=True)
class SupplierSettlement:
    """Derived payment state of a supplier invoice."""

    paid_amount: Decimal
    outstanding: Decimal
    payment_state: SupplierPaymentState
    overdue: bool
    reversed_by_voucher_id: int | None
    payments: tuple[SupplierPayment, ...]
    paid_nok: Decimal = ZERO
    outstanding_nok: Decimal = ZERO


@dataclass
class _PaymentVoucherBreakdown:
    payment_account: str = ""
    paid_nok: Decimal = ZERO
    fx_gain_loss: Decimal = ZERO


@dataclass(frozen=True)
class PayablesSummary:
    """Headline figures for open supplier payables, always restated in NOK."""

    unpaid_total: Decimal
    unpaid_count: int
    overdue_total: Decimal
    overdue_count: int


def effective_nok_gross(invoice: SupplierInvoice) -> Decimal:
    """Carrying NOK gross amount on 2400, falling back to ``gross_amount`` for legacy NOK rows."""
    if invoice.currency == "NOK" and invoice.nok_gross_total == ZERO:
        return invoice.gross_amount
    return invoice.nok_gross_total


def _supplier_invoice_query() -> Select[tuple[SupplierInvoice]]:
    return select(SupplierInvoice).options(
        selectinload(SupplierInvoice.party),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.account),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.party),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.tax_code),
        selectinload(SupplierInvoice.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.analysis),
    )


async def get_supplier_invoice(
    db: AsyncSession,
    *,
    company: Company,
    supplier_invoice_id: int,
    populate_existing: bool = False,
) -> SupplierInvoice:
    """Load one supplier invoice belonging to ``company``, or raise 404."""
    if supplier_invoice_id < 1 or supplier_invoice_id > _MAX_PG_INT32:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")
    stmt = _supplier_invoice_query().where(
        SupplierInvoice.id == supplier_invoice_id,
        SupplierInvoice.company_id == company.id,
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    invoice = await db.scalar(stmt)
    if invoice is None:
        raise SupplierInvoiceNotFoundError("finner ikke leverandørfakturaen")
    return invoice


def _record_id_key(line: TransactionLine) -> tuple[int, int, str]:
    raw = (line.record_id or "").strip()
    if raw.isascii() and raw.isdigit():
        return (0, int(raw), "")
    return (1, 0, raw)


def lines_of(invoice: SupplierInvoice) -> tuple[SupplierInvoiceLineView, ...]:
    """Read back the cost/basis lines from the supplier invoice's purchase voucher."""
    parts: list[SupplierInvoiceLineView] = []
    for line in sorted(invoice.transaction.lines, key=_record_id_key):
        if line.entry_type is None:
            continue
        amount = (line.debit or ZERO) + (line.credit or ZERO)
        vat = (line.debit_tax_amount or ZERO) + (line.credit_tax_amount or ZERO)
        code = line.tax_code.code if line.tax_code is not None else None
        seed = TAX_CODES_BY_CODE.get(code) if code is not None else None
        if seed is not None and seed.vat_only:
            net, gross = ZERO, vat
        elif seed is not None and seed.reverse_charge:
            net, gross = amount, amount
        else:
            net, gross = amount, amount + vat
        parts.append(
            SupplierInvoiceLineView(
                type_code=line.entry_type,
                gross_amount=gross,
                net_amount=net,
                vat_amount=vat,
                account_number=line.account.account_number,
                account_description=line.account.description,
                tax_code=code,
                description=line.description,
                dimension_value_ids=dimensions.allocated_ids(line),
                currency_amount=line.currency_amount,
            )
        )
    return tuple(parts)


def document_totals_of(invoice: SupplierInvoice) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(net_total, vat_total, gross_total)`` in the invoice's billing currency."""
    if invoice.currency == "NOK":
        if invoice.nok_gross_total > ZERO:
            return invoice.nok_net_total, invoice.nok_vat_total, invoice.gross_amount
        line_views = lines_of(invoice)
        net_nok = sum((ln.net_amount for ln in line_views), ZERO)
        vat_nok = sum((ln.vat_amount for ln in line_views), ZERO)
        return net_nok, vat_nok, invoice.gross_amount

    net_foreign = ZERO
    for line in invoice.transaction.lines:
        if line.entry_type is None:
            continue
        code = line.tax_code.code if line.tax_code is not None else None
        seed = TAX_CODES_BY_CODE.get(code) if code is not None else None
        if seed is not None and seed.vat_only:
            continue
        if line.currency_amount is not None:
            net_foreign += line.currency_amount
    vat_foreign = max(ZERO, invoice.gross_amount - net_foreign)
    return net_foreign, vat_foreign, invoice.gross_amount


def _signed_inv_amount(
    invoice: SupplierInvoice,
    *,
    debit: Decimal,
    credit: Decimal,
    currency_code: str | None,
    currency_amount: Decimal | None,
) -> Decimal:
    """Resolve signed settled amount in ``invoice.currency`` (reversal-safe)."""
    nok_signed = (credit - debit) if invoice.is_credit_note else (debit - credit)
    if invoice.currency == "NOK":
        return nok_signed
    if currency_amount is not None and currency_code == invoice.currency:
        positive = (credit > debit) if invoice.is_credit_note else (debit > credit)
        return currency_amount if positive else -currency_amount
    rate = invoice.exchange_rate if invoice.exchange_rate > ZERO else Decimal("1")
    return quantize_money(nok_signed / rate)


async def _voucher_breakdowns(
    db: AsyncSession, company: Company, voucher_pks: Sequence[int]
) -> dict[int, _PaymentVoucherBreakdown]:
    """Read bank/cash (or prepayment) account, actual NOK cash movement, and FX gain/loss."""
    if not voucher_pks:
        return {}
    rows = await db.execute(
        select(
            TransactionLine.transaction_pk,
            Account.account_number,
            TransactionLine.debit,
            TransactionLine.credit,
        )
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Account.company_id == company.id,
            TransactionLine.transaction_pk.in_(list(voucher_pks)),
            Account.account_number != PAYABLES_ACCOUNT,
        )
    )
    found: dict[int, _PaymentVoucherBreakdown] = {}
    for voucher_pk, account_number, raw_debit, raw_credit in rows.all():
        debit = raw_debit or ZERO
        credit = raw_credit or ZERO
        entry = found.setdefault(voucher_pk, _PaymentVoucherBreakdown())
        if account_number == FX_GAIN_ACCOUNT:
            entry.fx_gain_loss += credit - debit
        elif account_number == FX_LOSS_ACCOUNT:
            entry.fx_gain_loss -= debit - credit
        elif account_number in PAYMENT_ACCOUNTS or not entry.payment_account:
            entry.payment_account = account_number
            entry.paid_nok = credit if credit > ZERO else debit
    return found


async def settlements(
    db: AsyncSession,
    *,
    company: Company,
    invoices: Sequence[SupplierInvoice],
    today: date | None = None,
) -> dict[int, SupplierSettlement]:
    """Derive payment status for ``invoices`` directly from 2400 lines and reversals."""
    if not invoices:
        return {}
    as_of = today or today_in_norway()
    ids = [inv.id for inv in invoices]
    tx_pks = [inv.transaction_pk for inv in invoices]

    reversal_rows = (
        await db.execute(
            select(Transaction.reverses_transaction_pk, Transaction.id)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.reverses_transaction_pk.in_(tx_pks),
            )
        )
    ).all()
    reversed_tx: dict[int, int] = {
        int(orig): int(rev) for orig, rev in reversal_rows if orig is not None
    }

    rows = (
        await db.execute(
            select(
                TransactionLine.settles_supplier_invoice_pk,
                Transaction.id,
                Transaction.transaction_id,
                Transaction.transaction_date,
                Transaction.voucher_type,
                Transaction.reverses_transaction_pk,
                TransactionLine.debit,
                TransactionLine.credit,
                TransactionLine.currency_code,
                TransactionLine.currency_amount,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                TransactionLine.settles_supplier_invoice_pk.in_(ids),
            )
            .order_by(Transaction.transaction_date, Transaction.id)
        )
    ).all()
    reversed_payments = {
        row.reverses_transaction_pk for row in rows if row.reverses_transaction_pk is not None
    }
    standing = [
        row
        for row in rows
        if row.reverses_transaction_pk is None and row.id not in reversed_payments
    ]
    breakdowns = await _voucher_breakdowns(db, company, [row.id for row in standing])

    by_id = {inv.id: inv for inv in invoices}
    paid_totals: dict[int, Decimal] = {}
    paid_nok_totals: dict[int, Decimal] = {}
    for row in rows:
        inv = by_id[row.settles_supplier_invoice_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        moved_nok = (credit - debit) if inv.is_credit_note else (debit - credit)
        moved_doc = _signed_inv_amount(
            inv,
            debit=debit,
            credit=credit,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
        )
        paid_nok_totals[inv.id] = paid_nok_totals.get(inv.id, ZERO) + moved_nok
        paid_totals[inv.id] = paid_totals.get(inv.id, ZERO) + moved_doc

    listed: dict[int, list[SupplierPayment]] = {}
    for row in standing:
        inv = by_id[row.settles_supplier_invoice_pk]
        debit = row.debit or ZERO
        credit = row.credit or ZERO
        settled_nok = (credit - debit) if inv.is_credit_note else (debit - credit)
        settled_doc = _signed_inv_amount(
            inv,
            debit=debit,
            credit=credit,
            currency_code=row.currency_code,
            currency_amount=row.currency_amount,
        )
        detail = breakdowns.get(row.id)
        is_cn_offset = row.voucher_type == SUPPLIER_CREDIT_NOTE_OFFSET_VOUCHER_TYPE
        listed.setdefault(inv.id, []).append(
            SupplierPayment(
                voucher_id=row.id,
                voucher_no=row.transaction_id,
                paid_on=row.transaction_date,
                amount=settled_doc,
                payment_account=(
                    PAYABLES_ACCOUNT
                    if is_cn_offset
                    else (detail.payment_account if detail is not None else "")
                ),
                paid_nok=(
                    settled_nok
                    if is_cn_offset
                    else (detail.paid_nok if detail is not None else settled_nok)
                ),
                settled_nok=settled_nok,
                fx_gain_loss=detail.fx_gain_loss if detail is not None else ZERO,
            )
        )

    result: dict[int, SupplierSettlement] = {}
    for inv in invoices:
        rev_id = reversed_tx.get(inv.transaction_pk)
        paid = paid_totals.get(inv.id, ZERO)
        paid_nok = paid_nok_totals.get(inv.id, ZERO)
        if rev_id is not None:
            result[inv.id] = SupplierSettlement(
                paid_amount=paid,
                outstanding=ZERO,
                payment_state=SupplierPaymentState.REVERSERT,
                overdue=False,
                reversed_by_voucher_id=rev_id,
                payments=tuple(listed.get(inv.id, ())),
                paid_nok=paid_nok,
                outstanding_nok=ZERO,
            )
            continue
        outstanding = inv.gross_amount - paid
        outstanding_nok = effective_nok_gross(inv) - paid_nok
        if outstanding <= ZERO:
            state = SupplierPaymentState.BETALT
            overdue = False
        elif not inv.is_credit_note and inv.due_date < as_of:
            state = SupplierPaymentState.FORFALT
            overdue = True
        elif paid > ZERO:
            state = SupplierPaymentState.DELVIS_BETALT
            overdue = False
        else:
            state = SupplierPaymentState.UBETALT
            overdue = False
        result[inv.id] = SupplierSettlement(
            paid_amount=paid,
            outstanding=outstanding,
            payment_state=state,
            overdue=overdue,
            reversed_by_voucher_id=None,
            payments=tuple(listed.get(inv.id, ())),
            paid_nok=paid_nok,
            outstanding_nok=outstanding_nok,
        )
    return result


async def settlement_of(
    db: AsyncSession,
    *,
    company: Company,
    invoice: SupplierInvoice,
    today: date | None = None,
) -> SupplierSettlement:
    return (await settlements(db, company=company, invoices=[invoice], today=today))[invoice.id]


async def list_supplier_invoices(
    db: AsyncSession,
    *,
    company: Company,
    status_filter: str | None = None,
    party_id: int | None = None,
    fra: date | None = None,
    til: date | None = None,
    sok: str | None = None,
    today: date | None = None,
) -> tuple[list[tuple[SupplierInvoice, SupplierSettlement]], PayablesSummary]:
    """List supplier invoices with derived payment state and open-payables summary."""
    if party_id is not None and (party_id < 1 or party_id > _MAX_PG_INT32):
        return [], PayablesSummary(
            unpaid_total=ZERO,
            unpaid_count=0,
            overdue_total=ZERO,
            overdue_count=0,
        )
    query = _supplier_invoice_query().where(SupplierInvoice.company_id == company.id)
    if party_id is not None:
        query = query.where(SupplierInvoice.party_id == party_id)
    all_invoices = list(
        await db.scalars(query.order_by(SupplierInvoice.due_date, SupplierInvoice.id))
    )
    as_of = today or today_in_norway()
    settled = await settlements(db, company=company, invoices=all_invoices, today=as_of)

    unpaid_total = ZERO
    unpaid_count = 0
    overdue_total = ZERO
    overdue_count = 0
    for inv in all_invoices:
        st = settled[inv.id]
        if st.payment_state in (
            SupplierPaymentState.UBETALT,
            SupplierPaymentState.DELVIS_BETALT,
            SupplierPaymentState.FORFALT,
        ):
            unpaid_count += 1
            if inv.is_credit_note:
                unpaid_total -= st.outstanding_nok
            else:
                unpaid_total += st.outstanding_nok
            if st.overdue:
                overdue_count += 1
                overdue_total += st.outstanding_nok

    summary = PayablesSummary(
        unpaid_total=unpaid_total,
        unpaid_count=unpaid_count,
        overdue_total=overdue_total,
        overdue_count=overdue_count,
    )

    open_states = {
        SupplierPaymentState.UBETALT,
        SupplierPaymentState.DELVIS_BETALT,
        SupplierPaymentState.FORFALT,
    }
    needle = sok.strip().casefold() if sok and sok.strip() else None
    filtered: list[tuple[SupplierInvoice, SupplierSettlement]] = []
    for inv in all_invoices:
        if fra is not None and inv.invoice_date < fra:
            continue
        if til is not None and inv.invoice_date > til:
            continue
        if needle is not None:
            haystack = (
                inv.invoice_number,
                inv.payment_reference or "",
                inv.party.name if inv.party is not None else "",
                inv.description,
            )
            if not any(needle in value.casefold() for value in haystack):
                continue
        st = settled[inv.id]
        if status_filter is None or status_filter == "alle":
            filtered.append((inv, st))
        elif status_filter == "ubetalt":
            if st.payment_state in open_states:
                filtered.append((inv, st))
        elif status_filter == "forfalt":
            if st.payment_state is SupplierPaymentState.FORFALT:
                filtered.append((inv, st))
        elif status_filter == "betalt":
            if st.payment_state is SupplierPaymentState.BETALT:
                filtered.append((inv, st))
        elif status_filter == "reversert":
            if st.payment_state is SupplierPaymentState.REVERSERT:
                filtered.append((inv, st))
        elif (
            status_filter == "delvis_betalt"
            and st.payment_state is SupplierPaymentState.DELVIS_BETALT
        ):
            filtered.append((inv, st))

    if status_filter in ("ubetalt", "forfalt", "delvis_betalt"):
        filtered.sort(key=lambda pair: (pair[0].due_date, pair[0].id))
    else:
        filtered.sort(key=lambda pair: (pair[0].invoice_date, pair[0].id), reverse=True)

    return filtered, summary


async def open_supplier_invoices(
    db: AsyncSession, *, company: Company, today: date | None = None
) -> list[tuple[SupplierInvoice, SupplierSettlement]]:
    """All unpaid/partially-paid non-credit-note supplier invoices, for bank matching."""
    rows, _ = await list_supplier_invoices(
        db, company=company, status_filter="ubetalt", today=today
    )
    return [(inv, st) for inv, st in rows if not inv.is_credit_note and st.outstanding > ZERO]


async def supplier_invoice_ids_by_voucher(
    db: AsyncSession, *, company: Company, voucher_pks: Sequence[int]
) -> dict[int, int]:
    """``{transaction_pk: supplier_invoice.id}`` for linking mottatt records to AP."""
    wanted = [pk for pk in voucher_pks if pk is not None and 1 <= pk <= _MAX_PG_INT32]
    if not wanted:
        return {}
    rows = await db.execute(
        select(SupplierInvoice.transaction_pk, SupplierInvoice.id).where(
            SupplierInvoice.company_id == company.id,
            SupplierInvoice.transaction_pk.in_(wanted),
        )
    )
    return {int(tx_pk): int(inv_id) for tx_pk, inv_id in rows}

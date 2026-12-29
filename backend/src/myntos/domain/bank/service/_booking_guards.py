"""PSD2 payment-instruction pre-locking/settlement and duplicate obligation guards.

Split out of :mod:`myntos.domain.bank.service.booking` to keep each bank booking
module focused and under the modularity limit. Helpers remain re-exported from
:mod:`myntos.domain.bank.service.booking` and :mod:`myntos.domain.bank.service`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import exists, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.core.clock import utc_now
from myntos.core.formatting import format_kroner as _kroner
from myntos.domain.bank.errors import BankStatementConflictError
from myntos.domain.bank.models import (
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankPaymentInstruction,
    BankVoucherSplitLine,
    PaymentBatchItem,
)
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    BANK_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ORE, ZERO

from .suggestions import normalize_end_to_end_id

_FX_TOLERANCE_LOW = Decimal("0.92")
_FX_TOLERANCE_HIGH = Decimal("1.08")

_OBLIGATION_TYPE_ACCOUNTS: dict[str, tuple[str, str]] = {
    "mva_oppgjor": (VAT_SETTLEMENT_ACCOUNT, "mva-betaling"),
    "mva_tilgode": (VAT_SETTLEMENT_ACCOUNT, "mva-tilbakebetaling"),
    "lonn_utbetaling": (SALARY_PAYABLE_ACCOUNT, "lønnsutbetaling"),
    "forskuddstrekk": (WITHHOLDING_TAX_ACCOUNT, "forskuddstrekk"),
    "arbeidsgiveravgift_oppgjor": (AGA_PAYABLE_ACCOUNT, "arbeidsgiveravgift"),
}


def parse_fx_rate(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    cleaned = raw.strip().replace(",", ".")
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > 15 or value <= ZERO:
        return None
    return value


def expected_psd2_nok_band(
    instr: BankPaymentInstruction,
) -> tuple[Decimal, Decimal] | None:
    """Return ``(min_nok, max_nok)`` expected bank debit for ``instr``, or ``None``.

    For NOK payments and foreign-currency payments with a bank-reported NOK
    ``cost_amount``, returns an exact ``(amount, amount)`` band. For cross-border
    payments carrying only an indicative ``exchange_rate``, returns a tight
    ±8 % FX spread band around ``amount * exchange_rate`` so a separate small
    bank-fee statement line sharing ``EndToEndId`` can never hijack settlement.
    """
    if (instr.currency or "NOK").upper() == "NOK":
        exact = instr.amount.quantize(ORE)
        return exact, exact
    cost_ccy = (instr.cost_currency or instr.source_currency or "NOK").upper()
    if instr.cost_amount is not None and cost_ccy == "NOK":
        exact = instr.cost_amount.quantize(ORE)
        return exact, exact
    rate = parse_fx_rate(instr.exchange_rate)
    if rate is not None:
        est = (instr.amount * rate).quantize(ORE, rounding=ROUND_HALF_UP)
        low = (est * _FX_TOLERANCE_LOW).quantize(ORE, rounding=ROUND_HALF_UP)
        high = (est * _FX_TOLERANCE_HIGH).quantize(ORE, rounding=ROUND_HALF_UP)
        return low, high
    return None


def _psd2_instruction_matches_nok_amount(instr: BankPaymentInstruction, amount: Decimal) -> bool:
    """Return True when ``amount`` matches ``instr``'s expected settled NOK band.

    Prevents a separate bank-fee statement line that reuses the payment's
    ``EndToEndId`` from falsely marking the principal payment instruction
    as settled (including for cross-border FX payments without ``cost_amount``).
    """
    band = expected_psd2_nok_band(instr)
    if band is None:
        return False
    low, high = band
    return low <= amount.quantize(ORE) <= high


async def _find_psd2_candidate_ids_for_line(
    db: AsyncSession,
    *,
    company: Company,
    line: BankStatementLine,
    supplier_invoice_id: int | None = None,
) -> list[int]:
    """Find ``Completed`` unsettled ``BankPaymentInstruction`` IDs matching ``line``."""
    if line.direction is not CashFlowDirection.UT:
        return []
    e2e = normalize_end_to_end_id(line.end_to_end_id)
    if e2e is not None:
        rows = list(
            await db.scalars(
                select(BankPaymentInstruction)
                .where(
                    BankPaymentInstruction.company_id == company.id,
                    func.upper(func.trim(BankPaymentInstruction.end_to_end_id)) == e2e,
                    BankPaymentInstruction.status == "Completed",
                    BankPaymentInstruction.settled_transaction_pk.is_(None),
                    or_(
                        func.upper(BankPaymentInstruction.currency) != "NOK",
                        BankPaymentInstruction.amount == line.amount,
                    ),
                )
                .order_by(BankPaymentInstruction.id.asc())
            )
        )
        return [
            instr.id for instr in rows if _psd2_instruction_matches_nok_amount(instr, line.amount)
        ]
    if supplier_invoice_id is not None:
        ids = list(
            await db.scalars(
                select(BankPaymentInstruction.id)
                .outerjoin(
                    PaymentBatchItem,
                    BankPaymentInstruction.payment_batch_item_id == PaymentBatchItem.id,
                )
                .where(
                    BankPaymentInstruction.company_id == company.id,
                    or_(
                        BankPaymentInstruction.supplier_invoice_id == supplier_invoice_id,
                        (
                            (PaymentBatchItem.company_id == company.id)
                            & (PaymentBatchItem.supplier_invoice_id == supplier_invoice_id)
                        ),
                    ),
                    BankPaymentInstruction.status == "Completed",
                    BankPaymentInstruction.settled_transaction_pk.is_(None),
                    BankPaymentInstruction.currency == "NOK",
                    BankPaymentInstruction.amount == line.amount,
                )
                .order_by(BankPaymentInstruction.id.desc())
                .limit(2)
            )
        )
        if len(ids) == 1:
            return [int(ids[0])]
    return []


async def _lock_matching_psd2_instructions(
    db: AsyncSession,
    *,
    company: Company,
    line: BankStatementLine,
    supplier_invoice_id: int | None = None,
) -> list[BankPaymentInstruction]:
    """Pre-lock matching ``Completed`` unsettled PSD2 instructions in ascending ID order.

    Must be called immediately after locking ``BankStatementLine`` and BEFORE
    acquiring ``SupplierInvoice``, ``Transaction``, ``FinancialYear``, or
    ``Journal`` locks so concurrent ``book_psd2_payment`` calls never deadlock
    AB-BA on ``(BankPaymentInstruction, Journal)``.
    """
    if line.direction is not CashFlowDirection.UT:
        return []
    candidate_ids = await _find_psd2_candidate_ids_for_line(
        db,
        company=company,
        line=line,
        supplier_invoice_id=supplier_invoice_id,
    )
    if not candidate_ids:
        return []
    locked = list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.id.in_(sorted(set(candidate_ids))),
            )
            .order_by(BankPaymentInstruction.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    return [
        instr
        for instr in locked
        if instr.status == "Completed"
        and instr.settled_transaction_pk is None
        and _psd2_instruction_matches_nok_amount(instr, line.amount)
    ]


async def _lock_matching_psd2_instructions_for_lines(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    supplier_invoice_ids: Mapping[int, int] | None = None,
) -> dict[int, list[BankPaymentInstruction]]:
    """Batch pre-lock matching ``Completed`` unsettled PSD2 instructions in ascending ID order."""
    ids_by_line: dict[int, list[int]] = {}
    all_ids: set[int] = set()
    for line in lines:
        if line.direction is not CashFlowDirection.UT:
            continue
        inv_id = supplier_invoice_ids.get(line.id) if supplier_invoice_ids is not None else None
        cids = await _find_psd2_candidate_ids_for_line(
            db, company=company, line=line, supplier_invoice_id=inv_id
        )
        if cids:
            ids_by_line[line.id] = cids
            all_ids.update(cids)
    if not all_ids:
        return {}
    locked_rows = list(
        await db.scalars(
            select(BankPaymentInstruction)
            .where(
                BankPaymentInstruction.company_id == company.id,
                BankPaymentInstruction.id.in_(sorted(all_ids)),
            )
            .order_by(BankPaymentInstruction.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    locked_by_id = {row.id: row for row in locked_rows}
    line_by_id = {line.id: line for line in lines}
    result: dict[int, list[BankPaymentInstruction]] = {}
    for line_id, cids in ids_by_line.items():
        line = line_by_id[line_id]
        matched = [
            locked_by_id[cid]
            for cid in sorted(set(cids))
            if cid in locked_by_id
            and locked_by_id[cid].status == "Completed"
            and locked_by_id[cid].settled_transaction_pk is None
            and _psd2_instruction_matches_nok_amount(locked_by_id[cid], line.amount)
        ]
        result[line_id] = matched
    return result


async def _mark_matching_psd2_instruction_settled(
    db: AsyncSession,
    *,
    company: Company,
    line: BankStatementLine,
    transaction: Transaction,
    supplier_invoice_id: int | None = None,
    locked_instructions: Sequence[BankPaymentInstruction] | None = None,
) -> None:
    """Mark a matching outgoing ``Completed`` PSD2 instruction as settled by ``transaction``.

    Matches primarily on ``EndToEndId`` + NOK amount; when a bank omits
    ``EndToEndId`` on the booked statement line for a supplier-invoice
    settlement, falls back cleanly to an unambiguous ``Completed`` unsettled
    PSD2 payment matching the exact ``supplier_invoice_id`` and NOK amount so
    part-paid bills never stay stuck.

    Callers booking a voucher should pass ``locked_instructions`` obtained from
    :func:`_lock_matching_psd2_instructions` BEFORE locking ``Journal`` so lock
    order stays strictly ``BankStatementLine -> BankPaymentInstruction -> Journal``.
    """
    if line.direction is not CashFlowDirection.UT:
        return
    candidates = (
        list(locked_instructions)
        if locked_instructions is not None
        else await _lock_matching_psd2_instructions(
            db,
            company=company,
            line=line,
            supplier_invoice_id=supplier_invoice_id,
        )
    )
    eligible = [
        instr
        for instr in candidates
        if instr.status == "Completed"
        and instr.settled_transaction_pk is None
        and _psd2_instruction_matches_nok_amount(instr, line.amount)
    ]
    if not eligible:
        return
    e2e = normalize_end_to_end_id(line.end_to_end_id)
    if e2e is None and len(eligible) != 1:
        return
    instr = max(eligible, key=lambda row: row.id)
    instr.settled_transaction_pk = transaction.id
    instr.updated_at = utc_now()
    await db.flush()


async def _assert_no_duplicate_obligation_payment(
    db: AsyncSession,
    *,
    company: Company,
    line: BankStatementLine,
    type_code: str,
    payment_account_number: str | None,
) -> None:
    """Block duplicate booking of a VAT or payroll payment already posted in the ledger."""
    spec = _OBLIGATION_TYPE_ACCOUNTS.get(type_code)
    if spec is None:
        return
    obligation_account, label = spec

    rev = aliased(Transaction)
    rev_journal = aliased(Journal)
    if line.direction is CashFlowDirection.UT:
        e2e = normalize_end_to_end_id(line.end_to_end_id)
        if e2e is not None:
            settled_rows = list(
                await db.scalars(
                    select(BankPaymentInstruction)
                    .where(
                        BankPaymentInstruction.company_id == company.id,
                        func.upper(func.trim(BankPaymentInstruction.end_to_end_id)) == e2e,
                        BankPaymentInstruction.settled_transaction_pk.is_not(None),
                        or_(
                            func.upper(BankPaymentInstruction.currency) != "NOK",
                            BankPaymentInstruction.amount == line.amount,
                        ),
                    )
                    .order_by(BankPaymentInstruction.id.desc())
                )
            )
            settled_pk = next(
                (
                    instr.settled_transaction_pk
                    for instr in settled_rows
                    if instr.settled_transaction_pk is not None
                    and _psd2_instruction_matches_nok_amount(instr, line.amount)
                ),
                None,
            )
            if settled_pk is not None:
                settled_tx = await db.scalar(
                    select(Transaction)
                    .join(Journal, Journal.id == Transaction.journal_id)
                    .where(
                        Journal.company_id == company.id,
                        Transaction.id == settled_pk,
                        Transaction.posted_at.is_not(None),
                        Transaction.reverses_transaction_pk.is_(None),
                        not_(
                            exists(
                                select(rev.id)
                                .join(rev_journal, rev_journal.id == rev.journal_id)
                                .where(
                                    rev_journal.company_id == company.id,
                                    rev.reverses_transaction_pk == Transaction.id,
                                    rev.posted_at.is_not(None),
                                )
                            )
                        ),
                    )
                )
                if settled_tx is not None:
                    raise BankStatementConflictError(
                        f"Betalingen er allerede bokført (bilag {settled_tx.transaction_id}). "
                        "Avstem banklinjen mot det eksisterende bilaget i stedet for å bokføre "
                        "på nytt."
                    )

    bank_gl = payment_account_number or BANK_ACCOUNT
    obl_line = aliased(TransactionLine)
    obl_acct = aliased(Account)
    bank_line = aliased(TransactionLine)
    bank_acct = aliased(Account)

    if line.direction is CashFlowDirection.UT:
        obl_amount_cond = obl_line.debit == line.amount
        bank_dir_cond = bank_line.credit > ZERO
    else:
        obl_amount_cond = obl_line.credit == line.amount
        bank_dir_cond = bank_line.debit > ZERO

    claimed_single = (
        select(BankStatementLine.transaction_pk)
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )
    claimed_multi = (
        select(BankLineVoucherMatch.transaction_pk)
        .where(BankLineVoucherMatch.company_id == company.id)
        .scalar_subquery()
    )
    claimed_split = (
        select(BankVoucherSplitLine.transaction_pk)
        .where(BankVoucherSplitLine.company_id == company.id)
        .scalar_subquery()
    )
    claimed_transfer = (
        select(BankLineTransferPair.transaction_pk)
        .where(
            BankLineTransferPair.company_id == company.id,
            BankLineTransferPair.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )

    existing = await db.scalar(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            Transaction.transaction_date >= line.booking_date - timedelta(days=14),
            Transaction.transaction_date <= line.booking_date + timedelta(days=14),
            Transaction.id.not_in(claimed_single),
            Transaction.id.not_in(claimed_multi),
            Transaction.id.not_in(claimed_split),
            Transaction.id.not_in(claimed_transfer),
            not_(
                exists(
                    select(rev.id)
                    .join(rev_journal, rev_journal.id == rev.journal_id)
                    .where(
                        rev_journal.company_id == company.id,
                        rev.reverses_transaction_pk == Transaction.id,
                        rev.posted_at.is_not(None),
                    )
                )
            ),
            exists(
                select(obl_line.id)
                .join(obl_acct, obl_acct.id == obl_line.account_id)
                .where(
                    obl_line.transaction_pk == Transaction.id,
                    obl_acct.company_id == company.id,
                    obl_acct.account_number == obligation_account,
                    obl_amount_cond,
                )
            ),
            exists(
                select(bank_line.id)
                .join(bank_acct, bank_acct.id == bank_line.account_id)
                .where(
                    bank_line.transaction_pk == Transaction.id,
                    bank_acct.company_id == company.id,
                    bank_dir_cond,
                    or_(
                        bank_acct.account_number == bank_gl,
                        bank_acct.account_number == BANK_ACCOUNT,
                        bank_acct.is_bank_account.is_(True),
                    ),
                )
            ),
        )
        .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
        .limit(1)
    )
    if existing is not None:
        raise BankStatementConflictError(
            f"Det finnes allerede et uavstemt bilag for {label} på {_kroner(line.amount)} kr "
            f"(bilag {existing.transaction_id}, {existing.transaction_date.isoformat()}). "
            "Avstem banklinjen mot det eksisterende bilaget i stedet for å bokføre på nytt."
        )

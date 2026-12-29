"""Cash-flow totals, balances, and overview summary queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    CREDIT_CARD_ACCOUNT,
    OPENING_JOURNAL_ID,
    OUTPUT_VAT_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    SETTLEMENT_JOURNAL_ID,
    SETTLEMENT_VOUCHER_TYPE,
    VAT_SETTLEMENT_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine

from ._common import OWED_VAT_ACCOUNTS, VAT_ACCOUNTS, ZERO

# --- Summary --------------------------------------------------------------------


@dataclass(frozen=True)
class TypeTotal:
    type_code: str | None
    direction: CashFlowDirection
    total: Decimal
    count: int


@dataclass(frozen=True)
class CashFlowSummary:
    """What the overview shows: the year's money in and out, and what is owed now.

    ``output_vat`` and ``input_vat`` are the year's VAT, settlements left out;
    ``vat_position`` and ``cash_position`` are positions today, across every
    year, and ``vat_settled`` is the part of ``vat_position`` already filed
    (on 2740). ``books_through`` is the date of the last voucher in the books,
    any year, any journal.
    """

    financial_year: int
    total_in: Decimal
    total_out: Decimal
    net: Decimal
    entry_count: int
    output_vat: Decimal
    input_vat: Decimal
    vat_position: Decimal
    vat_settled: Decimal
    cash_position: Decimal
    credit_card_balance: Decimal
    payroll_payable: Decimal
    books_through: date | None
    by_type: list[TypeTotal]


def _still_stands(*, same_year_only: bool = True) -> ColumnElement[bool]:
    """True for a voucher that has not been cancelled out by a posted reversal pair.

    A correction leaves three vouchers where one payment happened: the
    original, the reversal that undoes it, and the replacement. All three are
    in the ledger permanently, which is the law working as intended, but a
    year's *figures* must not count the payment three times.

    When ``same_year_only=True`` (used for single-year movement and VAT totals),
    a pair only cancels out if both original and posted reversal belong to the
    **same** financial year: a voucher posted in 2025 and reversed in 2026
    still counts in 2025's movements and the 2026 reversal counts in 2026 so
    neither year silently drops history. When ``same_year_only=False`` (used
    for cross-year cumulative balance positions), any posted pair cancels
    across years, while unposted draft reversals (``posted_at IS NULL``) never
    suppress a posted voucher.
    """
    reversal = aliased(Transaction, name="cancelling_voucher")
    original = aliased(Transaction, name="reversed_original")
    reversal_conds: list[ColumnElement[bool]] = [
        reversal.reverses_transaction_pk == Transaction.id,
        reversal.posted_at.is_not(None),
    ]
    original_conds: list[ColumnElement[bool]] = [
        original.id == Transaction.reverses_transaction_pk,
        original.posted_at.is_not(None),
    ]
    if same_year_only:
        reversal_conds.append(reversal.financial_year == Transaction.financial_year)
        original_conds.append(original.financial_year == Transaction.financial_year)
    return and_(
        # Not a reversal cancelling a posted original in the same scope.
        or_(
            Transaction.reverses_transaction_pk.is_(None),
            ~select(original.id).where(*original_conds).exists(),
        ),
        # And no posted reversal cancels it in the same scope.
        ~select(reversal.id).where(*reversal_conds).exists(),
    )


def not_a_settlement() -> tuple[ColumnElement[bool], ...]:
    """Leaves out the vouchers that settle a filed VAT term onto 2740.

    Myntos's own are in the ``MVA`` journal; a term the previous program
    settled came across in the ``IMPORT`` journal with the settlement's
    voucher type. Both move the term's VAT to be paid, and neither changes what
    the VAT was. ``voucher_type`` is NULL on old vouchers, which a plain ``!=``
    would drop.
    """
    return (
        Journal.journal_id != SETTLEMENT_JOURNAL_ID,
        or_(
            Transaction.voucher_type.is_(None),
            Transaction.voucher_type != SETTLEMENT_VOUCHER_TYPE,
        ),
    )


def _movement_query(
    company_id: int, accounts: ColumnElement[bool]
) -> Select[tuple[str | None, Decimal, Decimal, int]]:
    """Debit and credit totals on the accounts ``accounts`` picks, grouped by voucher type.

    SQLAlchemy types ``SUM`` as non-optional here. It is not: an empty group
    cannot occur, but the rows are still read defensively below, because the
    difference between ``NULL`` and ``0.00`` in a total is the difference
    between "nothing happened" and a crash.
    """
    return (
        select(
            Transaction.voucher_type,
            func.sum(TransactionLine.debit),
            func.sum(TransactionLine.credit),
            func.count(),
        )
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company_id,
            Transaction.posted_at.is_not(None),
            accounts,
            # Money in and out *this year*. The opening balance on 1920 is a
            # position carried in, not a movement; the cash position below,
            # which is a position, keeps it.
            Journal.journal_id != OPENING_JOURNAL_ID,
            _still_stands(),
        )
        .group_by(Transaction.voucher_type)
    )


async def _balance(
    db: AsyncSession, company: Company, accounts: ColumnElement[bool]
) -> tuple[Decimal | None, Decimal | None]:
    """Debit and credit across every year on the accounts ``accounts`` picks.

    The opening balance included, since a position starts from it; cancelled
    pairs left out, though they net to nothing here anyway (:func:`_still_stands`).
    """
    rows = list(
        await db.execute(
            select(func.sum(TransactionLine.debit), func.sum(TransactionLine.credit))
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                accounts,
                _still_stands(same_year_only=False),
            )
        )
    )
    if not rows:
        return None, None
    debit, credit = rows[0]
    return debit, credit


async def summarise(db: AsyncSession, *, company: Company, financial_year: int) -> CashFlowSummary:
    """Aggregate one financial year of the register.

    Summed in SQL over the bank and VAT accounts rather than over the
    ``CashFlowView`` projection: the totals must stay right when the register
    holds more entries than a request should ever load.

    "The bank" is every account that counts as the company's money
    (:func:`myntos.domain.ledger.kontoplan.counts_as_bank`): 1920, 1900, and
    any account marked as a bank account. A farm brought over from Tripletex
    keeps its only bank account, a driftskreditt, on 2390, and counted on 1920
    alone its overview read «Inn i år 0,00» beside a year of bank lines.
    """
    # Exclude 2385 (Kredittkortgjeld) explicitly even if marked as a bank
    # account in legacy charts so credit-card balances are never double-counted
    # across both ``cash_position`` and ``credit_card_balance``.
    bank = and_(kontoplan.bank_accounts_clause(), Account.account_number != CREDIT_CARD_ACCOUNT)
    payments = list(
        await db.execute(
            _movement_query(company.id, bank).where(Transaction.financial_year == financial_year)
        )
    )
    total_in = ZERO
    total_out = ZERO
    entry_count = 0
    by_type: list[TypeTotal] = []
    for voucher_type, debit, credit, count in payments:
        incoming = debit or ZERO
        outgoing = credit or ZERO
        total_in += incoming
        total_out += outgoing
        entry_count += count
        # Cancelled vouchers are already filtered out, so a type falls on the
        # side its direction implies. Netting anyway rather than trusting that:
        # the figure shown is the movement, whichever way it turns out to run.
        movement = incoming - outgoing
        by_type.append(
            TypeTotal(
                type_code=voucher_type,
                direction=CashFlowDirection.INN if movement >= ZERO else CashFlowDirection.UT,
                total=abs(movement),
                count=count,
            )
        )

    vat_rows = list(
        await db.execute(
            select(
                Account.account_number,
                func.sum(TransactionLine.debit),
                func.sum(TransactionLine.credit),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Transaction.posted_at.is_not(None),
                Transaction.financial_year == financial_year,
                Account.account_number.in_(VAT_ACCOUNTS),
                # VAT *this year* only: an opening balance carried in on 1 January
                # belongs to the prior year (included in vat_position below).
                Journal.journal_id != OPENING_JOURNAL_ID,
                # A settled period's VAT is still the year's VAT. The settlement
                # moves it to 2740 to be paid, and counting that move here would
                # show the year's VAT as nothing once every term is filed.
                *not_a_settlement(),
                _still_stands(),
            )
            .group_by(Account.account_number)
        )
    )
    output_vat = ZERO
    input_vat = ZERO
    for account_number, debit, credit in vat_rows:
        if account_number == OUTPUT_VAT_ACCOUNT:
            output_vat += (credit or ZERO) - (debit or ZERO)
        else:
            input_vat += (debit or ZERO) - (credit or ZERO)

    # Across every year, not just this one: the bank balance is a position, not
    # a movement, and resetting it each January would be nonsense.
    cash_debit, cash_credit = await _balance(db, company, bank)
    # Current open credit card liability on 2385 (positive = owed to card issuer),
    # shared seamlessly between In and out and /firmakort/.
    card_debit, card_credit = await _balance(
        db, company, Account.account_number == CREDIT_CARD_ACCOUNT
    )
    # Open payroll liabilities on 2930 (net salary), 2600 (withholding tax), and
    # 2770 (AGA) not yet paid out from the bank account. Helps explain why
    # bank-only «Ut i år» excludes accrued LONN payroll runs until paid.
    payroll_debit, payroll_credit = await _balance(
        db,
        company,
        Account.account_number.in_(
            (SALARY_PAYABLE_ACCOUNT, WITHHOLDING_TAX_ACCOUNT, AGA_PAYABLE_ACCOUNT)
        ),
    )

    # What is owed now, which is what «anslått å betale» under the card reads
    # as. It used to be the year's output less input VAT above, settlements
    # left out, and that was wrong in the commonest case: a farm whose previous
    # program had filed and settled most of the year's terms showed a large
    # amount «til gode» while the term still open was owed. The balance across
    # every year on 2700, 2710 and 2740, opening balance included, is the open
    # terms plus the filed ones not yet paid. The old worry, that a company
    # which has filed would show as owing nothing, is answered by 2740: a
    # settlement moves the term there, and only the payment clears it.
    vat_debit, vat_credit = await _balance(
        db, company, Account.account_number.in_(OWED_VAT_ACCOUNTS)
    )
    # The filed part of it, which the overview has to tell apart: a term filed
    # and settled stays on 2740 until its payment is posted, and a company that
    # brought only last year over shows last year's final term there months
    # after it was paid, because the payment is in a year Myntos has not got.
    settled_debit, settled_credit = await _balance(
        db, company, Account.account_number == VAT_SETTLEMENT_ACCOUNT
    )
    # Where the books stop. Every voucher counts, the old program's included:
    # «Inn i år 0,00» beside a 31.12 last year says the year has not been
    # brought over yet, not that nothing happened.
    books_through = await db.scalar(
        select(func.max(Transaction.transaction_date))
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(Journal.company_id == company.id, Transaction.posted_at.is_not(None))
    )

    return CashFlowSummary(
        financial_year=financial_year,
        total_in=total_in,
        total_out=total_out,
        net=total_in - total_out,
        entry_count=entry_count,
        output_vat=output_vat,
        input_vat=input_vat,
        # A liability: positive is owed to Skatteetaten.
        vat_position=(vat_credit or ZERO) - (vat_debit or ZERO),
        vat_settled=(settled_credit or ZERO) - (settled_debit or ZERO),
        cash_position=(cash_debit or ZERO) - (cash_credit or ZERO),
        credit_card_balance=(card_credit or ZERO) - (card_debit or ZERO),
        payroll_payable=(payroll_credit or ZERO) - (payroll_debit or ZERO),
        books_through=books_through,
        by_type=sorted(by_type, key=lambda t: t.total, reverse=True),
    )

"""Saldobalanse (Trial Balance) computation and data types."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.chart import OPENING_JOURNAL_ID
from myntos.domain.ledger.errors import InvalidReportPeriodError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.statutory.common import ZERO, _to_decimal


@dataclass(frozen=True)
class TrialBalanceRow:
    """One account line in the trial balance (signed debit minus credit)."""

    account_number: str
    description: str
    account_type: AccountType
    opening_balance: Decimal
    period_debit: Decimal
    period_credit: Decimal
    period_net: Decimal
    closing_balance: Decimal
    #: True only on the derived «Udisponert resultat tidligere år» equity line
    #: shown when an earlier year has not yet been closed through Årsavslutning.
    is_derived: bool = False


@dataclass(frozen=True)
class TrialBalanceTotals:
    """Column sums proving debit == credit across IB, period movements, and UB."""

    opening_debit: Decimal
    opening_credit: Decimal
    period_debit: Decimal
    period_credit: Decimal
    period_net: Decimal
    closing_debit: Decimal
    closing_credit: Decimal

    @property
    def balanced(self) -> bool:
        return (
            self.opening_debit == self.opening_credit
            and self.period_debit == self.period_credit
            and self.closing_debit == self.closing_credit
        )


@dataclass(frozen=True)
class TrialBalance:
    start_date: date
    end_date: date
    rows: tuple[TrialBalanceRow, ...]
    totals: TrialBalanceTotals
    #: Prior-year (< start_date.year) net P&L balance not yet moved to equity
    #: by an AVS closing voucher. Zero once prior years are closed.
    undisposed_prior_result: Decimal


async def trial_balance(
    db: AsyncSession,
    *,
    company: Company,
    start_date: date,
    end_date: date,
    include_zero: bool = False,
) -> TrialBalance:
    """Compute Saldobalanse for ``[start_date, end_date]``.

    Balance-sheet accounts carry their cumulative balance from all earlier
    entries (plus any ``IB`` voucher dated ``<= start_date``) into
    ``opening_balance``. Income and cost accounts open each financial year at
    zero, carrying only same-year entries dated before ``start_date``.

    If prior years contain undisposed P&L balances (because they have not been
    closed yet), that cumulative amount is included as a derived equity row
    «Udisponert resultat tidligere år» so ``opening_debit == opening_credit``
    and ``closing_debit == closing_credit`` always hold while every real account
    keeps its exact posted balance.
    """
    if start_date > end_date:
        raise InvalidReportPeriodError("fra-dato kan ikke være etter til-dato")

    accounts = list(
        await db.scalars(
            select(Account).where(Account.company_id == company.id).order_by(Account.account_number)
        )
    )
    by_id = {account.id: account for account in accounts}

    year_start = date(start_date.year, 1, 1)

    # 1. All posted lines dated strictly before start_date.year (prior years).
    prior_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for account_id, debit, credit in await db.execute(
        select(
            TransactionLine.account_id,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date < year_start,
        )
        .group_by(TransactionLine.account_id)
    ):
        prior_net[account_id] = _to_decimal(debit) - _to_decimal(credit)

    # 2. Same-year lines strictly before start_date, PLUS any IB journal lines
    #    dated on start_date itself (so Jan 1 opening vouchers land in IB).
    ytd_before_net: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for account_id, debit, credit in await db.execute(
        select(
            TransactionLine.account_id,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date >= year_start,
            (
                (Transaction.transaction_date < start_date)
                | (
                    (Journal.journal_id == OPENING_JOURNAL_ID)
                    & (Transaction.transaction_date == start_date)
                )
            ),
        )
        .group_by(TransactionLine.account_id)
    ):
        ytd_before_net[account_id] = _to_decimal(debit) - _to_decimal(credit)

    # 3. Period movements in [start_date, end_date], excluding IB lines on
    #    start_date itself (already counted in IB above).
    period_debit: dict[int, Decimal] = defaultdict(lambda: ZERO)
    period_credit: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for account_id, debit, credit in await db.execute(
        select(
            TransactionLine.account_id,
            func.coalesce(func.sum(TransactionLine.debit), 0),
            func.coalesce(func.sum(TransactionLine.credit), 0),
        )
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Account.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date >= start_date,
            Transaction.transaction_date <= end_date,
            ~(
                (Journal.journal_id == OPENING_JOURNAL_ID)
                & (Transaction.transaction_date == start_date)
            ),
        )
        .group_by(TransactionLine.account_id)
    ):
        period_debit[account_id] = _to_decimal(debit)
        period_credit[account_id] = _to_decimal(credit)

    undisposed_prior = ZERO
    for account_id, net in prior_net.items():
        account = by_id.get(account_id)
        if account is not None and not account.account_type.is_balance_account:
            undisposed_prior += net

    rows: list[TrialBalanceRow] = []
    for account in accounts:
        if account.account_type.is_balance_account:
            opening = prior_net[account.id] + ytd_before_net[account.id]
        else:
            opening = ytd_before_net[account.id]
        p_deb = period_debit[account.id]
        p_cred = period_credit[account.id]
        p_net = p_deb - p_cred
        closing = opening + p_net
        if (
            not include_zero
            and opening == ZERO
            and p_deb == ZERO
            and p_cred == ZERO
            and closing == ZERO
        ):
            continue
        rows.append(
            TrialBalanceRow(
                account_number=account.account_number,
                description=account.description,
                account_type=account.account_type,
                opening_balance=opening,
                period_debit=p_deb,
                period_credit=p_cred,
                period_net=p_net,
                closing_balance=closing,
            )
        )

    if undisposed_prior != ZERO:
        rows.append(
            TrialBalanceRow(
                account_number="",
                description="Udisponert resultat tidligere år",
                account_type=AccountType.EGENKAPITAL,
                opening_balance=undisposed_prior,
                period_debit=ZERO,
                period_credit=ZERO,
                period_net=ZERO,
                closing_balance=undisposed_prior,
                is_derived=True,
            )
        )

    opening_debit_total = sum((r.opening_balance for r in rows if r.opening_balance > ZERO), ZERO)
    opening_credit_total = sum((-r.opening_balance for r in rows if r.opening_balance < ZERO), ZERO)
    period_debit_total = sum((r.period_debit for r in rows), ZERO)
    period_credit_total = sum((r.period_credit for r in rows), ZERO)
    closing_debit_total = sum((r.closing_balance for r in rows if r.closing_balance > ZERO), ZERO)
    closing_credit_total = sum((-r.closing_balance for r in rows if r.closing_balance < ZERO), ZERO)

    return TrialBalance(
        start_date=start_date,
        end_date=end_date,
        rows=tuple(rows),
        totals=TrialBalanceTotals(
            opening_debit=opening_debit_total,
            opening_credit=opening_credit_total,
            period_debit=period_debit_total,
            period_credit=period_credit_total,
            period_net=period_debit_total - period_credit_total,
            closing_debit=closing_debit_total,
            closing_credit=closing_credit_total,
        ),
        undisposed_prior_result=-undisposed_prior,
    )

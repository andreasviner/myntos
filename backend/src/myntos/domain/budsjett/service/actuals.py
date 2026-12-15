"""Dimension queries, eligible accounts, and posted ledger actuals by account/month."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import case, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.budsjett.models import BudgetKind
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    DimensionType,
    DimensionValue,
    Journal,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)

from ._common import (
    _AFTER_THE_RESULT,
    ZERO,
    DimensionOption,
    EligibleAccount,
    _money,
    _side_for_type,
    _signed_ledger_amount,
)


async def list_dimension_options(db: AsyncSession, *, company: Company) -> list[DimensionOption]:
    """Return all dimension values (avdeling/prosjekt/driftsgren) belonging to ``company``."""
    rows = await db.execute(
        select(DimensionValue, DimensionType)
        .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
        .where(DimensionType.company_id == company.id)
        .order_by(DimensionType.code, DimensionValue.value)
    )
    out: list[DimensionOption] = []
    for val, dim in rows:
        out.append(
            DimensionOption(
                id=val.id,
                dimension_code=dim.code,
                dimension_name=dim.description,
                value=val.value,
                description=val.description,
                label=f"{dim.description}: {val.value} {val.description}",
                is_active=bool(dim.is_active and val.is_active),
            )
        )
    return out


async def _dimension_labels(
    db: AsyncSession, company: Company, value_ids: Sequence[int | None]
) -> dict[int, str]:
    ids = sorted({vid for vid in value_ids if vid is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(
            DimensionValue.id,
            DimensionType.description,
            DimensionValue.value,
            DimensionValue.description,
        )
        .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
        .where(DimensionType.company_id == company.id, DimensionValue.id.in_(ids))
    )
    return {int(vid): f"{dim_desc}: {code} {val_desc}" for vid, dim_desc, code, val_desc in rows}


async def _validate_dimension_value(
    db: AsyncSession, company: Company, dimension_value_id: int | None
) -> tuple[int | None, str | None]:
    if dimension_value_id is None:
        return None, None
    val = await dimension_service.get_value(db, company=company, value_pk=dimension_value_id)
    label = f"{val.dimension_type.description}: {val.value} {val.description}"
    return val.id, label


async def eligible_accounts(
    db: AsyncSession,
    *,
    company: Company,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
) -> list[EligibleAccount]:
    """Company's eligible accounts for ``budget_kind`` ordered by account number."""
    if budget_kind is BudgetKind.RESULTAT:
        allowed_types: tuple[AccountType, ...] = (AccountType.INNTEKT, AccountType.KOSTNAD)
    elif budget_kind is BudgetKind.BALANSE:
        allowed_types = (AccountType.EIENDEL, AccountType.EGENKAPITAL, AccountType.GJELD)
    else:
        allowed_types = (
            AccountType.EIENDEL,
            AccountType.EGENKAPITAL,
            AccountType.GJELD,
            AccountType.INNTEKT,
            AccountType.KOSTNAD,
        )

    accounts = list(
        await db.scalars(
            select(Account)
            .where(
                Account.company_id == company.id,
                Account.account_type.in_(allowed_types),
            )
            .order_by(Account.account_number)
        )
    )
    result: list[EligibleAccount] = []
    for account in accounts:
        group = ledger_report.group_of(account.account_number, account.account_type)
        if budget_kind is not BudgetKind.BALANSE and group.key in _AFTER_THE_RESULT:
            continue
        side = _side_for_type(account.account_type)
        result.append(
            EligibleAccount(
                account_number=account.account_number,
                description=account.description,
                side=side,
                group_key=group.key,
                group_label=group.label,
                is_active=account.is_active,
            )
        )
    return result


async def _actuals_by_account_month(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> tuple[dict[str, list[Decimal]], dict[str, EligibleAccount]]:
    """Actual monthly figures for ``year`` in ``company`` matching ``budget_kind`` and dimension."""
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    by_number = {a.account_number: a for a in accounts}
    if not by_number:
        return {}, {}

    start = date(year, 1, 1)
    end = date(year, 12, 31)
    month_col = extract("month", Transaction.transaction_date)

    if budget_kind is BudgetKind.BALANSE:
        # Cumulative ending balance through each calendar month (including IB & prior years).
        opening_by_acct: dict[str, Decimal] = defaultdict(lambda: ZERO)
        if dimension_value_id is not None:
            prior_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.debit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.credit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                )
                .select_from(TransactionLineAnalysis)
                .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
                .join(Account, Account.id == TransactionLine.account_id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date < start,
                    TransactionLineAnalysis.dimension_value_id == dimension_value_id,
                )
                .group_by(Account.account_number, Account.account_type)
            )
            year_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    month_col,
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.debit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.credit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                )
                .select_from(TransactionLineAnalysis)
                .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
                .join(Account, Account.id == TransactionLine.account_id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date >= start,
                    Transaction.transaction_date <= end,
                    TransactionLineAnalysis.dimension_value_id == dimension_value_id,
                )
                .group_by(Account.account_number, Account.account_type, month_col)
            )
        else:
            prior_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    func.coalesce(func.sum(TransactionLine.debit), 0),
                    func.coalesce(func.sum(TransactionLine.credit), 0),
                )
                .join(TransactionLine, TransactionLine.account_id == Account.id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date < start,
                )
                .group_by(Account.account_number, Account.account_type)
            )
            year_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    month_col,
                    func.coalesce(func.sum(TransactionLine.debit), 0),
                    func.coalesce(func.sum(TransactionLine.credit), 0),
                )
                .join(TransactionLine, TransactionLine.account_id == Account.id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date >= start,
                    Transaction.transaction_date <= end,
                )
                .group_by(Account.account_number, Account.account_type, month_col)
            )

        for acc_no, acc_type, d_raw, c_raw in await db.execute(prior_stmt):
            opening_by_acct[str(acc_no)] = _money(
                _signed_ledger_amount(acc_type, Decimal(str(d_raw)), Decimal(str(c_raw)))
            )

        monthly_delta: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
        for acc_no, acc_type, m_raw, d_raw, c_raw in await db.execute(year_stmt):
            m = int(m_raw)
            if not (1 <= m <= 12):
                continue
            delta = _signed_ledger_amount(acc_type, Decimal(str(d_raw)), Decimal(str(c_raw)))
            monthly_delta[str(acc_no)][m - 1] = _money(monthly_delta[str(acc_no)][m - 1] + delta)

        actuals: dict[str, list[Decimal]] = {}
        for acc_no in sorted(set(opening_by_acct) | set(monthly_delta)):
            running = opening_by_acct.get(acc_no, ZERO)
            deltas = monthly_delta.get(acc_no, [ZERO] * 12)
            series: list[Decimal] = []
            for idx in range(12):
                running = _money(running + deltas[idx])
                series.append(running)
            if any(v != ZERO for v in series):
                actuals[acc_no] = series
        return actuals, by_number

    # Flow actuals for RESULTAT and LIKVIDITET (excluding IB and AVS)
    if dimension_value_id is not None:
        rows = await db.execute(
            select(
                Account.account_number,
                Account.account_type,
                month_col,
                func.coalesce(
                    func.sum(
                        case(
                            (TransactionLine.debit > 0, TransactionLineAnalysis.amount),
                            else_=ZERO,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (TransactionLine.credit > 0, TransactionLineAnalysis.amount),
                            else_=ZERO,
                        )
                    ),
                    0,
                ),
            )
            .select_from(TransactionLineAnalysis)
            .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number.in_(tuple(by_number)),
                Transaction.posted_at.is_not(None),
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.transaction_date >= start,
                Transaction.transaction_date <= end,
                TransactionLineAnalysis.dimension_value_id == dimension_value_id,
            )
            .group_by(Account.account_number, Account.account_type, month_col)
        )
    else:
        rows = await db.execute(
            select(
                Account.account_number,
                Account.account_type,
                month_col,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number.in_(tuple(by_number)),
                Transaction.posted_at.is_not(None),
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.transaction_date >= start,
                Transaction.transaction_date <= end,
            )
            .group_by(Account.account_number, Account.account_type, month_col)
        )

    flow_actuals: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
    for acc_no, acc_type, m_raw, debit_raw, credit_raw in rows:
        m = int(m_raw)
        if not (1 <= m <= 12):
            continue
        debit = Decimal(str(debit_raw))
        credit = Decimal(str(credit_raw))
        amount = _signed_ledger_amount(acc_type, debit, credit)
        flow_actuals[str(acc_no)][m - 1] = _money(flow_actuals[str(acc_no)][m - 1] + amount)
    return dict(flow_actuals), by_number
